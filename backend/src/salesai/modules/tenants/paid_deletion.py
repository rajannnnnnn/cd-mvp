"""Deleting a business from the console (ADR 0086). A business that makes money is never deleted at once.

Every console delete needs the business's exact name, a written reason and a fresh authenticator code of the admin asking (the route checks the
code). Then:
  * a business that does not make money is deleted at once;
  * a business that makes money (a subscription that is active or past due, an invoice paid in the last 90 days, or an open invoice) is not: the
    request is recorded in `business_deletion_approvals` and the OTHER admin approves (which deletes it) or refuses it, with their own fresh code.
    The asker can never approve their own request; when only one admin is configured, that admin may confirm it themselves after a 24-hour
    cooling-off. Either admin can cancel. A request expires after 72 hours.
Every step goes on the platform audit trail with the admin's username, and asking and executing raise a High platform alert."""
from __future__ import annotations

import uuid
from typing import Any

from salesai.alerts import raise_alert
from salesai.db import Database, jsonb
from salesai.modules.tenants.audit import platform_audit
from salesai.modules.tenants.lifecycle import close_tenant

MONEY_DAYS = 90               # an invoice paid this recently makes a business one that makes money
EXPIRES_HOURS = 72            # a request nobody acted on ends by itself
COOLING_OFF_HOURS = 24        # alone (one admin configured), the asker may confirm only after this long
MIN_DELETE_REASON = 10
PAYING_STATUSES = ("active", "past_due")
OPEN = ("pending", "approved")


class DeletionRefused(Exception):
    """Why a delete, approval, refusal or cancellation cannot go ahead. `code` and `status` map to the API's error."""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


async def money_status(c: Any, business_id: uuid.UUID) -> dict[str, Any]:
    """Whether the business makes money, and the facts behind the answer (shown in the delete dialog and kept on the request)."""
    sub = await (await c.execute("SELECT plan, status, trial_ends_at FROM subscriptions WHERE business_id=%s", (business_id,))).fetchone()
    inv = await (await c.execute(
        """SELECT COALESCE(sum(total_paise) FILTER (WHERE status='paid' AND paid_at > now() - make_interval(days => %s)), 0) AS received,
                  count(*) FILTER (WHERE status='paid' AND paid_at > now() - make_interval(days => %s)) AS paid_n,
                  count(*) FILTER (WHERE status='open') AS open_n,
                  COALESCE(sum(total_paise) FILTER (WHERE status='open'), 0) AS open_paise
             FROM invoices WHERE business_id=%s""", (MONEY_DAYS, MONEY_DAYS, business_id))).fetchone()
    reasons: list[str] = []
    if sub is not None and sub["status"] in PAYING_STATUSES:
        reasons.append(f"subscription_{sub['status']}")
    if inv and int(inv["paid_n"]):
        reasons.append(f"paid_in_last_{MONEY_DAYS}_days")
    if inv and int(inv["open_n"]):
        reasons.append("open_invoice")
    return {"makes_money": bool(reasons), "reasons": reasons, "plan": sub["plan"] if sub else None, "status": sub["status"] if sub else None,
            "trial_ends_at": sub["trial_ends_at"].isoformat() if sub and sub["trial_ends_at"] else None,
            "received_90d_paise": int(inv["received"]) if inv else 0, "open_invoices": int(inv["open_n"]) if inv else 0,
            "open_paise": int(inv["open_paise"]) if inv else 0}


async def describe(db: Database, business_id: uuid.UUID) -> dict[str, Any]:
    """What the delete dialog shows before anything is typed: the name, whether it makes money and why, and any open request."""
    async with db.console_tx() as c:
        b = await (await c.execute("SELECT name FROM businesses WHERE id=%s", (business_id,))).fetchone()
        if b is None:
            raise DeletionRefused("not_found", "Business not found.", 404)
        money = await money_status(c, business_id)
        req = await (await c.execute(f"SELECT * FROM business_deletion_approvals WHERE business_id=%s AND status IN {OPEN}", (business_id,))).fetchone()  # noqa: S608
    return {"business_id": business_id, "name": b["name"], **money, "pending_request": _out(req) if req else None}


def _check_typed(name: str, confirm_name: str, reason: str) -> str:
    if name != confirm_name:
        raise DeletionRefused("confirmation_mismatch", "Type the business name exactly to confirm deletion.", 422)
    reason = reason.strip()
    if len(reason) < MIN_DELETE_REASON:
        raise DeletionRefused("reason_required", f"Write why this business is being deleted (at least {MIN_DELETE_REASON} characters).", 422)
    return reason


async def precheck(db: Database, business_id: uuid.UUID, confirm_name: str, reason: str) -> None:
    """The checks that need no code, done before the code is used (a used code cannot be used again)."""
    async with db.console_tx() as c:
        b = await (await c.execute("SELECT name FROM businesses WHERE id=%s", (business_id,))).fetchone()
    if b is None:
        raise DeletionRefused("not_found", "Business not found.", 404)
    _check_typed(b["name"], confirm_name, reason)


async def ask(db: Database, queue: Any, business_id: uuid.UUID, *, account_id: uuid.UUID, username: str, confirm_name: str, reason: str,
              admins: int, media: Any = None) -> dict[str, Any]:
    """The admin (already proven by a fresh code) asks to delete a business. Not making money: deleted now, returns {"deleted": counts}.
    Making money: recorded, returns {"pending": request}; nothing is deleted."""
    label = f"admin:{username}"
    await expire_due(db)
    async with db.console_tx() as c:
        b = await (await c.execute("SELECT name FROM businesses WHERE id=%s FOR UPDATE", (business_id,))).fetchone()
        if b is None:
            raise DeletionRefused("not_found", "Business not found.", 404)
        reason = _check_typed(b["name"], confirm_name, reason)
        money = await money_status(c, business_id)
        if money["makes_money"]:
            if await (await c.execute(f"SELECT 1 FROM business_deletion_approvals WHERE business_id=%s AND status IN {OPEN}", (business_id,))).fetchone():  # noqa: S608
                raise DeletionRefused("already_requested", "A deletion of this business is already waiting for approval.", 409)
            req = await (await c.execute(
                """INSERT INTO business_deletion_approvals (business_id, business_name, reason, money, asked_by, asked_by_username, expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s, now() + make_interval(hours => %s)) RETURNING *""",
                (business_id, b["name"], reason, jsonb(money), account_id, username, EXPIRES_HOURS))).fetchone()
            assert req is not None
            await platform_audit(c, actor_account_id=account_id, actor_label=label, action="tenant.deletion_asked", business_id=business_id,
                                 detail={"request_id": str(req["id"]), "business_name": b["name"], "reason": reason, "money": money,
                                         "needs": "the other admin" if admins > 1 else f"the same admin again after {COOLING_OFF_HOURS} hours"})
            await raise_alert(c, "high", "paid_business_deletion_asked",
                              f"{username} asked to delete {b['name']}, a business that makes money ({', '.join(money['reasons'])}). "
                              + ("The other admin must approve or refuse it in the console." if admins > 1 else f"It can be confirmed after {COOLING_OFF_HOURS} hours."),
                              business_id=business_id, detail={"request_id": str(req["id"]), "reason": reason, "asked_by": username}, dedup_key=str(req["id"]))
            return {"pending": _out(req)}
    counts = await close_tenant(db, business_id, queue, media)
    async with db.console_tx() as c:                     # recorded after the shop is gone, so it survives the deletion (DPDP)
        await platform_audit(c, actor_account_id=account_id, actor_label=label, action="tenant.deleted", business_id=business_id,
                             detail={"rows_deleted": counts, "business_name": b["name"], "reason": reason, "money": money})
    return {"deleted": counts}


async def approve(db: Database, queue: Any, request_id: uuid.UUID, *, account_id: uuid.UUID, username: str, admins: int, note: str | None = None,
                  media: Any = None) -> dict[str, Any]:
    """The other admin (already proven by a fresh code) approves a request, and the business is deleted. The asker may do it only alone and
    after the cooling-off."""
    label = f"admin:{username}"
    await expire_due(db)
    async with db.console_tx() as c:
        req = await (await c.execute(
            "SELECT *, now() >= asked_at + make_interval(hours => %s) AS cooled FROM business_deletion_approvals WHERE id=%s FOR UPDATE",
            (COOLING_OFF_HOURS, request_id))).fetchone()
        if req is None:
            raise DeletionRefused("not_found", "No such deletion request.", 404)
        if req["status"] not in OPEN:
            raise DeletionRefused("not_pending", f"This request is already {req['status']}.", 409)
        if req["asked_by"] == account_id:
            if admins > 1:
                raise DeletionRefused("other_admin_must_approve", "You asked for this deletion: the other admin must approve it.", 403)
            if not req["cooled"]:
                raise DeletionRefused("cooling_off", f"You are the only admin: you can confirm your own request {COOLING_OFF_HOURS} hours after asking.", 409)
        if req["status"] == "pending":
            await c.execute("UPDATE business_deletion_approvals SET status='approved', decided_by=%s, decided_by_username=%s, decided_at=now(), note=%s WHERE id=%s",
                            (account_id, username, (note or "").strip()[:300] or None, request_id))
            await platform_audit(c, actor_account_id=account_id, actor_label=label, action="tenant.deletion_approved", business_id=req["business_id"],
                                 detail={"request_id": str(request_id), "business_name": req["business_name"], "asked_by": req["asked_by_username"],
                                         "alone_after_cooling_off": req["asked_by"] == account_id})
    if req["business_id"] is None:                       # the business is already gone (deleted some other way): nothing left to do
        async with db.console_tx() as c:
            await c.execute("UPDATE business_deletion_approvals SET status='executed', executed_at=now(), rows_deleted='{}' WHERE id=%s", (request_id,))
        return {"deleted": {}}
    counts = await close_tenant(db, req["business_id"], queue, media)
    async with db.console_tx() as c:
        await c.execute("UPDATE business_deletion_approvals SET status='executed', executed_at=now(), rows_deleted=%s WHERE id=%s", (jsonb(counts), request_id))
        await platform_audit(c, actor_account_id=account_id, actor_label=label, action="tenant.deleted", business_id=req["business_id"],
                             detail={"request_id": str(request_id), "rows_deleted": counts, "business_name": req["business_name"], "reason": req["reason"],
                                     "asked_by": req["asked_by_username"], "approved_by": username, "money": req["money"]})
        await raise_alert(c, "high", "paid_business_deleted",
                          f"{req['business_name']}, a business that made money, was deleted: asked by {req['asked_by_username']}, approved by {username}.",
                          detail={"request_id": str(request_id), "reason": req["reason"]}, dedup_key=str(request_id))
    return {"deleted": counts}


async def refuse(db: Database, request_id: uuid.UUID, *, account_id: uuid.UUID, username: str, note: str | None = None) -> dict[str, Any]:
    """The other admin (already proven by a fresh code) refuses a request. The asker withdraws their own with cancel."""
    async with db.console_tx() as c:
        req = await (await c.execute("SELECT * FROM business_deletion_approvals WHERE id=%s FOR UPDATE", (request_id,))).fetchone()
        if req is None:
            raise DeletionRefused("not_found", "No such deletion request.", 404)
        if req["status"] != "pending":
            raise DeletionRefused("not_pending", f"This request is already {req['status']}.", 409)
        if req["asked_by"] == account_id:
            raise DeletionRefused("own_request", "This is your own request: cancel it instead.", 403)
        row = await (await c.execute(
            "UPDATE business_deletion_approvals SET status='refused', decided_by=%s, decided_by_username=%s, decided_at=now(), note=%s WHERE id=%s RETURNING *",
            (account_id, username, (note or "").strip()[:300] or None, request_id))).fetchone()
        await platform_audit(c, actor_account_id=account_id, actor_label=f"admin:{username}", action="tenant.deletion_refused", business_id=req["business_id"],
                             detail={"request_id": str(request_id), "business_name": req["business_name"], "asked_by": req["asked_by_username"], "note": (note or "").strip()[:300]})
    return _out(row)


async def cancel(db: Database, request_id: uuid.UUID, *, account_id: uuid.UUID, username: str) -> dict[str, Any]:
    """Either admin withdraws a pending request. Stopping a deletion can only make things safer, so it needs a session but no code."""
    async with db.console_tx() as c:
        req = await (await c.execute("SELECT * FROM business_deletion_approvals WHERE id=%s FOR UPDATE", (request_id,))).fetchone()
        if req is None:
            raise DeletionRefused("not_found", "No such deletion request.", 404)
        if req["status"] != "pending":
            raise DeletionRefused("not_pending", f"This request is already {req['status']}.", 409)
        row = await (await c.execute(
            "UPDATE business_deletion_approvals SET status='cancelled', decided_by=%s, decided_by_username=%s, decided_at=now() WHERE id=%s RETURNING *",
            (account_id, username, request_id))).fetchone()
        await platform_audit(c, actor_account_id=account_id, actor_label=f"admin:{username}", action="tenant.deletion_cancelled", business_id=req["business_id"],
                             detail={"request_id": str(request_id), "business_name": req["business_name"], "asked_by": req["asked_by_username"]})
    return _out(row)


async def expire_due(db: Database) -> int:
    """Requests nobody acted on for 72 hours end by themselves. Run whenever the console reads or acts on requests (no timer needed)."""
    async with db.console_tx() as c:
        rows = await (await c.execute(
            """UPDATE business_deletion_approvals SET status='expired', decided_at=now() WHERE status='pending' AND expires_at <= now()
               RETURNING id, business_id, business_name, asked_by_username""")).fetchall()
        for r in rows:
            await platform_audit(c, actor_account_id=None, actor_label="console", action="tenant.deletion_expired", business_id=r["business_id"],
                                 detail={"request_id": str(r["id"]), "business_name": r["business_name"], "asked_by": r["asked_by_username"], "after_hours": EXPIRES_HOURS})
    return len(rows)


async def list_requests(db: Database, limit: int = 30) -> list[dict[str, Any]]:
    """Open requests first, then the most recent decided ones."""
    await expire_due(db)
    async with db.console_tx() as c:
        rows = await (await c.execute(
            f"""SELECT *, asked_at + make_interval(hours => %s) AS cooling_off_until FROM business_deletion_approvals
                ORDER BY (status IN {OPEN}) DESC, asked_at DESC LIMIT %s""", (COOLING_OFF_HOURS, limit))).fetchall()  # noqa: S608
    return [_out(r) for r in rows]


def _out(r: Any) -> dict[str, Any]:
    keys = ("id", "business_id", "business_name", "reason", "money", "asked_by_username", "asked_at", "expires_at", "status", "decided_by_username",
            "decided_at", "note", "executed_at")
    out = {k: r[k] for k in keys}
    out["asked_by"] = r["asked_by"]
    out["cooling_off_until"] = r.get("cooling_off_until")
    return out
