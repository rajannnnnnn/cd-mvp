"""The console's operations API (admin application only). Every action a console admin takes is on the platform audit trail under their name
(`admin:<username>`, ADR 0085). Deleting a business needs its name, a reason and a fresh authenticator code, and a business that makes money is
deleted only after the other admin approves (ADR 0086)."""
from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from salesai.api.deps import RT, Operator
from salesai.api.errors import ApiError
from salesai.api.routes.admin_auth import client_info
from salesai.config import ALL_QUEUES
from salesai.db import jsonb
from salesai.events.outbox import emit
from salesai.modules.tenants import (
    MIN_REASON,
    active_grant,
    add_cloud_number,
    add_simulated_number,
    create_business,
    end_grant,
    export_tenant,
    list_conversations,
    open_grant,
    paid_deletion,
    platform_audit,
    read_messages,
    shop_audit,
)
from salesai.phone import normalize_phone

router = APIRouter(prefix="/operator", tags=["operator"])


class NumberStat(BaseModel):
    display_phone: str
    channel: str
    status: str
    quality: str | None


class TenantRow(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    ai_enabled: bool
    plan: str
    plan_label: str = ""                     # what the console shows: "Growth", "Trial · 5 days left", "Trial lapsed", "Cancelled (was Starter)"
    subscription_status: str | None = None   # trialing | active | past_due | canceled | pilot (none: no subscription row)
    trial_ends_at: datetime | None = None
    makes_money: bool = False                # active or past-due subscription, an invoice paid in 90 days, or an open invoice (ADR 0086)
    created_at: datetime
    owner_phone: str | None
    numbers: list[NumberStat]
    inbound_24h: int
    turns_24h: int
    failed_24h: int
    open_handoffs: int
    cost_inr_24h: float


class NewBusiness(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    owner_name: str = Field(min_length=1, max_length=80)
    owner_phone: str = Field(min_length=7, max_length=20)
    timezone: str = "Asia/Kolkata"
    plan: str = "pilot"
    language: Literal["en", "hi"] = "en"
    simulated_number: str | None = Field(default=None, description="Create a simulated business WhatsApp number (development / demos).")
    ai_enabled: bool = True


class CloudNumberIn(BaseModel):
    phone_number_id: str
    waba_id: str
    display_phone: str
    access_token: str = Field(repr=False)
    coexistence: bool = False
    verified_name: str | None = None


class TenantPatch(BaseModel):
    status: Literal["onboarding", "active", "paused", "churned"] | None = None
    plan: str | None = Field(default=None, max_length=40)
    limits: dict[str, int] | None = None
    ai_enabled: bool | None = None


class AlertOut(BaseModel):
    id: int
    business_id: uuid.UUID | None
    business_name: str | None
    severity: str
    kind: str
    message: str
    created_at: datetime
    resolved_at: datetime | None
    occurrences: int = 1                     # how many times this same cause has happened while open (ADR 0029)
    last_seen_at: datetime | None = None


def plan_label(plan: str | None, status: str | None, trial_ends_at: datetime | None, now: datetime) -> str:
    """The plan as the console says it: the plan's name, a trial with the days left, and a lapsed or cancelled plan said plainly."""
    name = (plan or "").replace("_", " ").strip().title() or "No plan"
    if status is None:
        return name
    if status == "trialing":
        if trial_ends_at is None:
            return "Trial"
        left = (trial_ends_at - now).total_seconds()
        if left <= 0:
            return "Trial lapsed"
        days = math.ceil(left / 86400)
        return f"Trial · {days} day{'' if days == 1 else 's'} left"
    if status == "active":
        return name
    if status == "past_due":
        return f"{name} · payment overdue"
    if status == "canceled":
        return f"Cancelled (was {name})"
    if status == "pilot":
        return "Pilot"
    return f"{name} · {status}"


@router.get("/businesses", response_model=list[TenantRow], summary="Tenants with plan, connection status, quality, AI status, volume and error rates (FR-OP-1)")
async def businesses(rt: RT, p: Operator) -> Any:
    async with rt.db.system_tx() as c:
        rows = await (await c.execute(
            """SELECT b.id, b.name, b.status, b.ai_enabled, b.plan, b.created_at, s.plan AS sub_plan, s.status AS sub_status, s.trial_ends_at,
                 (COALESCE(s.status IN ('active', 'past_due'), false) OR EXISTS (SELECT 1 FROM invoices i WHERE i.business_id = b.id
                     AND (i.status = 'open' OR (i.status = 'paid' AND i.paid_at > now() - make_interval(days => %s))))) AS makes_money,
                 (SELECT a.phone FROM business_users bu JOIN accounts a ON a.id=bu.account_id WHERE bu.business_id=b.id AND bu.role='owner' AND bu.deleted_at IS NULL ORDER BY bu.created_at LIMIT 1) AS owner_phone,
                 COALESCE((SELECT json_agg(json_build_object('display_phone', n.display_phone, 'channel', n.channel, 'status', n.status, 'quality', n.quality_rating)) FROM whatsapp_numbers n WHERE n.business_id=b.id), '[]'::json) AS numbers,
                 (SELECT count(*) FROM messages m WHERE m.business_id=b.id AND m.direction='in' AND m.created_at > now() - interval '24 hours') AS inbound_24h,
                 (SELECT count(*) FROM turns t WHERE t.business_id=b.id AND t.created_at > now() - interval '24 hours') AS turns_24h,
                 (SELECT count(*) FROM messages m WHERE m.business_id=b.id AND m.direction='out' AND m.status='failed' AND m.created_at > now() - interval '24 hours') AS failed_24h,
                 (SELECT count(*) FROM handoffs h WHERE h.business_id=b.id AND h.status='open') AS open_handoffs,
                 (SELECT COALESCE(sum(cost_micros),0) FROM turns t WHERE t.business_id=b.id AND t.created_at > now() - interval '24 hours') AS cost_micros
               FROM businesses b LEFT JOIN subscriptions s ON s.business_id = b.id ORDER BY b.created_at DESC""", (paid_deletion.MONEY_DAYS,))).fetchall()
    now = datetime.now(UTC)
    return [TenantRow(**{**{k: r[k] for k in ("id", "name", "status", "ai_enabled", "plan", "created_at", "owner_phone", "numbers")}, "inbound_24h": int(r["inbound_24h"]),
                         "plan_label": plan_label(r["sub_plan"] or r["plan"], r["sub_status"], r["trial_ends_at"], now), "subscription_status": r["sub_status"],
                         "trial_ends_at": r["trial_ends_at"], "makes_money": bool(r["makes_money"]),
                         "turns_24h": int(r["turns_24h"]), "failed_24h": int(r["failed_24h"]), "open_handoffs": int(r["open_handoffs"]),
                         "cost_inr_24h": round(int(r["cost_micros"]) / 1_000_000, 4)}) for r in rows]


@router.post("/businesses", response_model=TenantRow, status_code=201, summary="Onboard a business (FR-ON-1)")
async def create(body: NewBusiness, rt: RT, p: Operator) -> Any:
    try:
        owner = normalize_phone(body.owner_phone)
    except ValueError as e:
        raise ApiError(422, "invalid_phone", "Enter a valid mobile number with country code.") from e
    cb = await create_business(rt.db, rt.settings.master_key_or_none, name=body.name, owner_phone=owner, owner_name=body.owner_name, timezone=body.timezone,
                               plan=body.plan, language=body.language, ai_enabled=body.ai_enabled)
    if body.simulated_number:
        if not rt.settings.simulator_enabled:
            raise ApiError(409, "simulator_disabled", "The simulator is disabled in this environment.")
        await add_simulated_number(rt.db, cb.business_id, body.simulated_number, verified_name=body.name)
    async with rt.db.system_tx() as s:
        await platform_audit(s, actor_account_id=p.account_id, actor_label=p.actor, action="tenant.created", business_id=cb.business_id,
                             detail={"business_name": body.name, "plan": body.plan, "simulated_number": bool(body.simulated_number)})
    rows = [r for r in await businesses(rt, p) if r.id == cb.business_id]
    return rows[0]


@router.post("/businesses/{business_id}/numbers", status_code=201, summary="Register a WhatsApp Cloud API number manually for a pilot (FR-ON-3)")
async def add_number(business_id: uuid.UUID, body: CloudNumberIn, rt: RT, p: Operator) -> dict[str, str]:
    nid = await add_cloud_number(rt.db, rt.vault, business_id, phone_number_id=body.phone_number_id, waba_id=body.waba_id,
                                 display_phone=body.display_phone, access_token=body.access_token, coexistence=body.coexistence, verified_name=body.verified_name)
    async with rt.db.system_tx() as s:
        await platform_audit(s, actor_account_id=p.account_id, actor_label=p.actor, action="tenant.number_added", business_id=business_id,
                             detail={"display_phone": body.display_phone, "coexistence": body.coexistence})
    return {"id": str(nid)}


@router.patch("/businesses/{business_id}", status_code=204)
async def patch_business(business_id: uuid.UUID, body: TenantPatch, rt: RT, p: Operator) -> None:
    d = body.model_dump(exclude_unset=True)
    if d.get("ai_enabled"):
        await rt.billing.assert_can_run(business_id)     # the assistant is the platform team's switch; an ended subscription still blocks it
    async with rt.db.tenant(business_id) as c:
        for k, v in d.items():
            if v is None:
                continue
            await c.execute(f"UPDATE businesses SET {k}=%s WHERE id=%s", (jsonb(v) if k == "limits" else v, business_id))  # noqa: S608
        await c.execute("INSERT INTO audit_log (business_id, actor_account_id, actor_label, action, entity, detail) VALUES (%s,%s,'operator','operator.updated','business',%s)",
                        (business_id, p.account_id, jsonb({"fields": sorted(d)})))      # the shop's own view says "operator"; the platform trail names the admin
    async with rt.db.system_tx() as s:                  # the platform's own trail outlives the shop (ADR 0030)
        await platform_audit(s, actor_account_id=p.account_id, actor_label=p.actor, action="operator.updated",
                             business_id=business_id, detail={"fields": sorted(d), **({"ai_enabled": d["ai_enabled"]} if "ai_enabled" in d else {})})


class Reason(BaseModel):
    reason: str = Field(min_length=MIN_REASON, max_length=300, description="Why you need this. The shop's owner can read it; do not put a customer's name here.")


class GrantIn(Reason):
    minutes: int = Field(15, ge=1, le=60)


@router.post("/businesses/{business_id}/impersonate", summary="Short-lived owner access for support: needs a stated reason, which the shop can see (audited)")
async def impersonate(business_id: uuid.UUID, body: Reason, rt: RT, p: Operator) -> dict[str, Any]:
    pair = await rt.auth.impersonate(p, business_id, None)
    reason = body.reason.strip()
    async with rt.db.system_tx() as s:
        await platform_audit(s, actor_account_id=p.account_id, actor_label=p.actor, action="operator.impersonation",
                             business_id=business_id, detail={"expires_in": pair.expires_in, "reason": reason})
    await shop_audit(rt.db, business_id, p.account_id, "platform.impersonated", {"reason": reason, "minutes": pair.expires_in // 60})
    return {"access_token": pair.access_token, "refresh_token": pair.refresh_token, "expires_in": pair.expires_in, "business_id": str(business_id), "role": "owner"}


# ---------------------------------------------------------------- break-glass: reading a shop's conversations (ADR 0028)
@router.post("/businesses/{business_id}/break-glass", status_code=201, summary="Open a time-boxed grant to read this shop's conversations (needs a reason; audited; the shop can see it)")
async def open_break_glass(business_id: uuid.UUID, body: GrantIn, rt: RT, p: Operator) -> dict[str, Any]:
    return await open_grant(rt.db, p.account_id, business_id, body.reason, body.minutes, actor_label=p.actor)


async def _grant(rt: Any, p: Any, business_id: uuid.UUID, grant: uuid.UUID | None) -> dict[str, Any]:
    g = await active_grant(rt.db, p.account_id, business_id, grant)
    if g is None:
        raise ApiError(403, "break_glass_required", "Reading a shop's conversations needs an open break-glass grant for that shop. Open one with a reason first.")
    return g


@router.get("/businesses/{business_id}/conversations", summary="A shop's conversations (break-glass: needs ?grant=)")
async def break_glass_conversations(business_id: uuid.UUID, rt: RT, p: Operator, grant: uuid.UUID | None = None) -> list[dict[str, Any]]:
    return await list_conversations(rt.db, await _grant(rt, p, business_id, grant), actor_label=p.actor)


@router.get("/businesses/{business_id}/conversations/{conversation_id}/messages", summary="One conversation's messages (break-glass: needs ?grant=)")
async def break_glass_messages(business_id: uuid.UUID, conversation_id: uuid.UUID, rt: RT, p: Operator, grant: uuid.UUID | None = None) -> list[dict[str, Any]]:
    return await read_messages(rt.db, await _grant(rt, p, business_id, grant), conversation_id, actor_label=p.actor)


@router.delete("/break-glass/{grant_id}", status_code=204, summary="End a grant now")
async def end_break_glass(grant_id: uuid.UUID, rt: RT, p: Operator) -> None:
    if not await end_grant(rt.db, p.account_id, grant_id, actor_label=p.actor):
        raise ApiError(404, "not_found", "That grant is not open.")


@router.get("/businesses/{business_id}/meta-usage", summary="Estimated Meta message charges for a shop's month (ADR 0026)")
async def meta_usage(business_id: uuid.UUID, rt: RT, p: Operator,
                     month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM, UTC")]) -> dict[str, Any]:
    """Delivered messages per number, the free allowance, who pays (the shop's own WhatsApp account or ours) and an
    estimated cost. Platform-only: a shop never sees this view. Meta's invoice is the source of truth."""
    year, mon = (int(x) for x in month.split("-"))
    return await rt.meta_usage.month(business_id, year, mon)


@router.get("/businesses/{business_id}/export", summary="Per-tenant data export (no floors, tokens or secrets)")
async def export(business_id: uuid.UUID, rt: RT, p: Operator) -> dict[str, Any]:
    out = await export_tenant(rt.db, business_id)
    async with rt.db.system_tx() as s:
        await platform_audit(s, actor_account_id=p.account_id, actor_label=p.actor, action="tenant.exported", business_id=business_id)
    return out


# ---------------------------------------------------------------- deleting a business (ADR 0086): never easy, and never alone for one that makes money
class DeleteIn(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=120, description="the business's name, exactly")
    reason: str = Field(min_length=paid_deletion.MIN_DELETE_REASON, max_length=300, description="why it is being deleted; kept on the platform trail")
    code: str = Field(min_length=1, max_length=12, description="a fresh authenticator code of the admin asking")


class DecideIn(BaseModel):
    code: str = Field(min_length=1, max_length=12, description="a fresh authenticator code of the admin deciding")
    note: str | None = Field(None, max_length=300)


class DeletionRequestOut(BaseModel):
    id: uuid.UUID
    business_id: uuid.UUID | None
    business_name: str
    reason: str
    money: dict[str, Any]
    asked_by: uuid.UUID
    asked_by_username: str
    asked_at: datetime
    expires_at: datetime
    cooling_off_until: datetime | None = None
    status: str = Field(description="pending | approved | executed | refused | cancelled | expired")
    decided_by_username: str | None
    decided_at: datetime | None
    note: str | None
    executed_at: datetime | None
    mine: bool = False


def _refused(e: paid_deletion.DeletionRefused) -> ApiError:
    return ApiError(e.status, e.code, e.message)


def _mine(p: Any, r: dict[str, Any]) -> dict[str, Any]:
    return {**r, "mine": r["asked_by"] == p.account_id}


@router.get("/businesses/{business_id}/deletion", summary="Before deleting: does this business make money (plan, status, money received in 90 days, open invoices)?")
async def deletion_facts(business_id: uuid.UUID, rt: RT, p: Operator) -> dict[str, Any]:
    try:
        return await paid_deletion.describe(rt.db, business_id)
    except paid_deletion.DeletionRefused as e:
        raise _refused(e) from None


@router.post("/businesses/{business_id}/deletion", summary="Delete a business: name, reason and a fresh authenticator code. One that makes money waits for the other admin (202)")
async def delete(business_id: uuid.UUID, body: DeleteIn, rt: RT, p: Operator, request: Request, response: Response) -> dict[str, Any]:
    try:
        await paid_deletion.precheck(rt.db, business_id, body.confirm_name, body.reason)      # before the code: a used code cannot be used again
        admin = await rt.admin_auth.check_code(p, body.code, client_info(rt, request))
        out = await paid_deletion.ask(rt.db, rt.queue, business_id, account_id=p.account_id, username=admin.username, confirm_name=body.confirm_name,
                                      reason=body.reason, admins=len(rt.admin_auth.admins()), media=rt.media)
    except paid_deletion.DeletionRefused as e:
        raise _refused(e) from None
    if "pending" in out:
        response.status_code = 202
        out["pending"] = _mine(p, out["pending"])
    return out


@router.get("/deletions", response_model=list[DeletionRequestOut], summary="Deletion requests for businesses that make money: waiting ones first")
async def deletions(rt: RT, p: Operator, limit: Annotated[int, Query(ge=1, le=100)] = 30) -> Any:
    return [_mine(p, r) for r in await paid_deletion.list_requests(rt.db, limit)]


@router.post("/deletions/{request_id}/approve", summary="Approve another admin's request (deletes the business). Needs your fresh authenticator code")
async def approve_deletion(request_id: uuid.UUID, body: DecideIn, rt: RT, p: Operator, request: Request) -> dict[str, Any]:
    try:
        admin = await rt.admin_auth.check_code(p, body.code, client_info(rt, request))
        return await paid_deletion.approve(rt.db, rt.queue, request_id, account_id=p.account_id, username=admin.username, admins=len(rt.admin_auth.admins()), note=body.note, media=rt.media)
    except paid_deletion.DeletionRefused as e:
        raise _refused(e) from None


@router.post("/deletions/{request_id}/refuse", response_model=DeletionRequestOut, summary="Refuse another admin's request. Needs your fresh authenticator code")
async def refuse_deletion(request_id: uuid.UUID, body: DecideIn, rt: RT, p: Operator, request: Request) -> Any:
    try:
        admin = await rt.admin_auth.check_code(p, body.code, client_info(rt, request))
        return _mine(p, await paid_deletion.refuse(rt.db, request_id, account_id=p.account_id, username=admin.username, note=body.note))
    except paid_deletion.DeletionRefused as e:
        raise _refused(e) from None


@router.post("/deletions/{request_id}/cancel", response_model=DeletionRequestOut, summary="Withdraw a waiting request (either admin; stopping a deletion needs no code)")
async def cancel_deletion_request(request_id: uuid.UUID, rt: RT, p: Operator) -> Any:
    try:
        return _mine(p, await paid_deletion.cancel(rt.db, request_id, account_id=p.account_id, username=rt.admin_auth.admin_of(p).username))
    except paid_deletion.DeletionRefused as e:
        raise _refused(e) from None


@router.get("/alerts", response_model=list[AlertOut])
async def alerts(rt: RT, p: Operator, resolved: bool = False, limit: Annotated[int, Query(ge=1, le=200)] = 100) -> Any:
    async with rt.db.system_tx() as c:
        return await (await c.execute(
            """SELECT a.*, b.name AS business_name FROM operator_alerts a LEFT JOIN businesses b ON b.id=a.business_id
               WHERE (a.resolved_at IS NOT NULL) = %s ORDER BY a.last_seen_at DESC LIMIT %s""", (resolved, limit))).fetchall()


class DeliveryOut(BaseModel):
    id: int
    alert_id: int | None
    kind: str                                # alert | digest | recovery
    severity: str
    sink: str                                # email | webhook | whatsapp
    ok: bool
    provider_ref: str | None = None          # for email through SES: the message id to look up in the SES console
    error: str | None = None
    items: int = 1
    created_at: datetime


@router.get("/alerts/deliveries", response_model=list[DeliveryOut], summary="Every attempt to tell the founder: when, which way, accepted or not (ADR 0053)")
async def alert_deliveries(rt: RT, p: Operator, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> Any:
    async with rt.db.system_tx() as c:
        return await (await c.execute("SELECT * FROM alert_deliveries ORDER BY id DESC LIMIT %s", (limit,))).fetchall()


class ShopMailOut(BaseModel):
    id: int
    business_name: str | None
    purpose: str                             # billing | support | account | updates
    template: str
    status: str                              # pending | sent | failed | skipped
    attempts: int
    provider_ref: str | None = None
    error: str | None = None                 # why it failed or was skipped; never an address
    created_at: datetime
    sent_at: datetime | None = None


@router.get("/mail", response_model=list[ShopMailOut], summary="Mail sent to shop owners: what, to which shop, and whether it went (ADR 0054)")
async def shop_mail(rt: RT, p: Operator, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> Any:
    async with rt.db.system_tx() as c:
        return await (await c.execute(
            """SELECT o.id, b.name AS business_name, o.purpose, o.template, o.status, o.attempts, o.provider_ref, o.error, o.created_at, o.sent_at
               FROM mail_outbox o LEFT JOIN businesses b ON b.id = o.business_id ORDER BY o.id DESC LIMIT %s""", (limit,))).fetchall()


@router.post("/alerts/{alert_id}/resolve", status_code=204)
async def resolve_alert(alert_id: int, rt: RT, p: Operator) -> None:
    async with rt.db.system_tx() as c:
        r = await (await c.execute("UPDATE operator_alerts SET resolved_at=now() WHERE id=%s AND resolved_at IS NULL RETURNING business_id, kind", (alert_id,))).fetchone()
        if r is not None:
            await platform_audit(c, actor_account_id=p.account_id, actor_label=p.actor, action="alert.resolved", business_id=r["business_id"],
                                 detail={"alert_id": alert_id, "kind": r["kind"]})


class QueueOut(BaseModel):
    queue: str
    pending: int
    due: int
    running: int
    dead: int
    oldest_due_age_s: float


class DeadOut(BaseModel):
    id: int
    kind: str
    business_id: uuid.UUID | None
    attempts: int
    last_error: str | None
    finished_at: datetime | None


@router.get("/queues", response_model=list[QueueOut], summary="Depth, age and failure counts per queue")
async def queues(rt: RT, p: Operator) -> Any:
    return [s.__dict__ for s in await rt.queue.stats(list(ALL_QUEUES))]


@router.get("/queues/{queue}/dead", response_model=list[DeadOut], summary="Dead letters with their error")
async def dead(queue: str, rt: RT, p: Operator) -> Any:
    if queue not in ALL_QUEUES:
        raise ApiError(404, "not_found", "Unknown queue.")
    return [{**d, "id": int(d["id"])} for d in await rt.queue.dead_letters(queue)]


@router.post("/queues/{queue}/dead/{job_id}/replay", status_code=204)
async def replay(queue: str, job_id: int, rt: RT, p: Operator) -> None:
    if not await rt.queue.replay_dead(queue, str(job_id)):
        raise ApiError(404, "not_found", "No such dead letter.")
    async with rt.db.system_tx() as c:
        await platform_audit(c, actor_account_id=p.account_id, actor_label=p.actor, action="queue.replayed", business_id=None, detail={"queue": queue, "job_id": job_id})


class WebhookOut(BaseModel):
    id: int
    received_at: datetime
    processed_at: datetime | None
    error: str | None
    summary: str


@router.get("/webhooks", response_model=list[WebhookOut], summary="Raw webhook log (FR-OP-3)")
async def webhooks(rt: RT, p: Operator, limit: Annotated[int, Query(ge=1, le=100)] = 50) -> Any:
    async with rt.db.system_tx() as c:
        rows = await (await c.execute("SELECT id, received_at, processed_at, error, payload, signature_valid FROM webhook_events ORDER BY id DESC LIMIT %s", (limit,))).fetchall()
    out = []
    for r in rows:
        if r["payload"] is None:
            out.append({"id": r["id"], "received_at": r["received_at"], "processed_at": r["processed_at"], "error": r["error"],
                        "summary": "unreadable body" if r["signature_valid"] else "rejected: bad signature"})
            continue
        ch = (r["payload"].get("entry") or [{}])[0].get("changes") or [{}]
        v = ch[0].get("value", {})
        kinds = [k for k in ("messages", "statuses", "message_echoes") if v.get(k)] or [ch[0].get("field", "?")]
        out.append({"id": r["id"], "received_at": r["received_at"], "processed_at": r["processed_at"], "error": r["error"], "summary": ", ".join(kinds)})
    return out


@router.post("/webhooks/{webhook_id}/replay", status_code=202, summary="Re-process a stored webhook (idempotent: duplicates are ignored)")
async def replay_webhook(webhook_id: int, rt: RT, p: Operator) -> None:
    async with rt.db.system_tx() as c:
        if await (await c.execute("SELECT 1 FROM webhook_events WHERE id=%s", (webhook_id,))).fetchone() is None:
            raise ApiError(404, "not_found", "No such webhook.")
        await emit(c, "webhook.received", {"webhook_event_id": webhook_id}, business_id=None)
        await platform_audit(c, actor_account_id=p.account_id, actor_label=p.actor, action="webhook.replayed", business_id=None, detail={"webhook_event_id": webhook_id})


class TurnRow(BaseModel):
    id: uuid.UUID
    business_name: str
    created_at: datetime
    intent: str | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_inr: float
    latency_ms: int | None
    checks_failed: int
    llm_calls: int                      # model calls this turn made (planner + writer attempts + checker), failures included
    llm_calls_by_stage: dict[str, int]


@router.get("/turns", response_model=list[TurnRow], summary="Recent AI turns: decision metadata, model, tokens, cost, latency (FR-OP-2) — no customer content")
async def turns(rt: RT, p: Operator, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> Any:
    async with rt.db.system_tx() as c:
        rows = await (await c.execute(
            """SELECT t.id, b.name AS business_name, t.created_at, t.decision->>'intent' AS intent, t.model, t.input_tokens, t.output_tokens, t.cost_micros, t.latency_ms,
                      CASE WHEN jsonb_typeof(t.decision->'checks'->'attempts') = 'array' THEN jsonb_array_length(t.decision->'checks'->'attempts') ELSE 0 END AS attempts,
                      COALESCE((t.decision->'llm'->>'calls')::int, 0) AS llm_calls, COALESCE(t.decision->'llm'->'by_stage', '{}'::jsonb) AS llm_by_stage
               FROM turns t JOIN businesses b ON b.id=t.business_id ORDER BY t.created_at DESC LIMIT %s""", (limit,))).fetchall()
    return [TurnRow(id=r["id"], business_name=r["business_name"], created_at=r["created_at"], intent=r["intent"], model=r["model"], input_tokens=r["input_tokens"],
                    output_tokens=r["output_tokens"], cost_inr=round((r["cost_micros"] or 0) / 1_000_000, 4), latency_ms=r["latency_ms"], checks_failed=max(0, int(r["attempts"]) - 1),
                    llm_calls=int(r["llm_calls"]), llm_calls_by_stage=dict(r["llm_by_stage"] or {})) for r in rows]


class CostRow(BaseModel):
    business_id: uuid.UUID
    business_name: str
    conversations: int
    turns: int
    tokens: int
    cost_inr: float
    cost_per_conversation_inr: float | None


@router.get("/costs", response_model=list[CostRow], summary="LLM cost per tenant and per conversation (NFR-14)")
async def costs(rt: RT, p: Operator, days: Annotated[int, Query(ge=1, le=90)] = 30) -> Any:
    async with rt.db.system_tx() as c:
        rows = await (await c.execute(
            """SELECT b.id, b.name, count(DISTINCT t.conversation_id) AS conversations, count(t.id) AS turns,
                      COALESCE(sum(COALESCE(t.input_tokens,0)+COALESCE(t.output_tokens,0)),0) AS tokens, COALESCE(sum(t.cost_micros),0) AS micros
               FROM businesses b LEFT JOIN turns t ON t.business_id=b.id AND t.created_at > now() - make_interval(days => %s) GROUP BY b.id, b.name ORDER BY micros DESC""", (days,))).fetchall()
    return [CostRow(business_id=r["id"], business_name=r["name"], conversations=int(r["conversations"]), turns=int(r["turns"]), tokens=int(r["tokens"]),
                    cost_inr=round(int(r["micros"]) / 1e6, 4), cost_per_conversation_inr=round(int(r["micros"]) / 1e6 / int(r["conversations"]), 4) if r["conversations"] else None) for r in rows]


@router.get("/billing", summary="Platform billing summary: subscriptions by status, MRR, collections, outstanding")
async def billing_summary(rt: RT, p: Operator) -> dict[str, Any]:
    return await rt.billing.platform_summary()


@router.get("/invoices", summary="Open invoices across the platform (to reconcile manual payments)")
async def open_invoices(rt: RT, p: Operator) -> list[dict[str, Any]]:
    async with rt.db.system_tx() as c:
        rows = await (await c.execute(
            """SELECT i.id, i.number, i.status, i.total_paise, i.issued_at, i.due_at, b.name AS business_name, i.plan
               FROM invoices i JOIN businesses b ON b.id = i.business_id WHERE i.status='open' ORDER BY i.due_at LIMIT 200""")).fetchall()
    return [dict(r) for r in rows]


@router.post("/invoices/{invoice_id}/mark-paid", summary="Confirm a bank transfer / UPI payment for an invoice")
async def mark_paid(invoice_id: uuid.UUID, rt: RT, p: Operator, reference: Annotated[str | None, Query(max_length=80)] = None) -> dict[str, Any]:
    inv = await rt.billing.settle_manually(invoice_id, reference)
    async with rt.db.system_tx() as c:
        owner = await (await c.execute("SELECT business_id FROM invoices WHERE id=%s", (invoice_id,))).fetchone()
        await platform_audit(c, actor_account_id=p.account_id, actor_label=p.actor, action="invoice.marked_paid", business_id=owner["business_id"] if owner else None,
                             detail={"invoice_id": str(inv["id"]), "number": inv["number"], "reference": reference})
    return {"id": str(inv["id"]), "number": inv["number"], "status": inv["status"]}
