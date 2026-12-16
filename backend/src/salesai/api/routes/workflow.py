from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from salesai.api.deps import RT, Tenant, tx
from salesai.api.errors import ApiError
from salesai.modules.handoffs import answer_gap, category, is_full, resolve_handoff
from salesai.modules.sales import close_deal

router = APIRouter(tags=["workflow"])


class Who(BaseModel):
    id: uuid.UUID
    name: str | None
    phone: str


class DealOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID | None = Field(description="empty once the chat it came from has passed its retention window; the deal stays")
    kind: Literal["order", "visit"]
    status: Literal["pending", "won", "lost"]
    value: str | None
    items: list[dict[str, Any]]
    details: dict[str, Any]
    created_at: datetime
    closed_at: datetime | None
    customer: Who | None = Field(description="empty once the chat has passed its retention window or the customer was erased")


class CloseIn(BaseModel):
    status: Literal["won", "lost"]
    lost_reason: str | None = Field(default=None, max_length=200)


class ExcerptLine(BaseModel):
    who: Literal["customer", "ai", "owner", "system"]
    text: str
    at: datetime


class HandoffOut(BaseModel):
    """One chat that needs the business (ADR 0089): every open reason in it, the conversation around the moment it was raised, and how many
    messages came after."""
    id: uuid.UUID                     # the first open handoff of the chat; resolving it marks the whole chat handled
    conversation_id: uuid.UUID
    reason: str                       # the most important open reason
    reasons: list[str]
    category: str                     # what the owner must do: reply | price | question | problem (ADR 0089)
    categories: list[str]
    kind: Literal["full", "ping"]     # full: the AI stepped back and the customer waits for a person; ping: the AI keeps helping
    note: str | None
    status: Literal["open", "resolved"]
    created_at: datetime              # when it was first raised
    resolved_at: datetime | None
    customer: Who
    last_message: str | None
    excerpt: list[ExcerptLine] = []   # up to 4 messages, ending at the moment it was raised
    more_after: int = 0               # messages since then ("+3 more")


class GapOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID | None
    question: str
    answer: str | None
    status: Literal["open", "answered", "dismissed"]
    created_at: datetime


class AnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=1000)
    confirm: bool = Field(description="Must be true: the owner confirms the answer becomes a business fact (FR-HO-2).")


def _who(r: dict[str, Any]) -> Who:
    return Who(id=r["cid"], name=r["cname"], phone="+" + r["wa_id"])


def _maybe_who(r: dict[str, Any]) -> Who | None:
    return _who(r) if r["cid"] else None


@router.get("/deals", response_model=list[DealOut])
async def deals(rt: RT, p: Tenant, status: Literal["pending", "won", "lost"] | None = None, kind: Literal["order", "visit"] | None = None,
                limit: Annotated[int, Query(ge=1, le=200)] = 100) -> Any:
    async with tx(rt, p) as c:
        rows = await (await c.execute(
            """SELECT d.*, cu.id AS cid, cu.name AS cname, cu.wa_id FROM deals d LEFT JOIN conversations cv ON cv.id=d.conversation_id
                    LEFT JOIN customers cu ON cu.id=cv.customer_id AND cu.erased_at IS NULL
               WHERE (%s::text IS NULL OR d.status=%s) AND (%s::text IS NULL OR d.kind=%s) ORDER BY d.created_at DESC LIMIT %s""", (status, status, kind, kind, limit))).fetchall()
    return [DealOut(id=r["id"], conversation_id=r["conversation_id"], kind=r["kind"], status=r["status"], value=str(r["value"]) if r["value"] is not None else None,
                    items=r["items"], details=r["details"], created_at=r["created_at"], closed_at=r["closed_at"], customer=_maybe_who(r)) for r in rows]


@router.post("/deals/{deal_id}/close", status_code=204, summary="The owner marks a captured commitment won or lost")
async def close(deal_id: uuid.UUID, body: CloseIn, rt: RT, p: Tenant) -> None:
    async with tx(rt, p) as c:
        if not await close_deal(c, p.bid, deal_id, body.status, p.account_id, body.lost_reason):
            raise ApiError(404, "not_found", "No pending deal with that id.")


_RANK = {"complaint": 0, "customer_asked_human": 1, "system_failure": 2, "below_floor": 3, "on_request_price": 4, "high_value": 5, "unknown_answer": 6, "other": 7}
_EXCERPT = 4


def _line(sender: str, kind: str, body: str | None) -> str:
    text = " ".join((body or "").split())
    if not text:
        text = {"audio": "[voice note]", "image": "[picture]"}.get(kind, "[message]")
    return text if len(text) <= 160 else text[:157].rstrip() + "..."


@router.get("/handoffs", response_model=list[HandoffOut], summary="Chats that need the business: one item per chat, newest first, full hand-overs before pings")
async def handoffs(rt: RT, p: Tenant, status: Literal["open", "resolved"] | None = "open", limit: Annotated[int, Query(ge=1, le=200)] = 100) -> Any:
    async with tx(rt, p) as c:
        rows = await (await c.execute(
            """SELECT h.*, cu.id AS cid, cu.name AS cname, cu.wa_id
               FROM handoffs h JOIN conversations cv ON cv.id=h.conversation_id JOIN customers cu ON cu.id=cv.customer_id
               WHERE cu.erased_at IS NULL AND (%s::text IS NULL OR h.status=%s) ORDER BY h.created_at""", (status, status))).fetchall()
        chats: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for r in rows:
            chats.setdefault(r["conversation_id"], []).append(r)
        firsts = sorted(chats.values(), key=lambda hs: hs[-1]["created_at"], reverse=True)[:limit]
        ids, raised = [hs[0]["conversation_id"] for hs in firsts], [hs[0]["created_at"] for hs in firsts]
        msgs = await (await c.execute(
            """SELECT g.cid, m.sender, m.kind, m.body, m.created_at, m.after
               FROM unnest(%s::uuid[], %s::timestamptz[]) AS g(cid, raised)
               CROSS JOIN LATERAL (
                 (SELECT sender, kind, body, created_at, false AS after FROM messages
                   WHERE conversation_id=g.cid AND kind <> 'reaction' AND created_at <= g.raised ORDER BY created_at DESC LIMIT %s)
                 UNION ALL
                 (SELECT NULL, NULL, NULL, NULL, true FROM messages
                   WHERE conversation_id=g.cid AND kind <> 'reaction' AND created_at > g.raised)) m""",
            (ids, raised, _EXCERPT))).fetchall() if ids else []
    lines: dict[uuid.UUID, list[ExcerptLine]] = {}
    more: dict[uuid.UUID, int] = {}
    for m in msgs:
        if m["after"]:
            more[m["cid"]] = more.get(m["cid"], 0) + 1
        else:
            lines.setdefault(m["cid"], []).append(ExcerptLine(who=m["sender"], text=_line(m["sender"], m["kind"], m["body"]), at=m["created_at"]))
    out = []
    for hs in firsts:
        cid = hs[0]["conversation_id"]
        reasons = sorted({h["reason"] for h in hs}, key=lambda x: _RANK.get(x, 9))
        ex = sorted(lines.get(cid, []), key=lambda e: e.at)
        last_in = next((e.text for e in reversed(ex) if e.who == "customer"), None)
        out.append(HandoffOut(id=hs[0]["id"], conversation_id=cid, reason=reasons[0], reasons=reasons, category=category(reasons[0]),
                              categories=list(dict.fromkeys(category(x) for x in reasons)), kind="full" if any(is_full(x) for x in reasons) else "ping",
                              note=next((h["note"] for h in reversed(hs) if h["note"]), None), status=hs[-1]["status"], created_at=hs[0]["created_at"],
                              resolved_at=hs[-1]["resolved_at"], customer=_who(hs[0]), last_message=last_in, excerpt=ex, more_after=more.get(cid, 0)))
    out.sort(key=lambda o: (o.kind != "full", -o.created_at.timestamp()))
    return out


@router.post("/handoffs/{handoff_id}/resolve", status_code=204)
async def resolve(handoff_id: uuid.UUID, rt: RT, p: Tenant) -> None:
    async with tx(rt, p) as c:
        if not await resolve_handoff(c, p.bid, handoff_id, p.account_id, whole_conversation=True):
            raise ApiError(404, "not_found", "No open handoff with that id.")


@router.get("/knowledge-gaps", response_model=list[GapOut])
async def gaps(rt: RT, p: Tenant, status: Literal["open", "answered", "dismissed"] | None = "open") -> Any:
    async with tx(rt, p) as c:
        return await (await c.execute("SELECT * FROM knowledge_gaps WHERE (%s::text IS NULL OR status=%s) ORDER BY created_at DESC LIMIT 200", (status, status))).fetchall()


@router.post("/knowledge-gaps/{gap_id}/answer", status_code=204)
async def answer(gap_id: uuid.UUID, body: AnswerIn, rt: RT, p: Tenant) -> None:
    if not body.confirm:
        raise ApiError(422, "confirmation_required", "Confirm that this answer should become a business fact.")
    async with tx(rt, p) as c:
        if not await answer_gap(c, p.bid, gap_id, body.answer, p.account_id, confirmed=True):
            raise ApiError(404, "not_found", "No open question with that id.")


@router.post("/knowledge-gaps/{gap_id}/dismiss", status_code=204)
async def dismiss(gap_id: uuid.UUID, rt: RT, p: Tenant) -> None:
    async with tx(rt, p) as c:
        r = await c.execute("UPDATE knowledge_gaps SET status='dismissed' WHERE id=%s AND status='open'", (gap_id,))
        if r.rowcount == 0:
            raise ApiError(404, "not_found", "No open question with that id.")
