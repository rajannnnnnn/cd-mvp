"""Handoffs (FR-HO-1) and knowledge gaps (FR-HO-2). Functions take the caller's tenant connection so state
changes and their events commit together (transactional outbox)."""
from __future__ import annotations

import uuid
from datetime import timedelta

from salesai.db import Conn, jsonb
from salesai.events.outbox import announce_change, emit

# Two kinds (ADR 0089, refines ADR 0061). A FULL hand-over: the customer asked for a person or complained; the AI says once that the team
# will take it from here and steps back (paused for the business's owner_pause_minutes; the take-over check gives the chat back to the AI if
# nobody from the business replies, so no customer is stranded). Every other reason is a PING: the business is told, the AI keeps helping.
PAUSING_REASONS: frozenset[str] = frozenset({"customer_asked_human", "complaint"})
# What the agent asks the OWNER TO DO (ADR 0089): reply to the customer, decide a price, answer a question, or check a problem. Confirming
# orders and bookings is the fourth task, carried by deals (a big order is a flag on its deal, never a separate hand-over). Reasons that ask
# for the same task in one chat are one item for the owner, never two.
CATEGORY: dict[str, str] = {"customer_asked_human": "reply", "complaint": "reply", "below_floor": "price", "on_request_price": "price",
                            "high_value": "price", "unknown_answer": "question", "system_failure": "problem", "other": "problem"}


def category(reason: str) -> str:
    return CATEGORY.get(reason, "other")


def is_full(reason: str) -> bool:
    return reason in PAUSING_REASONS
          # nothing pauses the AI any more: a handoff is a PING to the owner and the AI keeps talking (ADR 0061). Only the owner
                                                      # actually replying (owner_reply) or pausing a chat by hand stops it (INV-10).
HANDOFF_REASONS = ("unknown_answer", "on_request_price", "below_floor", "customer_asked_human", "complaint",
                   "high_value", "system_failure", "other")


async def create_handoff(c: Conn, business_id: uuid.UUID, conversation_id: uuid.UUID, reason: str, note: str | None = None,
                         *, pause_minutes: int | None = 120) -> uuid.UUID:
    """At most one open handoff per conversation and CATEGORY (ADR 0089): a customer who repeats themselves, or a second reason of the
    same kind, does not ping the owner again. A full hand-over pauses the AI in that conversation until the owner resolves it, replies, or
    the pause runs out (INV-10); the owner is alerted through the outbox."""
    if reason not in HANDOFF_REASONS:
        reason = "other"
    same = [r for r, cat in CATEGORY.items() if cat == category(reason)]
    existing = await (await c.execute(
        "SELECT id FROM handoffs WHERE conversation_id=%s AND reason = ANY(%s) AND status='open' ORDER BY created_at LIMIT 1",
        (conversation_id, same))).fetchone()
    if existing:
        return existing["id"]
    row = await (await c.execute(                     # the unique open index (migration 0062) settles a race between two queues
        "INSERT INTO handoffs (business_id, conversation_id, reason, note) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (conversation_id, reason) WHERE status = 'open' DO NOTHING RETURNING id",
        (business_id, conversation_id, reason, note))).fetchone()
    if row is None:
        won = await (await c.execute("SELECT id FROM handoffs WHERE conversation_id=%s AND reason=%s AND status='open'",
                                     (conversation_id, reason))).fetchone()
        return won["id"] if won else uuid.uuid4()
    if pause_minutes and reason in PAUSING_REASONS:
        await c.execute(
            "UPDATE conversations SET ai_paused_until = now() + %s, ai_paused_reason = 'handoff' WHERE id=%s",
            (timedelta(minutes=pause_minutes), conversation_id))
    await emit(c, "handoff.created", {"handoff_id": row["id"], "conversation_id": conversation_id, "reason": reason},
               business_id=business_id, ordering_key=f"biz:{business_id}")
    await announce_change(c, business_id, conversation_id)                       # the AI stepped back: the clock plans the take-over check
    return row["id"]


async def resolve_handoff(c: Conn, business_id: uuid.UUID, handoff_id: uuid.UUID, actor_account_id: uuid.UUID | None,
                         *, whole_conversation: bool = False) -> bool:
    """Marks one handoff handled; with `whole_conversation`, every open one in its chat (the owner sees a chat as one item, ADR 0089)."""
    h = await (await c.execute(
        "UPDATE handoffs SET status='resolved', resolved_at=now(), resolved_by=%s WHERE id=%s AND status='open' RETURNING conversation_id",
        (actor_account_id, handoff_id))).fetchone()
    if not h:
        return False
    if whole_conversation:
        await c.execute("UPDATE handoffs SET status='resolved', resolved_at=now(), resolved_by=%s WHERE conversation_id=%s AND status='open'",
                        (actor_account_id, h["conversation_id"]))
    still_open = await (await c.execute(
        "SELECT 1 FROM handoffs WHERE conversation_id=%s AND status='open'", (h["conversation_id"],))).fetchone()
    if not still_open:   # release the AI pause that the handoff set (not one set by an owner reply)
        await c.execute(
            "UPDATE conversations SET ai_paused_until=NULL, ai_paused_reason=NULL WHERE id=%s AND ai_paused_reason='handoff'",
            (h["conversation_id"],))
    await announce_change(c, business_id, h["conversation_id"])
    return True


async def log_gap(c: Conn, business_id: uuid.UUID, conversation_id: uuid.UUID | None, question: str) -> uuid.UUID:
    q = " ".join(question.split())[:500]
    existing = await (await c.execute(
        "SELECT id FROM knowledge_gaps WHERE status='open' AND lower(question)=lower(%s)", (q,))).fetchone()
    if existing:
        return existing["id"]
    row = await (await c.execute(
        "INSERT INTO knowledge_gaps (business_id, conversation_id, question) VALUES (%s,%s,%s) RETURNING id",
        (business_id, conversation_id, q))).fetchone()
    await emit(c, "knowledge_gap.logged", {"gap_id": row["id"]}, business_id=business_id)
    return row["id"]


async def answer_gap(c: Conn, business_id: uuid.UUID, gap_id: uuid.UUID, answer: str, actor_account_id: uuid.UUID | None,
                     *, confirmed: bool) -> bool:
    """The owner's answer becomes a business fact ONLY after confirmation (FR-HO-2)."""
    if not confirmed:
        raise ValueError("owner confirmation is required before an answer becomes a business fact")
    gap = await (await c.execute(
        "UPDATE knowledge_gaps SET answer=%s, status='answered', answered_at=now() WHERE id=%s AND status='open' RETURNING question",
        (answer.strip(), gap_id))).fetchone()
    if not gap:
        return False
    fact = f"Q: {gap['question']} A: {answer.strip()}"
    await c.execute(
        """UPDATE businesses SET profile = jsonb_set(profile, '{facts}', COALESCE(profile->'facts','[]'::jsonb) || %s::jsonb)
           WHERE id=%s""", (jsonb([fact]), business_id))
    await c.execute(
        "INSERT INTO audit_log (business_id, actor_account_id, actor_label, action, entity, entity_id) VALUES (%s,%s,'owner','knowledge.answered','knowledge_gap',%s)",
        (business_id, actor_account_id, str(gap_id)))
    return True

