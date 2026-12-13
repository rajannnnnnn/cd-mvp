"""Pictures (ADR 0064): product pictures (up to 2 each), the business's own pictures (up to 3, one of them the welcome picture).

Where the bytes live is a seam:
- `s3`: an S3 bucket (or any S3-compatible store). WhatsApp fetches a picture from a short-lived presigned link.
- `db`: the bytes stay in the database (media_images.data). For local development and the simulator only: the link points at this
  API's /api/v1/media/{id} with an HMAC signature, which a real WhatsApp server cannot reach when the API is on localhost.

Only JPEG and PNG up to 5 MB are accepted: those are what WhatsApp sends as an image message. The real file type is read from the
bytes, never trusted from the upload's name or header."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import threading
import time
import uuid
from typing import Any

MAX_BYTES = 5 * 1024 * 1024
PRODUCT_PICTURES = 2
BUSINESS_PICTURES = 3
LINK_SECONDS = 6 * 3600              # long enough for WhatsApp to fetch it after a delayed send


class MediaError(ValueError):
    pass


def sniff(data: bytes) -> str:
    """The real type from the first bytes. Anything that is not a JPEG or PNG is refused."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    raise MediaError("Only JPEG or PNG pictures can be sent on WhatsApp. Please choose a photo in one of those formats.")


def check(data: bytes) -> str:
    if not data:
        raise MediaError("The picture is empty.")
    if len(data) > MAX_BYTES:
        raise MediaError("The picture is larger than 5 MB. Please choose a smaller one.")
    return sniff(data)


def _sign_key(settings: Any) -> bytes:
    return hashlib.sha256(b"media-link:" + str(settings.master_key or "dev-media-key").encode()).digest()


def signature(settings: Any, media_id: uuid.UUID, expires: int) -> str:
    mac = hmac.new(_sign_key(settings), f"{media_id}:{expires}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:18]).decode().rstrip("=")


def valid_signature(settings: Any, media_id: uuid.UUID, expires: int, sig: str) -> bool:
    return expires >= int(time.time()) and hmac.compare_digest(signature(settings, media_id, expires), sig)


class MediaStore:
    """Puts, links and deletes picture bytes. One instance per process."""

    def __init__(self, settings: Any):
        self.s = settings
        self._client: Any = None

    @property
    def backend(self) -> str:
        return "s3" if self.s.media_storage == "s3" else "db"

    def _region(self) -> str | None:
        """S3_REGION is optional: on AWS the bucket's own region is asked for once with the same keys (a picture link is signed for one
        region, and a wrong one gives WhatsApp a link that fails); an S3-compatible store (S3_ENDPOINT_URL) uses "auto"."""
        if self.s.s3_region:
            return str(self.s.s3_region)
        if self.s.s3_endpoint_url:
            return "auto"
        import boto3
        kw: dict[str, Any] = {"region_name": "us-east-1"}
        if self.s.s3_access_key_id:
            kw["aws_access_key_id"], kw["aws_secret_access_key"] = self.s.s3_access_key_id, self.s.s3_secret_access_key
        loc = boto3.client("s3", **kw).get_bucket_location(Bucket=self.s.s3_bucket).get("LocationConstraint")
        return loc or "us-east-1"                  # AWS answers None for us-east-1

    _client_lock = threading.Lock()

    async def _call(self, method: str, **kw: Any) -> Any:
        """One S3 call, wholly off the event loop: making the client the first time (which may ask AWS for the bucket's
        region) is a network round-trip too, so it must never block the turns and sends running beside it."""
        return await asyncio.to_thread(lambda: getattr(self._s3(), method)(**kw))

    def _s3(self) -> Any:
        with self._client_lock:
            return self._make_client()

    def _make_client(self) -> Any:
        if self._client is None:
            import boto3
            kw: dict[str, Any] = {"region_name": self._region()}
            if self.s.s3_endpoint_url:
                kw["endpoint_url"] = self.s.s3_endpoint_url
            if self.s.s3_access_key_id:
                kw["aws_access_key_id"], kw["aws_secret_access_key"] = self.s.s3_access_key_id, self.s.s3_secret_access_key
            self._client = boto3.client("s3", **kw)
        return self._client

    def key_for(self, business_id: uuid.UUID, media_id: uuid.UUID, content_type: str) -> str:
        ext = "png" if content_type == "image/png" else "jpg"
        prefix = (self.s.s3_prefix or "").strip("/")
        return f"{prefix + '/' if prefix else ''}{business_id}/{media_id}.{ext}"

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await self._call("put_object", Bucket=self.s.s3_bucket, Key=key, Body=data, ContentType=content_type,
                                CacheControl="private, max-age=86400")

    async def delete(self, key: str) -> None:
        await self._call("delete_object", Bucket=self.s.s3_bucket, Key=key)

    async def read(self, row: dict[str, Any]) -> bytes:
        """The picture's bytes, wherever they are kept (for picture understanding, ADR 0065)."""
        if row["storage"] == "s3":
            got = await self._call("get_object", Bucket=self.s.s3_bucket, Key=row["object_key"])
            return bytes(await asyncio.to_thread(got["Body"].read))
        return bytes(row["data"])

    async def link(self, row: dict[str, Any]) -> str:
        """A link WhatsApp (or the app) can fetch the picture from, valid for LINK_SECONDS."""
        if row["storage"] == "s3":
            return str(await self._call("generate_presigned_url", ClientMethod="get_object",
                                    Params={"Bucket": self.s.s3_bucket, "Key": row["object_key"]}, ExpiresIn=LINK_SECONDS))
        expires = int(time.time()) + LINK_SECONDS
        base = (self.s.media_public_url or self.s.owner_site_url).rstrip("/")
        return f"{base}/api/v1/media/{row['id']}?e={expires}&s={signature(self.s, row['id'], expires)}"

    # ---- documents (ADR 0084): invoice PDFs, kept in the same bucket under their own folder (S3_INVOICE_PREFIX)
    @property
    def keeps_documents(self) -> bool:
        """Only S3 keeps documents; locally (MEDIA_STORAGE=db) an invoice PDF is made again each time it is asked for."""
        return self.backend == "s3"

    def document_key(self, business_id: uuid.UUID, name: str) -> str:
        prefix = (self.s.s3_invoice_prefix or "invoices").strip("/")
        return f"{prefix}/{business_id}/{name}"

    async def put_document(self, key: str, data: bytes, content_type: str) -> None:
        await self._call("put_object", Bucket=self.s.s3_bucket, Key=key, Body=data, ContentType=content_type, CacheControl="private, no-store")

    async def get_document(self, key: str) -> bytes:
        got = await self._call("get_object", Bucket=self.s.s3_bucket, Key=key)
        return bytes(await asyncio.to_thread(got["Body"].read))

    def app_link(self, row: dict[str, Any]) -> str:
        """The link the owner app shows a picture from: this API's own address (relative), signed and short-lived, whatever the storage.
        The app's Content-Security-Policy allows images from itself only, so an S3 link would not show there."""
        expires = int(time.time()) + LINK_SECONDS
        return f"/api/v1/media/{row['id']}?e={expires}&s={signature(self.s, row['id'], expires)}"

    async def check_stored(self, key: str) -> str | None:
        """For the start-up check: None when an object the database says is in the bucket is really there (a HEAD, nothing is read), else what is wrong.
        Catches a bucket that takes writes but is not the one the pictures and invoices were saved in (wrong bucket, prefix or account)."""
        try:
            await self._call("head_object", Bucket=self.s.s3_bucket, Key=key)
            return None
        except Exception as e:  # noqa: BLE001
            return f"{type(e).__name__}: {str(e)[:160]}"

    async def check_reachable(self) -> str | None:
        """For the start-up check: None when the bucket takes a write, else what is wrong. ONE call (ADR 0083): a tiny object at one fixed
        key, overwritten every start, so nothing piles up."""
        if self.backend != "s3":
            return None
        probe = f"{(self.s.s3_prefix or '').strip('/')}/_deploy_check.txt".lstrip("/")
        try:
            await self._call("put_object", Bucket=self.s.s3_bucket, Key=probe, Body=b"ok", ContentType="text/plain")
            return None
        except Exception as e:  # noqa: BLE001
            return f"{type(e).__name__}: {str(e)[:160]}"
