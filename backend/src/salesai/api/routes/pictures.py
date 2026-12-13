"""Pictures (ADR 0064): the business's own pictures (up to 3, one may be the welcome picture) and product pictures (up to 2 each).
Limits are checked here for a clear message, and again by the database (migration 0044)."""
from __future__ import annotations

import contextlib
import uuid
from typing import Annotated, Any

import psycopg.errors as pgerr
from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from salesai.api.deps import RT, Owner, Tenant, tx
from salesai.api.errors import ApiError
from salesai.events.outbox import emit
from salesai.media import (
    BUSINESS_PICTURES,
    MAX_BYTES,
    PRODUCT_PICTURES,
    MediaError,
    check,
    valid_signature,
)
from salesai.modules.catalog import repo

router = APIRouter(tags=["pictures"])
public = APIRouter(tags=["pictures"])


class PictureOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID | None
    description: str | None
    is_welcome: bool
    url: str                     # a short-lived link to show the picture
    content_type: str
    size_bytes: int
    # what the vision model saw (ADR 0065); reading: pending | done | failed | off (no key yet)
    ai_description: str | None = None
    ai_status: str = "pending"
    ai_fits_note: bool | None = None     # false: the business's description seems to be about something else
    ai_unsuitable: bool | None = None    # true: this picture is not sent to customers


class PictureEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str | None = Field(default=None, max_length=300)
    is_welcome: bool | None = None


COLS = ("id, business_id, product_id, storage, object_key, content_type, size_bytes, description, is_welcome, position, created_at, "
        "ai_description, ai_status, ai_fits_note, ai_unsuitable")


async def _out(rt: Any, rows: list[dict[str, Any]]) -> list[PictureOut]:
    return [PictureOut(id=r["id"], product_id=r["product_id"], description=r["description"], is_welcome=r["is_welcome"], url=rt.media.app_link(r),
                       content_type=r["content_type"], size_bytes=r["size_bytes"], ai_description=r["ai_description"], ai_status=r["ai_status"],
                       ai_fits_note=r["ai_fits_note"], ai_unsuitable=r["ai_unsuitable"]) for r in rows]


async def _read(file: UploadFile) -> tuple[bytes, str]:
    data = await file.read(MAX_BYTES + 1)
    try:
        return data, check(data)
    except MediaError as e:
        raise ApiError(422, "bad_picture", str(e)) from e


async def _store(rt: Any, p: Any, product_id: uuid.UUID | None, data: bytes, content_type: str, description: str | None) -> dict[str, Any]:
    mid = uuid.uuid4()
    key = rt.media.key_for(p.bid, mid, content_type) if rt.media.backend == "s3" else None
    if key:
        await rt.media.put(key, data, content_type)
    try:
        async with tx(rt, p) as c:
            row = await (await c.execute(
                f"""INSERT INTO media_images (id, business_id, product_id, storage, object_key, data, content_type, size_bytes, description, position)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            (SELECT coalesce(max(position) + 1, 0) FROM media_images WHERE product_id IS NOT DISTINCT FROM %s)) RETURNING {COLS}""",  # noqa: S608
                (mid, p.bid, product_id, rt.media.backend, key, None if key else data, content_type, len(data),
                 (description or "").strip() or None, product_id))).fetchone()
            await repo.audit(c, p.bid, p.account_id, p.role, "picture.added", "media_image", str(mid), {"product_id": str(product_id) if product_id else None})
            await emit(c, "picture.added", {"media_id": mid}, business_id=p.bid)          # read what it shows, in the background (ADR 0065)
    except pgerr.CheckViolation as e:
        if key:
            await rt.media.delete(key)
        raise ApiError(409, "too_many_pictures", "A product can have 2 pictures and your business 3. Remove one first.") from e
    assert row is not None                      # the INSERT ... RETURNING above always returns its row
    return row


async def _remove(rt: Any, p: Any, picture_id: uuid.UUID, product_id: uuid.UUID | None) -> None:
    async with tx(rt, p) as c:
        row = await (await c.execute("DELETE FROM media_images WHERE id=%s AND product_id IS NOT DISTINCT FROM %s RETURNING storage, object_key",
                                     (picture_id, product_id))).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "That picture does not exist.")
        await repo.audit(c, p.bid, p.account_id, p.role, "picture.removed", "media_image", str(picture_id), {})
    if row["storage"] == "s3":
        with contextlib.suppress(Exception):    # the row is gone; a stray object costs a few bytes, never a wrong picture
            await rt.media.delete(row["object_key"])


# ---- the business's own pictures
@router.get("/business/pictures", response_model=list[PictureOut], summary="The business's own pictures (up to 3)")
async def business_pictures(rt: RT, p: Tenant) -> Any:
    async with tx(rt, p) as c:
        rows = await (await c.execute(f"SELECT {COLS} FROM media_images WHERE product_id IS NULL ORDER BY position, created_at")).fetchall()  # noqa: S608
    return await _out(rt, rows)


@router.post("/business/pictures", response_model=PictureOut, status_code=201, summary="Add a picture of the business (owner; up to 3)")
async def add_business_picture(rt: RT, p: Owner, file: Annotated[UploadFile, File()], description: Annotated[str | None, Form(max_length=300)] = None) -> Any:
    async with tx(rt, p) as c:
        n = (await (await c.execute("SELECT count(*) AS n FROM media_images WHERE product_id IS NULL")).fetchone())["n"]
    if n >= BUSINESS_PICTURES:
        raise ApiError(409, "too_many_pictures", f"Your business can have {BUSINESS_PICTURES} pictures. Remove one to add another.")
    data, ct = await _read(file)
    return (await _out(rt, [await _store(rt, p, None, data, ct, description)]))[0]


@router.patch("/business/pictures/{picture_id}", response_model=PictureOut, summary="Change a picture's description, or make it the welcome picture")
async def edit_business_picture(picture_id: uuid.UUID, body: PictureEdit, rt: RT, p: Owner) -> Any:
    async with tx(rt, p) as c:
        if body.is_welcome:                                            # one welcome picture: choosing a new one replaces the old
            await c.execute("UPDATE media_images SET is_welcome=false WHERE is_welcome AND id <> %s", (picture_id,))
        sets: list[str] = []
        args: list[Any] = []
        if body.description is not None:
            sets.append("description=%s")
            args.append(body.description.strip() or None)
            sets.append("ai_status=CASE WHEN ai_status IN ('done', 'failed') THEN 'pending' ELSE ai_status END, ai_attempts=0")   # re-read against the new words
            await emit(c, "picture.added", {"media_id": picture_id}, business_id=p.bid)
        if body.is_welcome is not None:
            sets.append("is_welcome=%s")
            args.append(body.is_welcome)
        if sets:
            await c.execute(f"UPDATE media_images SET {', '.join(sets)} WHERE id=%s AND product_id IS NULL", (*args, picture_id))  # noqa: S608
        row = await (await c.execute(f"SELECT {COLS} FROM media_images WHERE id=%s AND product_id IS NULL", (picture_id,))).fetchone()  # noqa: S608
        if row is None:
            raise ApiError(404, "not_found", "That picture does not exist.")
    return (await _out(rt, [row]))[0]


@router.delete("/business/pictures/{picture_id}", status_code=204, summary="Remove a picture of the business (owner)")
async def remove_business_picture(picture_id: uuid.UUID, rt: RT, p: Owner) -> Response:
    await _remove(rt, p, picture_id, None)
    return Response(status_code=204)


# ---- product pictures
@router.get("/products/{product_id}/pictures", response_model=list[PictureOut], summary="A product's pictures (up to 2)")
async def product_pictures(product_id: uuid.UUID, rt: RT, p: Tenant) -> Any:
    async with tx(rt, p) as c:
        rows = await (await c.execute(f"SELECT {COLS} FROM media_images WHERE product_id=%s ORDER BY position, created_at", (product_id,))).fetchall()  # noqa: S608
    return await _out(rt, rows)


@router.post("/products/{product_id}/pictures", response_model=PictureOut, status_code=201, summary="Add a product picture (up to 2)")
async def add_product_picture(product_id: uuid.UUID, rt: RT, p: Tenant, file: Annotated[UploadFile, File()],
                              description: Annotated[str | None, Form(max_length=300)] = None) -> Any:
    async with tx(rt, p) as c:
        if await (await c.execute("SELECT 1 FROM products WHERE id=%s", (product_id,))).fetchone() is None:
            raise ApiError(404, "not_found", "That product does not exist.")
        n = (await (await c.execute("SELECT count(*) AS n FROM media_images WHERE product_id=%s", (product_id,))).fetchone())["n"]
    if n >= PRODUCT_PICTURES:
        raise ApiError(409, "too_many_pictures", f"A product can have {PRODUCT_PICTURES} pictures. Remove one to add another.")
    data, ct = await _read(file)
    return (await _out(rt, [await _store(rt, p, product_id, data, ct, description)]))[0]


class ProductPictureEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str | None = Field(default=None, max_length=300)


@router.patch("/products/{product_id}/pictures/{picture_id}", response_model=PictureOut, summary="Change a product picture's description")
async def edit_product_picture(product_id: uuid.UUID, picture_id: uuid.UUID, body: ProductPictureEdit, rt: RT, p: Tenant) -> Any:
    async with tx(rt, p) as c:
        row = await (await c.execute(
            f"""UPDATE media_images SET description=%s,
                       ai_status=CASE WHEN ai_status IN ('done', 'failed') THEN 'pending' ELSE ai_status END, ai_attempts=0
                 WHERE id=%s AND product_id=%s RETURNING {COLS}""",  # noqa: S608
            ((body.description or "").strip() or None, picture_id, product_id))).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "That picture does not exist.")
        await emit(c, "picture.added", {"media_id": picture_id}, business_id=p.bid)     # re-read against the new words (ADR 0065)
    return (await _out(rt, [row]))[0]


@router.delete("/products/{product_id}/pictures/{picture_id}", status_code=204, summary="Remove a product picture")
async def remove_product_picture(product_id: uuid.UUID, picture_id: uuid.UUID, rt: RT, p: Tenant) -> Response:
    await _remove(rt, p, picture_id, product_id)
    return Response(status_code=204)


# ---- the link itself (no sign-in: WhatsApp's servers and the phone simulator fetch it; the signature and expiry are the permission)
@public.get("/media/{picture_id}", summary="A picture, by a signed short-lived link", include_in_schema=False)
async def media_file(picture_id: uuid.UUID, rt: RT, e: Annotated[int, Query()], s: Annotated[str, Query(max_length=40)]) -> Any:
    if not valid_signature(rt.settings, picture_id, e, s):
        raise ApiError(403, "link_expired", "This picture link has expired.")
    async with rt.db.system_tx() as c:
        row = await (await c.execute("SELECT id, storage, object_key, data, content_type FROM media_images WHERE id=%s", (picture_id,))).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "That picture no longer exists.")
    # the bytes themselves, from S3 or the database: the app shows pictures from its own address (its policy allows images from 'self' only;
    # a redirect to the bucket was blocked, so a picture uploaded in onboarding did not show). WhatsApp keeps the bucket's presigned link.
    return Response(content=await rt.media.read(row), media_type=row["content_type"], headers={"Cache-Control": "private, max-age=3600"})
