"""Turn worker: starts the AI's turn the moment a customer message is filed (no wait for the customer to finish:
founder, 12 Dec 2026, ADR 0073), and nudges. Runs on conversation.turns, serialized per conversation by the queue's
ordering key. A message that arrives while a turn is running makes that turn stale (INV-7): it stops, and the next
turn answers everything unanswered at once. Every wait is a DELAYED JOB, never a sleep inside a worker."""
from __future__ import annotations

import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from salesai.alerts import raise_alert
from salesai.db import Database, required
from salesai.events.outbox import emit
from salesai.logsummary import turn_line
from salesai.modules.agent import AgentService
from salesai.modules.conversations.runs import finish_run, finish_with, record_instant, start_run
from salesai.modules.delivery import sample
from salesai.modules.handoffs import create_handoff
from salesai.obs import FLOOD_GUARD, bind
from salesai.queue.base import Job
from salesai.rules import ai_block_reason

log = logging.getLogger("salesai.turns")


class TurnWorker:
    def __init__(self, db: Database, agent: AgentService, *, max_turns_per_10min: int = 0, alert_turns_per_10min: int = 60):
        self.db, self.agent = db, agent
        self.max_turns_per_10min = max_turns_per_10min          # 0 = no limit: a customer is never refused a reply (founder, 2026-11-23)
        self.alert_turns_per_10min = alert_turns_per_10min      # a conversation this active is told to the founder, never blocked

    async def start_turn(self, job: Job) -> None:
        p = job.spec.payload
        bid, cid, version = job.spec.business_id, uuid.UUID(p["conversation_id"]), int(p["version"])
        assert bid is not None
        try:
            await self._turn(bid, cid, version, p.get("cause"))
        except Exception:
            if job.attempts >= job.spec.max_attempts:       # INV-12: last attempt failed -> handoff, not silence
                await self._give_up(bid, cid, version)
            raise

    async def _turn(self, bid: uuid.UUID, cid: uuid.UUID, version: int, cause: str | None = None) -> None:
        now = datetime.now(UTC)
        with bind(business_id=bid, conversation_id=cid):
            async with self.db.tenant(bid) as c:
                conv = await (await c.execute("SELECT * FROM conversations WHERE id=%s", (cid,))).fetchone()
                if conv is None or conv["version"] != version:
                    return                                    # INV-7: planned for an older state
                msgs = await (await c.execute(
                    """SELECT id, kind, body, wa_message_id, wa_timestamp, created_at FROM messages
                       WHERE conversation_id=%s AND direction='in' AND NOT answered ORDER BY created_at, id""", (cid,))).fetchall()
                if not msgs:
                    await c.execute("UPDATE conversations SET state='idle' WHERE id=%s AND state='listening'", (cid,))
                    return
                biz = required(await (await c.execute("SELECT * FROM businesses WHERE id=%s", (bid,))).fetchone(), "biz")
                cust = required(await (await c.execute("SELECT * FROM customers WHERE id=%s", (conv["customer_id"],))).fetchone(), "cust")
                num = required(await (await c.execute(            # no access token here: only the send part reads it (INV-11, ADR 0020)
                    "SELECT id, business_id, channel, phone_number_id, display_phone, verified_name, status, quality_rating, coexistence "
                    "FROM whatsapp_numbers WHERE id=%s", (conv["whatsapp_number_id"],))).fetchone(), "num")
            block = ai_block_reason(business=biz, conv=conv, customer=cust, number=num, now=now)
            if block:                                         # INV-10: recorded, never answered
                await self._release(bid, cid, version)
                log.info("AI blocked (%s): messages recorded, not answered", block)
                await record_instant(self.db, bid, cid, "turn_detection", {"messages": len(msgs)}, "blocked", block, msgs[0]["created_at"])
                return
            turns_10min = await self._recent_turns(bid, cid)
            if self.max_turns_per_10min and turns_10min >= self.max_turns_per_10min:      # only when someone set a limit on purpose
                FLOOD_GUARD.inc()
                await self._release(bid, cid, version)
                log.warning("conversation exceeded its AI turn budget; messages recorded, not answered")
                await record_instant(self.db, bid, cid, "turn_detection", {"messages": len(msgs)}, "blocked", "flood_guard", msgs[0]["created_at"])
                return
            if self.alert_turns_per_10min and turns_10min >= self.alert_turns_per_10min:
                await self._tell_founder_unusually_active(bid, cid, turns_10min)             # visible, never blocking
            waited_ms = int((now - msgs[0]["created_at"]).total_seconds() * 1000)       # queue time only: nothing waits on purpose
            signals: dict[str, Any] = {"turn": {"waited_ms": waited_ms, "messages": len(msgs)}}
            signals["read_sent"] = await self._read_now(bid, cid, version, biz, msgs, waited_ms)
            detail = dict(signals["turn"])
            trigger = "takeover" if cause == "takeover" else "turn_detection"          # the clock woke it, or the customer did
            run = await start_run(self.db, bid, cid, trigger, detail, msgs[0]["created_at"])
            try:
                outcome = await self.agent.run_turn(bid, cid, version, signals=signals)
            except Exception as e:
                await finish_run(self.db, bid, run, outcome="failed", reason=f"{type(e).__name__}: {e}")
                raise
            await finish_with(self.db, bid, run, outcome)
            log.info("%s", turn_line(outcome, waited_ms, len(msgs)))

    async def _read_now(self, bid: uuid.UUID, cid: uuid.UUID, version: int, biz: dict[str, Any], msgs: list[dict[str, Any]], waited_ms: int) -> bool:
        """The AI is looking at it: show the read ticks now, not after the model has finished."""
        wa = next((m["wa_message_id"] for m in reversed(msgs) if m["wa_message_id"]), None)
        if not wa:
            return False
        delay = max(0, int(sample(biz["timing_params"]["read_delay"], random.Random()) - waited_ms))      # noqa: S311
        async with self.db.tenant(bid) as c:
            await emit(c, "outbound.action_requested", {"conversation_id": cid, "action": "mark_read", "version": version, "inbound_wa_id": wa},
                       business_id=bid, ordering_key=f"conv:{cid}", entity_key=f"conversation:{cid}", entity_version=version,
                       run_at=datetime.now(UTC) + timedelta(milliseconds=delay))
        return True

    async def nudge(self, job: Job) -> None:
        """FR-SL-8: at most one in-window nudge after the customer goes quiet; never when selling has stopped."""
        p = job.spec.payload
        bid, cid, version = job.spec.business_id, uuid.UUID(p["conversation_id"]), int(p["version"])
        assert bid is not None
        async with self.db.tenant(bid) as c:
            conv = await (await c.execute("SELECT * FROM conversations WHERE id=%s", (cid,))).fetchone()
            if conv is None or conv["version"] != version or conv["selling_stopped"] or conv["lead_stage"] in ("won", "lost", "new"):
                return          # the scheduler already marked nudge_sent_at when it requested this (at most one nudge)
        run = await start_run(self.db, bid, cid, "follow_back", {"nudge": True})
        try:
            outcome = await self.agent.run_turn(bid, cid, version, trigger="nudge", signals={"nudge": True})
        except Exception as e:
            await finish_run(self.db, bid, run, outcome="failed", reason=f"{type(e).__name__}: {e}")
            raise
        await finish_with(self.db, bid, run, outcome)

    async def _recent_turns(self, bid: uuid.UUID, cid: uuid.UUID) -> int:
        async with self.db.tenant(bid) as c:
            n = (await (await c.execute(
                "SELECT count(*) AS n FROM turns WHERE conversation_id=%s AND created_at > now() - interval '10 minutes'", (cid,))).fetchone())["n"]
        return int(n)

    async def _tell_founder_unusually_active(self, bid: uuid.UUID, cid: uuid.UUID, turns: int) -> None:
        """One alert per conversation while it stays this active. It carries counts only, never what was said. A failure to alert never touches the reply."""
        try:
            async with self.db.system_tx() as s:
                await raise_alert(s, "medium", "conversation_unusually_active",
                                  f"A conversation had {turns} AI turns in 10 minutes. Replies are not limited; check it is a person and not a loop between two automatic replies.",
                                  business_id=bid, dedup_key=str(cid), detail={"conversation_id": str(cid), "turns_10min": turns})
        except Exception:  # noqa: BLE001
            log.exception("could not raise the unusually-active alert")

    async def _release(self, bid: uuid.UUID, cid: uuid.UUID, version: int) -> None:
        async with self.db.tenant(bid) as c:
            await c.execute("UPDATE messages SET answered=true WHERE conversation_id=%s AND direction='in' AND NOT answered", (cid,))
            await c.execute("UPDATE conversations SET state='idle' WHERE id=%s AND version=%s", (cid, version))

    async def _give_up(self, bid: uuid.UUID, cid: uuid.UUID, version: int) -> None:
        async with self.db.tenant(bid) as c:
            await create_handoff(c, bid, cid, "system_failure", "The AI could not process this conversation after repeated failures", pause_minutes=120)
            await c.execute("UPDATE messages SET answered=true WHERE conversation_id=%s AND direction='in' AND NOT answered", (cid,))
            await c.execute("UPDATE conversations SET state='idle' WHERE id=%s", (cid,))
        async with self.db.system_tx() as s:
            await raise_alert(s, "high", "turn_failed", "AI turn failed repeatedly; conversation handed off", business_id=bid,
                              detail={"conversation_id": str(cid)})
