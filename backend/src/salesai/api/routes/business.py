from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from salesai.api.deps import RT, Owner, Tenant, tx
from salesai.api.errors import ApiError
from salesai.db import jsonb, required
from salesai.events.outbox import emit
from salesai.gateway_wait import wait_for_gateway
from salesai.modules.auth import Principal
from salesai.modules.catalog import repo
from salesai.modules.mail import enqueue
from salesai.modules.tenants import (
    add_simulated_number,
    cancel_deletion,
    deletion_date,
    export_tenant,
    request_deletion,
    upsert_account,
    valid_slug,
)
from salesai.phone import normalize_phone
from salesai.runtime import Runtime

router = APIRouter(tags=["business"])


# ---- validated settings (limits and shapes live in the backend, not the frontend)
class SalesSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proactiveness: Literal["low", "medium", "high"] | None = None
    may_mention_offers: bool | None = None
    honorific: str | None = Field(default=None, max_length=12)
    owner_title: Literal["sir", "madam"] | None = None        # how customers are told to address the owner when the chat is handed over ("Rajesh sir")
    handoff_value_threshold: Decimal | None = Field(default=None, ge=0, le=Decimal("100000000"))
    handover_instructions: str | None = Field(default=None, max_length=1000)     # the owner's own words: when the assistant must hand the chat over
    language_default: Literal["en", "hi", "hinglish"] | None = None
    discount_default: Literal["no", "little"] | None = None        # ADR 0033: what a new product starts with; each product can still be set on its own


class ConversationSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_pause_minutes: int | None = Field(default=None, ge=1, le=1440)
    nudge_after_minutes: int | None = Field(default=None, ge=30, le=1380)
    history_tokens: int | None = Field(default=None, ge=500, le=5_000, description="how much of the chat every model call is given, by length (estimated tokens); never older than 48 hours")


class Dist(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mu: float = Field(ge=0, le=12)
    sigma: float = Field(ge=0.01, le=2)
    min_ms: int = Field(ge=0, le=60_000)
    max_ms: int = Field(ge=0, le=60_000)


class TimingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    read_delay: Dist | None = None
    typing_ms_per_char: Dist | None = None
    part_gap: Dist | None = None
    max_total_delay_ms: int | None = Field(default=None, ge=1000, le=60_000)


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str | None = Field(default=None, max_length=60)
    city: str | None = Field(default=None, max_length=80)
    offering: Literal["products", "services", "both"] | None = Field(default=None, description="Sells things, does work for people, or both")
    about: str | None = Field(default=None, max_length=600)
    details: str | None = Field(default=None, max_length=8000, description="Everything else customers should know, in the business's own words; given to the assistant as written")
    address: str | None = Field(default=None, max_length=500)
    hours: str | dict[str, Any] | None = None
    delivery: str | None = Field(default=None, max_length=1000)
    delivery_areas: list[str] | None = None
    payment_modes: list[str] | None = None

    @field_validator("payment_modes")
    @classmethod
    def _no_cash_on_delivery(cls, v: list[str] | None) -> list[str] | None:
        """Cash on delivery is not a payment option ChatDeal offers (founder, 2026-12-15): it is dropped, never stored."""
        return None if v is None else [m for m in v if m.strip().lower() != "cash on delivery"]
    returns: str | None = Field(default=None, max_length=1500)
    phone: str | None = Field(default=None, max_length=40)
    facts: list[str] | None = Field(default=None, max_length=60)


class BusinessPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=40, description="The shop's web address: /app/<slug>")
    timezone: str | None = Field(default=None, max_length=60)
    billing_email: str | None = Field(default=None, max_length=254, description="The business email: the one address for all mail about the business (payments and invoices, plan and usage, support, account). Never chats, hand-overs or pings. Empty clears it.")
    profile: ProfileIn | None = None
    sales_settings: SalesSettingsIn | None = None
    conversation_settings: ConversationSettingsIn | None = None
    timing_params: TimingIn | None = None


class NumberOut(BaseModel):
    id: uuid.UUID
    channel: str
    display_phone: str
    verified_name: str | None
    status: str
    quality_rating: str | None
    status_reason: str | None
    coexistence: bool


class BusinessOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    timezone: str
    billing_email: str | None = None
    status: str
    ai_enabled: bool
    plan: str
    profile: dict[str, Any]
    sales_settings: dict[str, Any]
    conversation_settings: dict[str, Any]
    timing_params: dict[str, Any]
    limits: dict[str, Any]
    numbers: list[NumberOut]
    deletion_scheduled_for: datetime | None = None      # set while the owner's deletion request is waiting out its grace period


class TeamMemberOut(BaseModel):
    id: uuid.UUID
    name: str
    phone: str
    role: Literal["owner", "staff"]
    notify: bool


class TeamIn(BaseModel):
    phone: str = Field(min_length=7, max_length=20)
    name: str = Field(min_length=1, max_length=80)
    role: Literal["owner", "staff"] = "staff"


class TeamPatch(BaseModel):
    notify: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=80)


async def _load(rt: Runtime, p: Principal) -> BusinessOut:
    async with tx(rt, p) as c:
        b = await (await c.execute("SELECT * FROM businesses WHERE id=%s", (p.bid,))).fetchone()
        ns = await (await c.execute("SELECT * FROM whatsapp_numbers WHERE removed_at IS NULL ORDER BY created_at")).fetchall()
    return BusinessOut(deletion_scheduled_for=await deletion_date(rt.db, p.bid), **{k: b[k] for k in ("id", "name", "slug", "timezone", "billing_email", "status", "ai_enabled", "plan", "profile", "sales_settings", "conversation_settings", "timing_params", "limits")},
                       numbers=[NumberOut(**{k: n[k] for k in ("id", "channel", "display_phone", "verified_name", "status", "quality_rating", "status_reason", "coexistence")}) for n in ns])


@router.get("/business", response_model=BusinessOut)
async def get_business(rt: RT, p: Tenant) -> BusinessOut:
    return await _load(rt, p)


@router.patch("/business", response_model=BusinessOut)
async def patch_business(body: BusinessPatch, rt: RT, p: Owner) -> BusinessOut:
    async with tx(rt, p) as c:
        d = body.model_dump(exclude_unset=True, mode="json", exclude_none=False)
        if "name" in d and d["name"]:
            await c.execute("UPDATE businesses SET name=%s WHERE id=%s", (d["name"], p.bid))
        if d.get("slug"):
            reason = valid_slug(d["slug"])
            if reason:
                raise ApiError(422, "invalid_slug", reason)
            async with rt.db.system_tx() as sc:
                taken = await (await sc.execute("SELECT 1 FROM businesses WHERE slug=%s AND id<>%s", (d["slug"], p.bid))).fetchone()
            if taken:
                raise ApiError(409, "slug_taken", "That web address is already used. Try another.")
            await c.execute("UPDATE businesses SET slug=%s WHERE id=%s", (d["slug"], p.bid))
            await repo.audit(c, p.bid, p.account_id, "owner", "slug.changed", "business", str(p.bid), {"slug": d["slug"]})
        if "billing_email" in d:
            email = (d["billing_email"] or "").strip()
            current = (await (await c.execute("SELECT billing_email FROM businesses WHERE id=%s", (p.bid,))).fetchone() or {}).get("billing_email")
            if email and email.lower() != (current or "").lower():       # a new address is kept only through POST /business/email/verify (ADR 0084)
                raise ApiError(422, "email_not_verified", "Confirm this email with the code we send to it first.")
            if not email and current:
                await c.execute("UPDATE businesses SET billing_email=NULL WHERE id=%s", (p.bid,))
                await repo.audit(c, p.bid, p.account_id, "owner", "billing_email.changed", "business", str(p.bid), {"set": False})
        if "timezone" in d and d["timezone"]:
            from zoneinfo import ZoneInfo
            try:
                ZoneInfo(d["timezone"])
            except Exception as e:  # noqa: BLE001
                raise ApiError(422, "invalid_timezone", "Unknown timezone.") from e
            await c.execute("UPDATE businesses SET timezone=%s WHERE id=%s", (d["timezone"], p.bid))
        for col in ("profile", "sales_settings", "conversation_settings", "timing_params"):
            if col in d and d[col] is not None:
                patch = {k: v for k, v in d[col].items() if v is not None or col == "profile"}
                if col == "timing_params":
                    for k in ("read_delay", "typing_ms_per_char", "part_gap"):
                        if k in patch and patch[k]["min_ms"] > patch[k]["max_ms"]:
                            raise ApiError(422, "invalid_timing", f"{k}: min must not exceed max.")
                await c.execute(f"UPDATE businesses SET {col} = {col} || %s::jsonb WHERE id=%s", (jsonb(patch), p.bid))  # noqa: S608
                await repo.audit(c, p.bid, p.account_id, "owner", f"{col}.updated", "business", str(p.bid), {"fields": sorted(patch)})
    return await _load(rt, p)


@router.get("/numbers", response_model=list[NumberOut])
async def numbers(rt: RT, p: Tenant) -> Any:
    return (await _load(rt, p)).numbers


class ConnectIn(BaseModel):
    """What the browser hands back after Meta's Embedded Signup popup finishes."""
    code: str = Field(min_length=10, max_length=2000, description="Short-lived authorization code from the Embedded Signup flow.")
    waba_id: str = Field(min_length=3, max_length=40)
    phone_number_id: str = Field(min_length=3, max_length=40)
    coexistence: bool = Field(default=False, description="True when the number stays on the WhatsApp Business app.")


@router.post("/numbers/connect", response_model=NumberOut, status_code=201,
             summary="Finish Meta Embedded Signup for the owner's WhatsApp number (owner)")
async def connect_number(body: ConnectIn, rt: RT, p: Owner) -> Any:
    await rt.billing.check_limit(p.bid, "numbers")
    s = rt.settings
    if not (s.meta_app_id and s.meta_config_id):
        raise ApiError(503, "signup_unavailable", "Connecting a WhatsApp number is not switched on yet. Your ChatDeal contact can connect it for you.")
    # The web component does not talk to Meta (ADR 0025): it asks the gateway to complete the sign-up and waits for the answer.
    async with tx(rt, p) as c:
        req = required(await (await c.execute(
            "INSERT INTO number_connect_requests (business_id, code, waba_id, phone_number_id, coexistence) VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (p.bid, body.code, body.waba_id, body.phone_number_id, body.coexistence))).fetchone(), "connect request")
        await emit(c, "number.connect_requested", {"request_id": req["id"]}, business_id=p.bid)

    async def look() -> dict[str, Any] | None:
        async with tx(rt, p) as c:
            r = await (await c.execute("SELECT * FROM number_connect_requests WHERE id=%s", (req["id"],))).fetchone()
        return r if r and r["status"] != "pending" else None

    async def give_up() -> dict[str, Any] | None:
        async with tx(rt, p) as c:
            r = await (await c.execute(
                "UPDATE number_connect_requests SET status='failed', code=NULL, error_status=502, error_code='gateway_unavailable', "
                "error_message=%s, finished_at=now() WHERE id=%s AND status='pending' RETURNING *",
                ("We couldn't reach the WhatsApp connection just now. Please try again in a minute.", req["id"]))).fetchone()
        return r

    done = await wait_for_gateway(look, give_up, rt.auth.pump, s.number_connect_wait_s)
    if done["status"] == "failed":
        if done["error_code"] is None:                                  # the number is live on another business (one live row per number, migration 0043)
            raise ApiError(409, "number_taken", "This WhatsApp number is already connected to another business. Disconnect it there first.")
        raise ApiError(done["error_status"] or 422, done["error_code"], done["error_message"] or "Could not connect the number.")
    nid = done["number_id"]
    async with tx(rt, p) as c:
        await repo.audit(c, p.bid, p.account_id, p.role, "number.connected", "whatsapp_number", str(nid), {"coexistence": body.coexistence})
    await _activate_after_number(rt, p)
    return next(n for n in (await _load(rt, p)).numbers if str(n.id) == str(nid))


@router.post("/numbers/test", response_model=NumberOut, status_code=201,
             summary="Add a simulated WhatsApp test number (demo and development only; owner)")
async def add_test_number(rt: RT, p: Owner) -> Any:
    await rt.billing.check_limit(p.bid, "numbers")
    if not rt.settings.simulator_enabled:
        raise ApiError(404, "not_found", "Test numbers are not available in this environment.")
    import secrets
    async with tx(rt, p) as c:
        if await (await c.execute("SELECT 1 FROM whatsapp_numbers WHERE channel='simulator' AND status <> 'disconnected' LIMIT 1")).fetchone():
            raise ApiError(409, "test_number_exists", "You already have a test number. One is enough to try the assistant.")
    phone = f"+9190{secrets.randbelow(10**8):08d}"
    nid = await add_simulated_number(rt.db, p.bid, phone, verified_name=None)
    async with tx(rt, p) as c:
        await repo.audit(c, p.bid, p.account_id, p.role, "number.test_added", "whatsapp_number", str(nid))
    await _activate_after_number(rt, p)
    return next(n for n in (await _load(rt, p)).numbers if str(n.id) == str(nid))


class RemoveNumberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    last_digits: str = Field(pattern=r"^[0-9]{4}$", description="The last four digits of the number, typed by the person removing it")
    reason: Literal["changed_number", "stopped_using", "not_working_well", "too_expensive", "other"]
    note: str | None = Field(default=None, max_length=300)


@router.post("/numbers/{number_id}/remove", status_code=204, summary="Remove a WhatsApp number from the assistant (owner; typed confirmation)")
async def remove_number(number_id: uuid.UUID, body: RemoveNumberIn, rt: RT, p: Owner) -> Response:
    """Customers who message this number stop getting the assistant's replies. Deliberate on purpose: the owner types the last four
    digits and gives a reason. The row stays (history, audit) and the number can be connected again later."""
    async with tx(rt, p) as c:
        n = await (await c.execute("SELECT id, display_phone, channel FROM whatsapp_numbers WHERE id=%s AND removed_at IS NULL FOR UPDATE",
                                   (number_id,))).fetchone()
        if n is None:
            raise ApiError(404, "not_found", "That number is not connected to this business.")
        if not str(n["display_phone"]).endswith(body.last_digits):
            raise ApiError(422, "confirmation_mismatch", "The last four digits do not match this number.")
        await c.execute("UPDATE whatsapp_numbers SET status='disconnected', status_reason='Removed by the business', removed_at=now(), "
                        "access_token_enc=NULL, updated_at=now() WHERE id=%s", (number_id,))
        await repo.audit(c, p.bid, p.account_id, p.role, "number.removed", "whatsapp_number", str(number_id),
                         {"reason": body.reason, "note": (body.note or "").strip() or None, "channel": n["channel"]})
        live = (await (await c.execute("SELECT count(*) AS n FROM whatsapp_numbers WHERE status <> 'disconnected'")).fetchone())["n"]
        if live == 0:
            await c.execute("UPDATE businesses SET ai_enabled=false WHERE id=%s", (p.bid,))      # nothing left to answer on
    return Response(status_code=204)


async def _activate_after_number(rt: Runtime, p: Principal) -> None:
    """A shop that finished onboarding without a number starts answering as soon as one is connected."""
    async with tx(rt, p) as c:
        row = await (await c.execute("SELECT status, onboarding FROM businesses WHERE id=%s", (p.bid,))).fetchone()
        if row and row["status"] == "active":
            await c.execute("UPDATE businesses SET ai_enabled=true WHERE id=%s", (p.bid,))


# ---- team (numbers are identities: adding a person means adding their WhatsApp number)
@router.get("/team", response_model=list[TeamMemberOut])
async def team(rt: RT, p: Tenant) -> Any:
    async with tx(rt, p) as c:
        rows = await (await c.execute(
            "SELECT bu.id, bu.name, a.phone, bu.role, bu.notify FROM business_users bu JOIN accounts a ON a.id=bu.account_id ORDER BY bu.created_at")).fetchall()
    return rows


@router.post("/team", response_model=TeamMemberOut, status_code=201)
async def add_member(body: TeamIn, rt: RT, p: Owner) -> Any:
    await rt.billing.check_limit(p.bid, "team")
    try:
        phone = normalize_phone(body.phone)
    except ValueError as e:
        raise ApiError(422, "invalid_phone", "Enter a valid mobile number with country code.") from e
    async with rt.db.system_tx() as s:
        acct_id = await upsert_account(s, phone, body.name)
    async with tx(rt, p) as c:
        r = required(await (await c.execute(
            "INSERT INTO business_users (business_id, account_id, name, role) VALUES (%s,%s,%s,%s) RETURNING id, name, role, notify",
            (p.bid, acct_id, body.name, body.role))).fetchone(), "team member")
        await repo.audit(c, p.bid, p.account_id, "owner", "team.added", "business_user", str(r["id"]), {"role": body.role})
    return {**r, "phone": phone}


@router.patch("/team/{member_id}", response_model=TeamMemberOut)
async def patch_member(member_id: uuid.UUID, body: TeamPatch, rt: RT, p: Owner) -> Any:
    d = body.model_dump(exclude_unset=True)
    async with tx(rt, p) as c:
        for k, v in d.items():
            if v is not None:
                await c.execute(f"UPDATE business_users SET {k}=%s WHERE id=%s", (v, member_id))  # noqa: S608
        r = await (await c.execute("SELECT bu.id, bu.name, a.phone, bu.role, bu.notify FROM business_users bu JOIN accounts a ON a.id=bu.account_id WHERE bu.id=%s", (member_id,))).fetchone()
    if r is None:
        raise ApiError(404, "not_found", "Team member not found.")
    return r


@router.delete("/team/{member_id}", status_code=204)
async def remove_member(member_id: uuid.UUID, rt: RT, p: Owner) -> None:
    async with tx(rt, p) as c:
        row = await (await c.execute("SELECT account_id, role FROM business_users WHERE id=%s", (member_id,))).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "Team member not found.")
        if row["account_id"] == p.account_id:
            raise ApiError(409, "cannot_remove_self", "You can't remove yourself.")
        owners = (await (await c.execute("SELECT count(*) AS n FROM business_users WHERE role='owner'")).fetchone())["n"]
        if row["role"] == "owner" and owners <= 1:
            raise ApiError(409, "last_owner", "A business needs at least one owner.")
        await c.execute("SELECT soft_delete('business_users', %s, %s, 'removed by an owner')", (member_id, p.account_id))   # kept, hidden (ADR 0088)
        await repo.audit(c, p.bid, p.account_id, "owner", "team.removed", "business_user", str(member_id))


# ---- the owner's own data (DPDP: access and erasure without needing the platform team)
@router.get("/business/export", summary="Download all of your shop's data as JSON (never includes lowest prices, tokens or secrets)")
async def export_my_data(rt: RT, p: Owner) -> Response:
    import json
    data = await export_tenant(rt.db, p.bid)
    async with tx(rt, p) as c:
        await repo.audit(c, p.bid, p.account_id, "owner", "data.exported", "business", str(p.bid))
    return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="my-shop-data.json"'})


@router.delete("/business", summary="Delete your shop and every trace of its data after a grace period (60 days by default); you can cancel until then")
async def delete_my_business(rt: RT, p: Owner, confirm_name: Annotated[str, Query(min_length=1)]) -> dict[str, Any]:
    if p.impersonated_by is not None:
        raise ApiError(403, "forbidden", "Support sessions cannot delete a business; the owner must do it.")
    async with tx(rt, p) as c:
        row = required(await (await c.execute("SELECT name FROM businesses WHERE id=%s", (p.bid,))).fetchone(), "business")
    if row["name"] != confirm_name:
        raise ApiError(422, "confirmation_mismatch", "Type the shop name exactly to confirm deletion.")
    when = await request_deletion(rt.db, p.bid, p.account_id, rt.settings.deletion_grace_days)
    async with rt.db.system_tx() as s:
        await enqueue(s, p.bid, "deletion_requested", {"delete_on": when}, f"deletion_requested:{p.bid}:{when:%Y-%m-%d}")
    return {"scheduled_for": when, "grace_days": rt.settings.deletion_grace_days}


@router.post("/business/deletion/cancel", summary="Cancel a scheduled deletion; the assistant and renewals go back as they were")
async def cancel_my_deletion(rt: RT, p: Owner) -> dict[str, bool]:
    if p.impersonated_by is not None:
        raise ApiError(403, "forbidden", "Support sessions cannot change a deletion; the owner must do it.")
    if not await cancel_deletion(rt.db, p.bid, p.account_id):
        raise ApiError(404, "not_found", "No deletion is scheduled for this shop.")
    return {"cancelled": True}


class PlatformAccessOut(BaseModel):
    id: int
    action: str
    created_at: Any
    reason: str | None
    detail: dict[str, Any]


@router.get("/business/platform-access", response_model=list[PlatformAccessOut],
            summary="Who from the platform team looked at your shop's data, when, and why (ADR 0028)")
async def platform_access(rt: RT, p: Owner) -> Any:
    async with tx(rt, p) as c:
        rows = await (await c.execute(
            "SELECT id, action, created_at, detail->>'reason' AS reason, detail FROM audit_log WHERE action LIKE 'platform.%%' ORDER BY id DESC LIMIT 100")).fetchall()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ the business email, proven by a code (ADR 0084)
EMAIL_RE = r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+"
EMAIL_CODE_MINUTES = 10
EMAIL_CODES_PER_HOUR = 5
EMAIL_CODE_TRIES = 5


class EmailCodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)


class EmailVerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=4, max_length=12)


class EmailCodeSent(BaseModel):
    email: str
    minutes: int


class EmailVerified(BaseModel):
    billing_email: str


def _code_hash(rt: Runtime, vid: uuid.UUID, code: str) -> str:
    key = hashlib.sha256(b"business-email-code:" + str(rt.settings.otp_secret or rt.settings.jwt_secret).encode()).digest()
    return hmac.new(key, f"{vid}:{code}".encode(), hashlib.sha256).hexdigest()


@router.post("/business/email/code", response_model=EmailCodeSent, summary="Send a code to a new business email (from authenticator@)")
async def email_code(body: EmailCodeIn, rt: RT, p: Owner) -> Any:
    email = body.email.strip()
    if not re.fullmatch(EMAIL_RE, email):
        raise ApiError(422, "invalid_email", "That does not look like an email address.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    vid = uuid.uuid4()
    async with rt.db.system_tx() as c:
        recent = (await (await c.execute("SELECT count(*) AS n FROM email_verifications WHERE business_id=%s AND created_at > now() - interval '1 hour'",
                                          (p.bid,))).fetchone())["n"]
        if recent >= EMAIL_CODES_PER_HOUR:
            raise ApiError(429, "too_many_codes", "Too many codes asked for. Please try again in an hour.")
        await c.execute("UPDATE email_verifications SET used_at=now() WHERE business_id=%s AND used_at IS NULL", (p.bid,))   # only the newest code works
        await c.execute("""INSERT INTO email_verifications (id, business_id, email, code_hash, expires_at)
                           VALUES (%s,%s,%s,%s, now() + make_interval(mins => %s))""", (vid, p.bid, email, _code_hash(rt, vid, code), EMAIL_CODE_MINUTES))
        # the code travels in the outbox row only until it is sent; the mail goes to the address being proven, never elsewhere
        await enqueue(c, p.bid, "email_code", {"code": code, "minutes": EMAIL_CODE_MINUTES, "verification_id": str(vid)}, f"email_code:{vid}")
    return {"email": email, "minutes": EMAIL_CODE_MINUTES}


@router.post("/business/email/verify", response_model=EmailVerified, summary="Confirm the code; the address becomes the business email")
async def email_verify(body: EmailVerifyIn, rt: RT, p: Owner) -> Any:
    email, code = body.email.strip(), body.code.strip()
    wrong = ApiError(422, "wrong_code", "That code is not right or has expired. Ask for a new one.")
    right = False
    async with rt.db.system_tx() as c:
        v = await (await c.execute(
            """SELECT * FROM email_verifications WHERE business_id=%s AND used_at IS NULL AND expires_at > now() ORDER BY created_at DESC LIMIT 1 FOR UPDATE""",
            (p.bid,))).fetchone()
        if v is not None and v["email"].lower() == email.lower() and v["attempts"] < EMAIL_CODE_TRIES:
            right = hmac.compare_digest(v["code_hash"], _code_hash(rt, v["id"], code))
            if right:
                await c.execute("UPDATE email_verifications SET used_at=now() WHERE id=%s", (v["id"],))
                await c.execute("UPDATE mail_outbox SET data = data - 'code' WHERE dedupe_key=%s", (f"email_code:{v['id']}",))     # no plain code left behind
            else:      # counted and committed before the error goes back (raising inside the transaction would roll the count back)
                await c.execute("UPDATE email_verifications SET attempts = attempts + 1 WHERE id=%s", (v["id"],))
    if not right or v is None:
        raise wrong
    async with tx(rt, p) as c:
        await c.execute("UPDATE businesses SET billing_email=%s WHERE id=%s", (v["email"], p.bid))
        await repo.audit(c, p.bid, p.account_id, "owner", "billing_email.changed", "business", str(p.bid), {"set": True, "verified": True})
    return {"billing_email": v["email"]}
