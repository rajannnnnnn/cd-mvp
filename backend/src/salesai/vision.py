"""Picture understanding (ADR 0065): a vision model writes what each uploaded picture shows, so the assistant knows what the customer
sees. Optional: with no vision key the describer is off, pictures are still sent, and the assistant relies on the business's own
description alone. A key added later is picked up for every picture not yet described (the recovery sweep re-asks).

The provider is a seam. `openai_compat` speaks the OpenAI chat-completions format with an image part, which OpenAI, OpenRouter, Gemini's
OpenAI-compatible endpoint and most gateways accept. The picture travels as a data URL, so it works whether the bytes are in S3 or in the
database, and the provider never needs to reach our storage."""
from __future__ import annotations

import base64
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field, ValidationError

from salesai.modules.agent.prompts import load

log = logging.getLogger("salesai.vision")


class PictureReading(BaseModel):
    description: str = Field(max_length=1000)
    fits_note: bool = True
    unsuitable: bool = False


@dataclass
class Described:
    reading: PictureReading
    model: str
    prompt: str              # the prompt version, e.g. picture@1
    latency_ms: int
    tokens: int


class VisionError(Exception):
    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class Describer(Protocol):
    enabled: bool

    async def describe(self, data: bytes, content_type: str, *, kind: str, product: str | None, note: str | None) -> Described: ...


class NoVision:
    """No vision key: nothing is described. Pictures are marked 'off' and picked up when a key is set."""
    enabled = False

    async def describe(self, data: bytes, content_type: str, *, kind: str, product: str | None, note: str | None) -> Described:
        raise VisionError("picture understanding is off (no VISION_API_KEY)", retryable=False)


class OpenAICompatVision:
    enabled = True

    def __init__(self, api_key: str, base_url: str, model: str, *, timeout_s: float = 45.0):
        self.model = model
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/") + "/", timeout=timeout_s, headers={"Authorization": f"Bearer {api_key}"})

    async def describe(self, data: bytes, content_type: str, *, kind: str, product: str | None, note: str | None) -> Described:
        p = load("picture")
        url = f"data:{content_type};base64,{base64.b64encode(data).decode()}"
        body = {
            "model": self.model,
            "max_tokens": 400,
            "messages": [
                {"role": "system", "content": p.text},
                {"role": "user", "content": [
                    {"type": "text", "text": json.dumps({"kind": kind, "product": product, "business_note": note or ""})},
                    {"type": "image_url", "image_url": {"url": url}}]},
            ],
            "response_format": {"type": "json_schema", "json_schema": {"name": "PictureReading", "schema": PictureReading.model_json_schema()}},
        }
        t0 = time.perf_counter()
        try:
            r = await self.client.post("chat/completions", json=body)
        except httpx.HTTPError as e:
            raise VisionError(f"connection: {type(e).__name__}", retryable=True) from e
        if r.status_code != 200:
            try:
                detail = str((r.json().get("error") or {}).get("message", ""))[:160]
            except ValueError:
                detail = r.text[:160]
            raise VisionError(f"api {r.status_code}: {detail}", retryable=r.status_code == 429 or r.status_code >= 500)
        out = r.json()
        text = ((out.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        try:
            start, end = text.find("{"), text.rfind("}")
            reading = PictureReading.model_validate_json(text[start:end + 1] if start >= 0 else text)
        except (ValidationError, ValueError) as e:
            raise VisionError(f"unreadable answer: {str(e)[:120]}", retryable=True) from e
        return Described(reading, out.get("model") or self.model, p.ref, int((time.perf_counter() - t0) * 1000),
                         int((out.get("usage") or {}).get("total_tokens") or 0))

    async def aclose(self) -> None:
        await self.client.aclose()


def make_describer(s: Any) -> Describer:
    if s.vision_provider == "openai_compat" and s.vision_api_key:
        return OpenAICompatVision(s.vision_api_key, s.vision_base_url, s.vision_model)
    return NoVision()


class PictureReader:
    """The `describe_picture` job (ADR 0065): reads one picture and stores what it shows. Runs on the agent part, which holds the
    model keys. A failed reading never blocks anything: the picture is still sent, with the business's own description."""

    MAX_ATTEMPTS = 3

    def __init__(self, db: Any, media: Any, describer: Describer):
        self.db, self.media, self.describer = db, media, describer

    async def handle(self, job: Any) -> None:
        bid = job.spec.business_id
        mid = job.spec.payload["media_id"]
        async with self.db.tenant(bid) as c:
            row = await (await c.execute(
                """SELECT m.id, m.storage, m.object_key, m.data, m.content_type, m.product_id, m.description, m.ai_status, m.ai_attempts,
                          p.name AS product_name
                     FROM media_images m LEFT JOIN products p ON p.id = m.product_id WHERE m.id=%s""", (mid,))).fetchone()
        if row is None or row["ai_status"] == "done":
            return                                                   # removed since, or already read
        if not self.describer.enabled:
            await self._save(bid, mid, status="off")
            return
        try:
            d = await self.describer.describe(await self.media.read(row), row["content_type"], kind="product" if row["product_id"] else "business",
                                              product=row["product_name"], note=row["description"])
        except VisionError as e:
            attempts = row["ai_attempts"] + 1
            final = not e.retryable or attempts >= self.MAX_ATTEMPTS
            await self._save(bid, mid, status="failed" if final else "pending", error=str(e)[:300], attempts=attempts)
            log.warning("picture %s not read (attempt %s): %s", mid, attempts, e)
            if not final:
                raise                                                # the queue tries again later
            return
        r = d.reading
        await self._save(bid, mid, status="done", description=r.description.strip()[:1000], model=f"{d.model} ({d.prompt})",
                         fits=r.fits_note, unsuitable=r.unsuitable, attempts=row["ai_attempts"] + 1)
        log.info("picture %s read by %s in %sms (%s tokens)", mid, d.model, d.latency_ms, d.tokens)

    async def _save(self, bid: Any, mid: Any, *, status: str, description: str | None = None, model: str | None = None, error: str | None = None,
                    fits: bool | None = None, unsuitable: bool | None = None, attempts: int | None = None) -> None:
        async with self.db.tenant(bid) as c:
            await c.execute(
                """UPDATE media_images SET ai_status=%s, ai_description=COALESCE(%s, ai_description), ai_model=COALESCE(%s, ai_model), ai_error=%s,
                          ai_fits_note=COALESCE(%s, ai_fits_note), ai_unsuitable=COALESCE(%s, ai_unsuitable),
                          ai_attempts=COALESCE(%s, ai_attempts), ai_described_at=CASE WHEN %s = 'done' THEN now() ELSE ai_described_at END
                    WHERE id=%s""", (status, description, model, error, fits, unsuitable, attempts, status, mid))
