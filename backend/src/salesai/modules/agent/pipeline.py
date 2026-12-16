"""The agent pipeline: planner -> pricing engine -> writer -> reply checks -> commit.
With AGENT_CALLS=one (ADR 0076): one compose call plans AND drafts -> the same rules and pricing engine -> the draft, its price placeholders
filled from the engine, goes through the same reply checks; whenever it does not fit what the code decided, the writer step above writes the
reply from that plan (the planner is not run again).

Properties (Technical Design: LLM orchestration):
  * model output is structured and schema-validated; the model proposes, code validates and executes
  * every outbound reply passes automated checks; a failure leads to ONE regeneration, then a safe holding
    message plus handoff (INV-2, INV-9, CR-8)
  * the commit re-checks the conversation version under a row lock and discards a stale turn (INV-7)
  * each turn records decision, prompt versions, models, tokens, cost and latency (FR-OP-2, NFR-14)
  * a model that cannot be reached sends nothing and hands nothing over: the turn is retried and the founder alerted (ADR 0061, replaces the INV-12 holding message)
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import re
import time
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, TypeVar

from salesai.alerts import raise_alert
from salesai.db import Database, jsonb, required
from salesai.events.outbox import announce_change, emit
from salesai.modules.agent import checks as chk
from salesai.modules.agent import context as ctxmod
from salesai.modules.agent import policy as pol
from salesai.modules.agent import prompts
from salesai.modules.agent.llm import LLMProvider, LLMRequest, LLMUnavailable
from salesai.modules.agent.llm.failure import alert_message, classify
from salesai.modules.agent.models import CheckOutput, ComposeOutput, PlannerOutput, WriterOutput
from salesai.modules.agent.shape import shape_reply
from salesai.modules.agent.style import reply_hint
from salesai.modules.delivery import plan_delivery
from salesai.modules.handoffs import create_handoff, log_gap
from salesai.modules.pricing import PricingService
from salesai.modules.sales import capture_deal, next_stage
from salesai.obs import TURN_SECONDS, VALIDATOR_REJECTIONS, bind
from salesai.rules import ai_block_reason

log = logging.getLogger("salesai.agent")


@dataclass
class Models:
    planner: str
    writer: str
    check: str
    planner_effort: str | None = None      # low | medium | high (ADR 0034); None leaves the provider's default
    writer_effort: str | None = None
    check_effort: str | None = None


# Top-level input keys identical across turns for one shop (ADR 0027). They are rendered first, byte-stable, so a prefix
# cache can hit; everything per-turn (the trigger, the clock, the conversation, the plan) must stay out of them, or the
# cache never hits. Guarded by tests/test_llm_caching.py.
PLANNER_CACHE_KEYS: tuple[str, ...] = ("business",)
WELCOME_AGAIN_AFTER = timedelta(days=3)  # a customer back after this long without a reply from us is welcomed again with the welcome picture
CAPTION_MAX = 1024                     # WhatsApp's limit on an image caption: a longer part goes as plain text, without a picture (ADR 0064)
WRITER_CACHE_KEYS: tuple[str, ...] = ("business_name", "honorific", "style_examples")
COMPOSE_CACHE_KEYS: tuple[str, ...] = ("business", "honorific", "style_examples")

# The one-call path (ADR 0076). A draft is used only for replies the model could write without the code's decision in front of it;
# anything the rules or the pricing engine decide beyond that (a hand-over notice, an order, a qualifying question, a negotiated price)
# is written by the writer step from the plan. A directive type nobody classified here sends the reply to the writer, never the other way.
DRAFT_OK_DIRECTIVES = frozenset({"greeting", "thanks", "goodbye", "smalltalk", "ack", "ask_product", "clarify", "identity", "decline_out_of_scope",
                                 "unsupported_media", "not_interested", "visit_ask_time", "nudge", "catalog", "product_info", "availability",
                                 "info", "facts", "quote"})
PLACEHOLDER = re.compile(r"\{\s*([a-z_]+)\s*:\s*([0-9a-fA-F-]{8,})\s*\}")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_micros: int = 0
    latency_ms: int = 0
    models: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)      # one entry per model call, in order (audit)
    steps: list[dict[str, Any]] = field(default_factory=list)      # every AI step in full: input, output, reasoning (ADR 0063), saved to ai_steps

    def step(self, kind: str, stage: str, *, ok: bool = True, **data: Any) -> None:
        self.steps.append({"kind": kind, "stage": stage, "ok": ok, **data})

    def add(self, res: Any, stage: str = "?", req: Any = None) -> None:
        out = getattr(res, "output", None)
        self.step("model", stage, model=res.model, prompt=getattr(req, "prompt_ref", None), input=getattr(req, "input", None),
                  output=out.model_dump(mode="json") if hasattr(out, "model_dump") else None, reasoning=getattr(res, "reasoning", None),
                  input_tokens=res.input_tokens, output_tokens=res.output_tokens, latency_ms=res.latency_ms)
        self.input_tokens += res.input_tokens
        self.output_tokens += res.output_tokens
        self.cost_micros += res.cost_micros
        self.latency_ms += res.latency_ms
        if res.model not in self.models:
            self.models.append(res.model)
        self.calls.append({"stage": stage, "ok": True, "model": res.model, "provider": getattr(res, "provider", None),
                           "in": res.input_tokens, "out": res.output_tokens, "ms": res.latency_ms, "cost_micros": res.cost_micros,
                           # cache hits per call, so whether caching works is visible in every turn record (ADR 0027)
                           "cache_read": getattr(res, "cache_read_tokens", 0), "cache_write": getattr(res, "cache_write_tokens", 0)})

    def failed(self, stage: str, error: Any, req: Any = None) -> None:
        self.calls.append({"stage": stage, "ok": False, "error": str(error)[:160]})
        self.step("model", stage, ok=False, prompt=getattr(req, "prompt_ref", None), input=getattr(req, "input", None), error=str(error)[:2000])

    def consolidated(self) -> dict[str, Any]:
        """Every model call of one run added up and split by step (the agent audit, ADR 0037). Counts, tokens, milliseconds, money and
        which tier answered (rules or a language model): nothing of what was said."""
        by_stage: dict[str, dict[str, Any]] = {}
        for c in self.calls:
            st = by_stage.setdefault(c["stage"], {"calls": 0, "failed": 0, "in": 0, "out": 0, "ms": 0, "cost_micros": 0, "tier": "rules"})
            st["calls"] += 1
            if not c["ok"]:
                st["failed"] += 1
                continue
            st["in"] += c["in"]
            st["out"] += c["out"]
            st["ms"] += c["ms"]
            st["cost_micros"] += c.get("cost_micros", 0)
            if c.get("provider") not in (None, "local", "scripted", "recorder"):
                st["tier"] = "llm"
        return {"calls": len(self.calls), "failed": sum(1 for c in self.calls if not c["ok"]), "models": list(self.models), "by_stage": by_stage,
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens, "llm_ms": self.latency_ms, "cost_micros": self.cost_micros,
                "cache_read_tokens": sum(c.get("cache_read", 0) for c in self.calls), "cache_write_tokens": sum(c.get("cache_write", 0) for c in self.calls),
                "detail": list(self.calls)}

    def summary(self) -> dict[str, Any]:
        """What the audit shows: how many model calls this turn made, split by step, and which of them failed."""
        by_stage: dict[str, int] = {}
        for c in self.calls:
            by_stage[c["stage"]] = by_stage.get(c["stage"], 0) + 1
        return {"calls": len(self.calls), "failed": sum(1 for c in self.calls if not c["ok"]), "by_stage": by_stage, "detail": self.calls}


@dataclass
class TurnOutcome:
    status: str                       # committed | silent | blocked | superseded | limit
    turn_id: uuid.UUID | None = None
    reason: str | None = None
    parts: list[str] = field(default_factory=list)
    intent: str | None = None
    route: dict[str, Any] = field(default_factory=dict)      # how the run routed and decided: no customer words, no prices (the audit, ADR 0037)
    llm: dict[str, Any] = field(default_factory=dict)        # every model call of the run, consolidated: kept even when the run is discarded
    reaction_only: bool = False


# Replies that state nothing the deterministic checks cannot see: the optional model check (is anything invented?) is skipped for them. A directive
# nobody classified here is treated as risky, never as safe (ADR 0039).
LOW_RISK_DIRECTIVES = frozenset({"greeting", "thanks", "goodbye", "ack", "ask_product", "ask_qualify", "handoff_notice", "decline_out_of_scope",
                                 "unsupported_media", "not_interested", "identity", "nudge", "clarify", "visit_ask_time", "smalltalk"})


def needs_model_check(plan: pol.Plan) -> bool:
    return any(d["type"] not in LOW_RISK_DIRECTIVES for d in plan.directives)


def route_of(plan: pol.Plan, usage: Usage, *, checks: dict[str, Any] | None = None, fallback: str | None = None) -> dict[str, Any]:
    """The routing and decisions of one run, for the audit: names and counts, never words or amounts."""
    failed = sorted({f.split(":", 1)[0] for a in (checks or {}).get("attempts", []) for f in a.get("failures", [])})
    stages = usage.consolidated()["by_stage"]
    return {"intent": plan.intent, "directives": [d["type"] for d in plan.directives], "handoffs": [r for r, _ in plan.handoffs],
            "lead_stage": plan.lead_stage, "language": plan.language, "script": plan.script, "silent": plan.silent, "reaction": bool(plan.reaction_emoji),
            "deals": [d.kind for d in plan.deals], "gaps": len(plan.gaps), "selling_stopped": plan.selling_stopped,
            "pricing": [{"kind": e.decision.kind, "final_offer": not e.decision.can_concede_more, "handoff": e.decision.handoff_reason is not None} for e in plan.evaluations],
            "checks": {"attempts": len((checks or {}).get("attempts", [])), "failed": failed},
            "fallback": fallback,                                    # llm_unavailable | checks_failed | daily_limit: a safe holding reply was used
            "tiers": {"turn_detection": "rules", **{st: v["tier"] for st, v in stages.items()}}}


T = TypeVar("T")
WATCH_S = 0.25            # how often a running model call looks for a newer customer message, while database notifications are not flowing


class _Moved(Exception):  # noqa: N818  the customer wrote again: this turn is stale, so the call in flight is dropped (INV-7)
    pass


class AgentService:
    def __init__(self, db: Database, llm: LLMProvider, pricing: PricingService, models: Models, *,
                 llm_checks: bool = True, skip_check_when_low_risk: bool = True, rng: random.Random | None = None, watch_s: float = WATCH_S,
                 waker: Any = None, calls: str = "one"):
        self.db, self.llm, self.pricing, self.models = db, llm, pricing, models
        self.llm_checks = llm_checks
        self.skip_check_when_low_risk = skip_check_when_low_risk
        self.rng = rng
        self.watch_s = watch_s
        self.calls = calls              # "one": compose, then the writer only when the draft does not fit (ADR 0076); "two": planner + writer
        self.waker = waker              # ADR 0074: told the moment this chat's version moves, so a stale call is dropped at once
        self._recovery_checked: dict[str, float] = {}      # step -> when its failure alerts were last checked for closing

    # ------------------------------------------------------------------ public
    async def run_turn(self, business_id: uuid.UUID, conversation_id: uuid.UUID, version: int, *,
                       trigger: str = "reply", signals: dict[str, Any] | None = None) -> TurnOutcome:
        """One AI run. Every step it took is saved to ai_steps afterwards, whatever the outcome, so each decision can be audited (ADR 0063)."""
        usage = Usage()
        try:
            outcome = await self._run_turn(business_id, conversation_id, version, usage, trigger=trigger, signals=signals)
        except BaseException:
            await self._save_steps(business_id, conversation_id, None, "failed", usage)
            raise
        await self._save_steps(business_id, conversation_id, outcome.turn_id, outcome.status, usage)
        return outcome

    async def _save_steps(self, business_id: uuid.UUID, conversation_id: uuid.UUID, turn_id: uuid.UUID | None, outcome: str, usage: Usage) -> None:
        if not usage.steps:
            return
        try:
            async with self.db.tenant(business_id) as c:
                for i, s in enumerate(usage.steps):
                    await c.execute(
                        """INSERT INTO ai_steps (business_id, conversation_id, turn_id, run_outcome, seq, kind, stage, ok, model, prompt, input, output,
                                                reasoning, error, input_tokens, output_tokens, latency_ms) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (business_id, conversation_id, turn_id, outcome, i, s["kind"], s["stage"], s["ok"], s.get("model"), s.get("prompt"),
                         jsonb(s["input"]) if s.get("input") is not None else None, jsonb(s["output"]) if s.get("output") is not None else None,
                         s.get("reasoning"), s.get("error"), s.get("input_tokens"), s.get("output_tokens"), s.get("latency_ms")))
        except Exception:  # noqa: BLE001
            log.exception("could not save the AI steps of this run")         # the audit must never break a reply

    async def _run_turn(self, business_id: uuid.UUID, conversation_id: uuid.UUID, version: int, usage: Usage, *,
                        trigger: str = "reply", signals: dict[str, Any] | None = None) -> TurnOutcome:
        t0 = time.perf_counter()
        now = datetime.now(UTC)
        with bind(business_id=business_id, conversation_id=conversation_id):
            ctx = await ctxmod.load(self.db, business_id, conversation_id, now)
            if ctx.conv["version"] != version:
                return TurnOutcome("superseded", reason="version moved before planning")
            block = ai_block_reason(business=ctx.business, conv=ctx.conv, customer=ctx.customer, number=ctx.number, now=now)
            if block:
                await self._release(ctx, block)
                return TurnOutcome("blocked", reason=block)
            if await self._over_limits(ctx):
                plan = self._holding_plan(ctx, "daily limit reached", "other")
                return await self._finish(ctx, plan, ["_limit"], usage, {"limit": True}, signals or {}, version, t0, trigger, fallback="daily_limit")

            prompt_refs: dict[str, str] = {}
            first_stage = "compose" if self.calls == "one" else "planner"
            draft: ComposeOutput | None = None
            try:
                if self.calls == "one":
                    plan, draft = await self._compose(ctx, usage, prompt_refs, trigger, version)
                    out: PlannerOutput = draft
                else:
                    plan, out = await self._plan(ctx, usage, prompt_refs, trigger, version)
            except _Moved:
                return TurnOutcome("superseded", reason="the customer wrote again while the AI was planning; the call was dropped", llm=usage.consolidated())
            except LLMUnavailable as e:
                log.error("LLM unavailable at planning: %s", e)
                await self._report_llm_failure(first_stage, e)
                raise                                   # no fixed message and no hand-over: the queue tries this turn again with a delay, the customer's messages stay unanswered
                                                        # until it works (and a newer message brings them into the next turn); the founder has been alerted (ADR 0061)

            if await self._conversation_moved(business_id, conversation_id, version):
                # Cost control and UX: the customer wrote again while the planner was thinking, so this answer is already stale (INV-7).
                # Stop before the writer, the expensive and slower step, instead of paying for a reply nobody will see.
                return TurnOutcome("superseded", reason="the customer wrote again while the AI was planning; stopped before writing",
                                   route=route_of(plan, usage), llm=usage.consolidated())

            typing_started = await self._start_typing(ctx, plan, version, trigger)     # "typing..." while the words are being written, not after
            try:
                plan.pictures = await self._choose_pictures(ctx, plan)      # before writing, so the words can go with the picture (ADR 0064)
                parts, reaction, checks_log = await self._reply(ctx, plan, draft, usage, prompt_refs, version)
            except _Moved:
                return TurnOutcome("superseded", reason="the customer wrote again while the AI was writing; the call was dropped",
                                   route=route_of(plan, usage), llm=usage.consolidated())
            fallback = None
            if parts is None:      # the model could not be reached for the reply, or the reply failed the checks twice
                if "llm_unavailable" in checks_log.get("failed", []):
                    raise LLMUnavailable(str(checks_log.get("error") or "the model could not be reached"))      # retried by the queue; no fixed message, no hand-over (ADR 0061)
                fallback = "checks_failed"
                plan = self._holding_plan(ctx, "reply failed automated checks: " + ",".join(checks_log.get("failed", [])), "other", keep=plan)
                parts, reaction = [], None       # nothing is sent that did not pass the checks; the owner is pinged and the AI answers the customer's next message
            return await self._finish(ctx, plan, parts, usage, {"planner": out.model_dump(mode="json", exclude={"parts"} if draft is not None else None), "checks": checks_log},
                                      signals or {}, version, t0, trigger, prompt_refs, reaction=reaction, fallback=fallback, typing_started=typing_started)

    async def _choose_pictures(self, ctx: ctxmod.TurnContext, plan: pol.Plan) -> list[dict[str, Any]]:
        """The ONE picture (or none) for this reply, chosen BEFORE the words are written, so the writer always knows exactly what the
        customer will see with its words (ADR 0064, 0065). Rules, in order:
        - never in a reply that is silent, pings the business (a complaint, a request for a person), answers "are you a bot?", or
          follows a "not interested": a picture there is tone-deaf.
        - never a picture the vision model judged unsuitable to send (a blank, a chat screenshot, personal details).
        - a product picture when the planner judged one useful now (asked to see it, or a product new to them), and only one this
          customer has never been sent: it wins over the welcome picture, because it answers what they asked.
        - otherwise the welcome picture, when the chat is new: the customer has had no reply from this business for WELCOME_AGAIN_AFTER
          (or ever). A customer who returns after that gap is welcomed again; within it, never twice.
        One picture per reply at most, so what the writer is told and what is sent can never differ."""
        if plan.silent or plan.handoffs or plan.selling_stopped or plan.sincere_identity_question:
            return []
        async with self.db.tenant(ctx.business["id"]) as c:
            if plan.show_picture:
                talked = [d.get("product") for d in plan.directives if d.get("type") in ("product_info", "availability") and d.get("product")]
                cnd = next((x for x in ctx.candidates if x.get("product_name") in talked), None)
                if cnd:
                    sent = {str((m["payload"] or {}).get("media_id")) for m in await (await c.execute(
                        """SELECT m.payload FROM messages m JOIN conversations cv ON cv.id = m.conversation_id
                            WHERE cv.customer_id=%s AND m.kind='image' AND m.direction='out' AND m.status <> 'cancelled'""",
                        (ctx.customer["id"],))).fetchall()}
                    pics = await (await c.execute(
                        "SELECT id, description, ai_description FROM media_images WHERE product_id=%s AND ai_unsuitable IS NOT TRUE ORDER BY position, created_at",
                        (cnd["product_id"],))).fetchall()
                    fresh = next((p for p in pics if str(p["id"]) not in sent), None)
                    if fresh:
                        return [{"media_id": str(fresh["id"]), "kind": "product", "product": cnd["product_name"],
                                 "about": picture_about(fresh, cnd["product_name"])}]
            last_reply = (await (await c.execute(
                """SELECT max(m.created_at) AS at FROM messages m JOIN conversations cv ON cv.id = m.conversation_id
                    WHERE cv.customer_id=%s AND m.direction='out' AND m.status NOT IN ('cancelled', 'queued')""",
                (ctx.customer["id"],))).fetchone())["at"]
            if last_reply is None or datetime.now(UTC) - last_reply > WELCOME_AGAIN_AFTER:
                w = await (await c.execute(
                    "SELECT id, description, ai_description FROM media_images WHERE is_welcome AND product_id IS NULL AND ai_unsuitable IS NOT TRUE LIMIT 1")).fetchone()
                if w:
                    return [{"media_id": str(w["id"]), "kind": "welcome", "about": picture_about(w, None)}]
        return []

    @staticmethod
    def _attach_pictures(plan: pol.Plan, texts: list[Any]) -> dict[int, dict[str, Any]]:
        """Which reply part carries the picture: always WITH text, as ONE WhatsApp message (the text is its caption), never alone.
        The welcome picture goes on the first part (the greeting). A product picture goes on the part that names the product, so
        "this one in the photo" sits under the photo; failing that, the last part. Only a part that fits a caption (1,024 characters);
        the writer is asked to keep a reply with a picture short, so in practice one always fits."""
        fits = [a for a in texts if len(a.text or "") <= CAPTION_MAX]
        if not plan.pictures or not fits:
            return {}
        pic = plan.pictures[0]
        if pic["kind"] == "welcome":
            part = fits[0]
        else:
            name = (pic.get("product") or "").casefold()
            part = next((a for a in fits if name and name in (a.text or "").casefold()), fits[-1])
        return {part.part_index or 0: pic}

    async def _report_llm_failure(self, stage: str, error: Exception) -> None:
        """Tell the founder, with the specific reason, that a model call failed (ADR 0049). One platform-wide alert per step: repeats only count up.
        Alerting must never break a turn, so any failure here is logged and swallowed."""
        f = classify(error, stage)
        try:
            async with self.db.system_tx() as s:
                await raise_alert(s, f.severity, f"llm_{f.reason}", alert_message(f, stage, error), dedup_key=stage,
                                  detail={"stage": stage, "reason": f.reason})
        except Exception:  # noqa: BLE001
            log.exception("could not raise the model-failure alert")

    async def _llm_ok(self, stage: str) -> None:
        """A model call for this step worked: close its open failure alerts so the founder gets the recovery notice. At most one cheap update a minute per step."""
        now = time.monotonic()
        if now - self._recovery_checked.get(stage, -1e9) < 60:
            return
        self._recovery_checked[stage] = now
        try:
            async with self.db.system_tx() as s:
                await s.execute("UPDATE operator_alerts SET resolved_at = now() WHERE kind LIKE 'llm\\_%%' AND dedup_key = %s AND resolved_at IS NULL", (stage,))
        except Exception:  # noqa: BLE001
            log.exception("could not close the model-failure alert")

    async def _start_typing(self, ctx: ctxmod.TurnContext, plan: pol.Plan, version: int, trigger: str) -> float | None:
        """Show "typing..." as soon as the AI knows it will reply, so the customer's wait while the model writes looks like someone
        typing rather than silence. Not for a nudge (no message to answer), and never when it will say nothing."""
        if trigger == "nudge" or not plan.directives:
            return None
        last_wa = next((m["wa_message_id"] for m in reversed(ctx.unanswered) if m["wa_message_id"]), None)
        if not last_wa:
            return None
        bid, cid = ctx.business["id"], ctx.conv["id"]
        async with self.db.tenant(bid) as c:
            await emit(c, "outbound.action_requested", {"conversation_id": cid, "action": "typing", "version": version, "inbound_wa_id": last_wa,
                                                        "allow_while_paused": bool(plan.handoffs)},
                       business_id=bid, ordering_key=f"conv:{cid}", entity_key=f"conversation:{cid}", entity_version=version)
        return time.perf_counter()

    async def _abortable(self, ctx: ctxmod.TurnContext, version: int, call: Awaitable[T]) -> T:
        """Run one model call, but drop it the moment the customer writes again. A newer message makes this whole turn stale (INV-7), so waiting out the call
        would waste its time and its tokens, and, because the turns of one conversation run one after another, would hold the NEXT turn (the one that answers the
        new message) behind it. The call is cancelled instead and the turn ends as superseded; the next turn takes both messages together."""
        task = asyncio.ensure_future(call)
        watch = self.waker.conversation(ctx.conv["id"]) if self.waker is not None else contextlib.nullcontext()
        try:
            with watch as moved:
                while True:
                    if moved is None:
                        done, _ = await asyncio.wait({task}, timeout=self.watch_s)
                    else:           # wake on the call finishing OR the database saying the customer wrote again; the backup poll still looks
                        bell = asyncio.ensure_future(moved.wait(self.waker.poll_s(self.watch_s)))
                        done, _ = await asyncio.wait({task, bell}, return_when=asyncio.FIRST_COMPLETED)
                        bell.cancel()
                        done &= {task}
                    if done:
                        return task.result()
                    if moved is not None:
                        moved.clear()       # before reading, so a notification that lands while reading wakes the next look at once
                    if not await self._conversation_moved(ctx.business["id"], ctx.conv["id"], version):
                        continue
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
                    raise _Moved
        finally:
            if not task.done():
                task.cancel()

    async def _conversation_moved(self, business_id: uuid.UUID, conversation_id: uuid.UUID, version: int) -> bool:
        async with self.db.tenant(business_id) as c:
            row = await (await c.execute("SELECT version FROM conversations WHERE id=%s", (conversation_id,))).fetchone()
        return row is None or row["version"] != version

    # ------------------------------------------------------------------ steps
    async def _plan(self, ctx: ctxmod.TurnContext, usage: Usage, prompt_refs: dict[str, str], trigger: str, version: int) -> tuple[pol.Plan, PlannerOutput]:
        pr = prompts.load("planner")
        prompt_refs["planner"] = pr.ref
        req = LLMRequest("planner", pr.text, ctx.planner_input(trigger), self.models.planner, pr.ref, max_tokens=1200,
                         cache_keys=PLANNER_CACHE_KEYS, effort=self.models.planner_effort)
        try:
            res = await self._abortable(ctx, version, self.llm.generate(req, PlannerOutput))
        except LLMUnavailable as e:
            usage.failed("planner", e, req)
            raise
        usage.add(res, "planner", req)
        await self._llm_ok("planner")
        out: PlannerOutput = res.output
        log.info("planner: intent=%s action=%s language=%s lead_stage=%s ask=%s product_refs=%d wants_human=%s complaint=%s", out.intent, out.action, out.language, out.lead_stage, out.ask, len(out.product_refs), out.wants_human, out.complaint)
        plan = await pol.build_plan(ctx, out, self.pricing, trigger=trigger)
        usage.step("rules", "sales_rules", output={"show_picture": plan.show_picture, "intent": plan.intent, "lead_stage": plan.lead_stage, "directives": plan.directives,
                                                   "pings": [{"reason": r, "note": n} for r, n in plan.handoffs], "gaps": plan.gaps})
        return plan, out

    async def _compose(self, ctx: ctxmod.TurnContext, usage: Usage, prompt_refs: dict[str, str], trigger: str, version: int
                       ) -> tuple[pol.Plan, ComposeOutput]:
        """ONE model call that plans and drafts (ADR 0076). The plan goes through exactly the same rules and pricing engine as a planner's
        (INV-1: the input is the planner's, floor-free, plus the writer's voice fields that do not depend on the plan)."""
        cp = prompts.load("composer")
        prompt_refs["composer"] = cp.ref
        sales = ctx.business["sales_settings"] or {}
        style = ctx.customer_style
        inp = {**ctx.planner_input(trigger),
               "honorific": sales.get("honorific"),
               "style_examples": [{"situation": e["situation"], "customer_text": e["customer_text"], "owner_reply": e["owner_reply"]} for e in ctx.style_examples],
               "first_reply": not ctx.has_prior_ai_message,
               "customer_style": style, "reply_hint": reply_hint(style)}
        req = LLMRequest("compose", cp.text, inp, self.models.planner, cp.ref, max_tokens=1600,
                         cache_keys=COMPOSE_CACHE_KEYS, effort=self.models.planner_effort)
        try:
            res = await self._abortable(ctx, version, self.llm.generate(req, ComposeOutput))
        except LLMUnavailable as e:
            usage.failed("compose", e, req)
            raise
        usage.add(res, "compose", req)
        await self._llm_ok("compose")
        out: ComposeOutput = res.output
        log.info("compose: intent=%s action=%s language=%s lead_stage=%s ask=%s product_refs=%d wants_human=%s complaint=%s draft_parts=%d",
                 out.intent, out.action, out.language, out.lead_stage, out.ask, len(out.product_refs), out.wants_human, out.complaint, len(out.parts))
        plan = await pol.build_plan(ctx, out, self.pricing, trigger=trigger)
        usage.step("rules", "sales_rules", output={"show_picture": plan.show_picture, "intent": plan.intent, "lead_stage": plan.lead_stage, "directives": plan.directives,
                                                   "pings": [{"reason": r, "note": n} for r, n in plan.handoffs], "gaps": plan.gaps})
        return plan, out

    async def _reply(self, ctx: ctxmod.TurnContext, plan: pol.Plan, draft: ComposeOutput | None, usage: Usage, prompt_refs: dict[str, str],
                     version: int) -> tuple[list[str] | None, str | None, dict[str, Any]]:
        """The words of the reply: the compose draft when it fits what the code decided and passes every check, else the writer (ADR 0076)."""
        if draft is None:
            return await self._write_and_check(ctx, plan, usage, prompt_refs, version)
        if plan.silent:
            usage.step("route", "reply_path", output={"path": "compose"})
            return [], None, {"silent": True, "path": "compose"}
        if not plan.directives:       # reaction only
            usage.step("route", "reply_path", output={"path": "compose"})
            return [], plan.reaction_emoji, {"reaction_only": True, "path": "compose"}
        why, parts = self._draft_fits(plan, draft)
        feedback: list[str] = []
        if parts is not None:
            checkctx = self._checkctx(ctx, plan)
            result = chk.run_checks(parts, checkctx)
            if result.ok and self.llm_checks and (needs_model_check(plan) or not chk.lexical(plan.language) or not self.skip_check_when_low_risk):
                result = await self._llm_check(ctx, plan, parts, usage, prompt_refs, result, version)
            attempt = {"ok": result.ok, "failures": [f"{f.check}: {f.detail}" for f in result.failures]}
            usage.step("checks", "reply_checks", ok=result.ok, input={"parts": parts}, output=attempt)
            if result.ok:
                if draft.not_in_own_words and plan.own_words_gap:     # the business's own words did not answer it: log and ping, as the writer path does
                    q, note = plan.own_words_gap
                    plan.gaps.append(q)
                    plan.handoffs.append(("unknown_answer", note))
                usage.step("route", "reply_path", output={"path": "compose"})
                log.info("reply: the compose draft was used (one model call)")
                return parts, draft.reaction_emoji or plan.reaction_emoji, {"attempts": [attempt], "path": "compose"}
            for name in result.checks():
                VALIDATOR_REJECTIONS.labels(name).inc()
            why = "checks_failed: " + ", ".join(result.checks())
            feedback = attempt["failures"]
        usage.step("route", "reply_path", output={"path": "compose->writer", "reason": why})
        log.info("reply: the compose draft was not used (%s); the writer writes it from the plan", why)
        parts2, reaction, checks_log = await self._write_and_check(ctx, plan, usage, prompt_refs, version, feedback=feedback)
        return parts2, reaction, {**checks_log, "path": "compose->writer", "fallback_reason": why}

    def _draft_fits(self, plan: pol.Plan, draft: ComposeOutput) -> tuple[str, list[str] | None]:
        """Whether the draft can be sent as the reply to THIS plan, and the draft with the engine's prices put in. Returns (reason, None) when it
        cannot: the writer then writes from the plan. Only the code decides prices: a draft carries a price only as `{price:<variant_id>}`, filled
        here from a plain quote the engine issued for that variant in this turn."""
        parts = [p.strip() for p in draft.parts if p and p.strip()]
        if not parts:
            return "no_draft", None
        if draft.action != "reply":
            return f"action_{draft.action}", None
        other = sorted({d["type"] for d in plan.directives} - DRAFT_OK_DIRECTIVES)
        if other:
            return "decided_by_code: " + ",".join(other), None
        if plan.pictures and not draft.show_picture:
            return "picture_not_planned", None
        prices: dict[str, str] = {}
        for ev in plan.evaluations:
            d = ev.decision
            if d.kind != "quote" or d.semantics != "exact" or d.applied_offers or d.free_items or d.requires or d.urgency \
                    or {v.kind for v in d.values} != {"price"}:
                return f"price_decision_{d.kind}", None          # anything but a plain price (ranges, offers, negotiation) is the writer's
            prices[str(ev.variant_id)] = _money(d.values[0].amount, d.values[0].currency)
        filled: list[str] = []
        for p in parts:
            bad: list[str] = []

            def put(m: re.Match[str], bad: list[str] = bad) -> str:
                kind, vid = m.group(1).lower(), m.group(2).lower()
                if kind == "price" and vid in prices:
                    return prices[vid]
                bad.append(kind)
                return m.group(0)
            text = PLACEHOLDER.sub(put, p)
            if bad:
                return "placeholder_not_issued", None
            if "{" in text and "}" in text:
                return "placeholder_malformed", None
            filled.append(text)
        return "", filled

    def _checkctx(self, ctx: ctxmod.TurnContext, plan: pol.Plan) -> chk.CheckContext:
        allowed = chk.numbers_in(" ".join(plan.allowed_texts))
        return chk.CheckContext(issued=frozenset(plan.issued), issued_percents=frozenset(plan.issued_percents),
                                allowed_numbers=frozenset(allowed), real_urgency=frozenset(plan.real_urgency),
                                sincere_identity_question=plan.sincere_identity_question, customer_script=plan.script, language=plan.language,
                                customer_style=ctx.customer_style)

    async def _write_and_check(self, ctx: ctxmod.TurnContext, plan: pol.Plan, usage: Usage, prompt_refs: dict[str, str], version: int,
                               *, feedback: list[str] | None = None) -> tuple[list[str] | None, str | None, dict[str, Any]]:
        if plan.silent:
            return [], None, {"silent": True}
        if not plan.directives:       # reaction only
            return [], plan.reaction_emoji, {"reaction_only": True}
        style = ctx.customer_style
        wp = prompts.load("writer")
        prompt_refs["writer"] = wp.ref
        sales = ctx.business["sales_settings"] or {}
        base_input = {
            "language": plan.language, "script": plan.script, "business_name": ctx.business["name"],
            "customer_name": ctx.customer.get("name"), "honorific": sales.get("honorific"),
            "style_examples": [{"situation": e["situation"], "customer_text": e["customer_text"], "owner_reply": e["owner_reply"]} for e in ctx.style_examples],
            "directives": plan.directives, "reaction_emoji": plan.reaction_emoji,
            # an ongoing chat: without these the writer treats every turn as the first and greets again
            "first_reply": not ctx.has_prior_ai_message,
            "history": [{"who": ctxmod.WHO.get(m["sender"], m["sender"]), "sender": m["sender"], "text": ctxmod.history_text(m)[:2000]} for m in ctx.history],      # the last 48 hours of the chat, as much as fits by length, each message labelled with who said it
            "customer_just_said": [(m["body"] or "")[:400] for m in ctx.unanswered],
            # every picture that goes out WITH this reply, as one message (ADR 0064): the writer always knows what the customer will see
            "pictures_with_this_reply": [{"kind": p["kind"], "shows": p["about"]} for p in plan.pictures],
            # how this customer writes, and what the reply is asked to match (ADR 0041): language mix, how casual, how long, emoji
            "customer_style": style, "reply_hint": reply_hint(style),
        }
        checkctx = self._checkctx(ctx, plan)
        log: dict[str, Any] = {"attempts": []}
        feedback = list(feedback or [])      # what the checks found in a compose draft, so the writer does not repeat it (ADR 0076)
        for _ in range(2):
            req = LLMRequest("writer", wp.text, {**base_input, **({"feedback": feedback} if feedback else {})}, self.models.writer, wp.ref, max_tokens=900,
                             cache_keys=WRITER_CACHE_KEYS, effort=self.models.writer_effort)
            try:
                res = await self._abortable(ctx, version, self.llm.generate(req, WriterOutput))
            except LLMUnavailable as e:
                usage.failed("writer", e, req)
                await self._report_llm_failure("writer", e)
                log["failed"], log["error"] = ["llm_unavailable"], str(e)
                return None, None, log
            usage.add(res, "writer", req)
            await self._llm_ok("writer")
            parts = [p.strip() for p in res.output.parts if p and p.strip()]
            logging.getLogger("salesai.agent").info("writer: %d message(s)", len(parts))        # (`log` is the run record here, not the logger)
            result = chk.run_checks(parts, checkctx)
            # in a language the word patterns do not know, the model check is the only judge of "is this a person?" and "does it say it is an assistant?"
            if result.ok and self.llm_checks and (needs_model_check(plan) or not chk.lexical(plan.language) or not self.skip_check_when_low_risk):
                result = await self._llm_check(ctx, plan, parts, usage, prompt_refs, result, version)
            log["attempts"].append({"ok": result.ok, "failures": [f"{f.check}: {f.detail}" for f in result.failures]})
            usage.step("checks", "reply_checks", ok=result.ok, input={"parts": parts}, output=log["attempts"][-1])
            logging.getLogger("salesai.agent").info("reply checks: %s", "passed" if result.ok else "FAILED " + ", ".join(f"{f.check} ({f.detail[:60]})" for f in result.failures))
            if result.ok:
                if res.output.not_in_own_words and plan.own_words_gap:     # the business's text did not answer it: log the question, ping the business
                    q, note = plan.own_words_gap
                    plan.gaps.append(q)
                    plan.handoffs.append(("unknown_answer", note))
                return parts, res.output.reaction_emoji or plan.reaction_emoji, log
            for name in result.checks():
                VALIDATOR_REJECTIONS.labels(name).inc()
            feedback = [f"{f.check}: {f.detail}" for f in result.failures]
            log["failed"] = result.checks()
        return None, None, log

    async def _llm_check(self, ctx: ctxmod.TurnContext, plan: pol.Plan, parts: list[str], usage: Usage, prompt_refs: dict[str, str],
                         result: chk.CheckResult, version: int) -> chk.CheckResult:
        cp = prompts.load("checker")
        prompt_refs["checker"] = cp.ref
        req = LLMRequest("check", cp.text, {"parts": parts, "business": ctx.business["name"],
                                              # the same facts the writer was given: engine-issued prices, stock, shop info. Without them every correct quote looks invented.
                                              "allowed_facts": plan.directives,
                                              "language": plan.language, "must_disclose": plan.sincere_identity_question,
                                              "facts": ctxmod.topic_text(ctx.business["profile"] or {}, "hours")}, self.models.check, cp.ref, max_tokens=400,
                         effort=self.models.check_effort)
        try:
            res = await self._abortable(ctx, version, self.llm.generate(req, CheckOutput))
        except LLMUnavailable as e:
            usage.failed("check", e, req)
            await self._report_llm_failure("check", e)
            return result                      # deterministic checks already passed; do not block on the optional model check
        usage.add(res, "check", req)
        await self._llm_ok("check")
        o: CheckOutput = res.output
        if not o.scope_ok:
            result.failures.append(chk.Failure("scope", "reply is outside the business scope"))
        if o.claims_human:
            result.failures.append(chk.Failure("human_claim", "model check: reply implies a human"))
        if plan.sincere_identity_question and not o.identity_ok:
            result.failures.append(chk.Failure("identity", "model check: the customer asked if this is a bot; the reply must say it is the shop's assistant"))
        for claim in o.invented_claims[:3]:
            result.failures.append(chk.Failure("invented_claim", claim[:120]))
        return result

    def _holding_plan(self, ctx: ctxmod.TurnContext, note: str, reason: str, keep: pol.Plan | None = None) -> pol.Plan:
        """A plan that only pings the owner: no numbers, no model, no message (ADR 0061)."""
        base = keep or pol.Plan(intent="holding", lead_stage=ctx.conv["lead_stage"], qualification=dict(ctx.qualification),
                                language="en", script="latin")
        p = pol.Plan(intent="holding", lead_stage=base.lead_stage, qualification=base.qualification, language=base.language,
                     script=base.script, selling_stopped=base.selling_stopped)
        p.handoffs.append((reason, note))
        return p

    async def _release(self, ctx: ctxmod.TurnContext, reason: str) -> None:
        """AI may not speak: record the messages as handled-by-others so a later turn does not answer stale text."""
        async with self.db.tenant(ctx.business["id"]) as c:
            await c.execute("UPDATE messages SET answered=true WHERE conversation_id=%s AND direction='in' AND NOT answered", (ctx.conv["id"],))
            await c.execute("UPDATE conversations SET state='idle' WHERE id=%s AND version=%s", (ctx.conv["id"], ctx.conv["version"]))

    async def _over_limits(self, ctx: ctxmod.TurnContext) -> bool:
        limits = ctx.business["limits"] or {}
        async with self.db.tenant(ctx.business["id"]) as c:
            tok = (await (await c.execute(
                "SELECT COALESCE(sum(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)),0) AS n FROM turns WHERE created_at > date_trunc('day', now())")).fetchone())["n"]
        return int(tok) >= int(limits.get("llm_tokens_per_day", 10**12))

    # ------------------------------------------------------------------ commit
    async def _finish(self, ctx: ctxmod.TurnContext, plan: pol.Plan, parts: list[str], usage: Usage, decision: dict[str, Any],
                      signals: dict[str, Any], version: int, t0: float, trigger: str, prompt_refs: dict[str, str] | None = None,
                      *, reaction: str | None = None, fallback: str | None = None, typing_started: float | None = None) -> TurnOutcome:
        bid, cid = ctx.business["id"], ctx.conv["id"]
        route, llm_usage = route_of(plan, usage, checks=decision.get("checks"), fallback=fallback), usage.consolidated()
        parts = [p for p in parts if p != "_limit"]        # no fixed hand-over message any more (ADR 0061)
        now = datetime.now(UTC)
        timing = ctx.business["timing_params"]
        csettings = ctx.business["conversation_settings"] or {}
        # one message unless the answer is long or the customer writes in short bursts (ADR 0026); words never change
        parts = shape_reply(parts, [m["body"] or "" for m in ctx.unanswered if m.get("kind") == "text"],
                            max_parts=int(csettings.get("max_reply_parts", 3)),
                            split_over_chars=int(csettings.get("split_over_chars", 160)),
                            burst_chars=int(csettings.get("burst_message_chars", 80)))
        mult, offset = 1.0, 0             # replies are never slowed down or held until opening time (ADR 0068)
        # the read receipt already went out when the customer stopped writing, and typing has been showing since the AI decided to reply:
        # that time counts towards the typing time, so the model's own latency is not added on top of a human-looking pause
        typing_for = None if typing_started is None else int((time.perf_counter() - typing_started) * 1000)
        acts = plan_delivery(parts, reaction, timing, rng=self.rng, multiplier=mult, offset_ms=offset,
                             include_read=not signals.get("read_sent"), elapsed_ms=typing_for) if (parts or reaction) else []
        inbound_ids = [m["id"] for m in ctx.unanswered]
        last_inbound_wa = next((m["wa_message_id"] for m in reversed(ctx.unanswered) if m["wa_message_id"]), None)

        async with self.db.tenant(bid) as c:
            conv = required(await (await c.execute("SELECT * FROM conversations WHERE id=%s FOR UPDATE", (cid,))).fetchone(), "conv")
            if conv["version"] != version:
                return TurnOutcome("superseded", reason="conversation moved on before commit (INV-7)", route=route, llm=llm_usage)
            if inbound_ids and (await (await c.execute(                              # the row lock above serializes two runs of one turn (a lost lease):
                    "SELECT 1 FROM messages WHERE id = ANY(%s) AND answered LIMIT 1", (inbound_ids,))).fetchone()):   # the second one sends nothing
                return TurnOutcome("superseded", reason="these messages were already answered by another run", route=route, llm=llm_usage)
            owner_moved = conv["lead_stage"] != ctx.conv["lead_stage"] and conv["lead_stage"] in ("won", "lost")   # the owner closed it meanwhile
            plan.lead_stage = next_stage(conv["lead_stage"], plan.lead_stage, selling_stopped=plan.selling_stopped or conv["selling_stopped"])
            if ai_block_reason(business=ctx.business, conv=conv, customer=ctx.customer, number=ctx.number, now=now) and not plan.handoffs:
                return TurnOutcome("blocked", reason="blocked at commit", route=route, llm=llm_usage)
            turn = await (await c.execute(
                """INSERT INTO turns (business_id, conversation_id, conversation_version, inbound_message_ids, status, decision, signals,
                                      model, prompt_versions, input_tokens, output_tokens, cost_micros, latency_ms, completed_at)
                   VALUES (%s,%s,%s,%s,'planned',%s,%s,%s,%s,%s,%s,%s,%s, now()) RETURNING id""",
                (bid, cid, version, inbound_ids, jsonb({**decision, "intent": plan.intent, "llm": usage.summary(), "directives": [d["type"] for d in plan.directives],
                                                       "engine": [e.decision.for_llm() for e in plan.evaluations]}),
                 jsonb({**signals, "trigger": trigger}), ",".join(usage.models) or None, jsonb(prompt_refs or {}),
                 usage.input_tokens, usage.output_tokens, usage.cost_micros, usage.latency_ms))).fetchone()
            tid = turn["id"]
            await c.execute("UPDATE messages SET answered=true, turn_id=%s WHERE id = ANY(%s)", (tid, inbound_ids))
            for ev in plan.evaluations:
                await self.pricing.save_in(c, bid, cid, ev)

            pictures = self._attach_pictures(plan, [a for a in acts if a.action == "send_text"])
            msg_ids: dict[int, uuid.UUID] = {}
            reaction_msg: uuid.UUID | None = None
            for a in acts:
                if a.action == "send_text":
                    pic = pictures.get(a.part_index or 0)
                    if pic is not None:          # one WhatsApp message: the picture, with this part of the reply as its caption (ADR 0064)
                        r = await (await c.execute(
                            "INSERT INTO messages (business_id, conversation_id, turn_id, direction, sender, kind, body, payload, status) "
                            "VALUES (%s,%s,%s,'out','ai','image',%s,%s,'queued') RETURNING id",
                            (bid, cid, tid, a.text, jsonb({"media_id": pic["media_id"], "about": pic["about"], "picture": pic["kind"]})))).fetchone()
                    else:
                        r = await (await c.execute(
                            "INSERT INTO messages (business_id, conversation_id, turn_id, direction, sender, kind, body, status) VALUES (%s,%s,%s,'out','ai','text',%s,'queued') RETURNING id",
                            (bid, cid, tid, a.text))).fetchone()
                    msg_ids[a.part_index or 0] = r["id"]
                elif a.action == "send_reaction" and last_inbound_wa:
                    r = await (await c.execute(
                        "INSERT INTO messages (business_id, conversation_id, turn_id, direction, sender, kind, body, status, reply_to_wa_id) VALUES (%s,%s,%s,'out','ai','reaction',%s,'queued',%s) RETURNING id",
                        (bid, cid, tid, a.emoji, last_inbound_wa))).fetchone()
                    reaction_msg = r["id"]

            for reason, note in plan.handoffs:
                await create_handoff(c, bid, cid, reason, note, pause_minutes=int(csettings.get("owner_pause_minutes", 120)))
            for q in plan.gaps:
                await log_gap(c, bid, cid, q)
            for d in ([] if owner_moved else plan.deals):        # never re-open a deal the owner marked won or lost during this turn
                await capture_deal(c, bid, cid, d.kind, d.items, d.details, d.value)

            summary = _summary(plan, ctx)
            await c.execute(
                """UPDATE conversations SET lead_stage=%s, lost_reason=COALESCE(%s, lost_reason), qualification=%s, selling_stopped=%s,
                          summary=%s, state=%s WHERE id=%s""",
                (plan.lead_stage, plan.lost_reason, jsonb(plan.qualification), plan.selling_stopped, summary,
                 "composing" if acts else "idle", cid))

            key = f"conv:{cid}"          # ordered per conversation, never per number: one chatty customer must not delay the rest
            for a in acts:
                run_at = now + timedelta(milliseconds=a.delay_ms)
                payload: dict[str, Any] = {"conversation_id": cid, "turn_id": tid, "action": a.action, "version": version,
                                           "allow_while_paused": bool(plan.handoffs)}   # the handoff notice precedes the pause it sets
                if a.action == "send_text":
                    payload.update(message_id=msg_ids[a.part_index or 0])
                    payload["last_part"] = a.last_part
                elif a.action == "send_reaction":
                    if reaction_msg is None:
                        continue
                    payload.update(message_id=reaction_msg, emoji=a.emoji, inbound_wa_id=last_inbound_wa)
                else:
                    payload.update(inbound_wa_id=last_inbound_wa)
                await emit(c, "outbound.action_requested", payload, business_id=bid, ordering_key=key,
                           entity_key=f"conversation:{cid}", entity_version=version, run_at=run_at)
            await emit(c, "turn.decided", {"turn_id": tid, "conversation_id": cid, "action": "reply" if parts else "silent", "intent": plan.intent},
                       business_id=bid)
            await announce_change(c, bid, cid)                                   # lead stage and a reply in flight changed: re-plan the clock
            await c.execute("UPDATE customers SET profile = COALESCE(profile, '{}'::jsonb) || %s WHERE id=%s",
                            (jsonb({"style": ctx.customer_style}), ctx.customer["id"]))      # how they write, kept with the customer (ADR 0041)
        TURN_SECONDS.observe(time.perf_counter() - t0)
        return TurnOutcome("committed" if acts else "silent", turn_id=tid, parts=parts, intent=plan.intent, route=route, llm=llm_usage,
                           reaction_only=bool(acts) and not parts)


def picture_about(row: dict[str, Any], product: str | None) -> str:
    """What the assistant is told a picture shows (ADR 0065): the business's own words first (theirs to decide), then what the vision
    model saw, when it has read the picture. With neither, a plain fallback, so the assistant still knows a picture went out."""
    bits = [b for b in (product, (row.get("description") or "").strip() or None) if b]
    head = ": ".join(bits) if bits else "a picture of the business"
    seen = (row.get("ai_description") or "").strip()
    return f"{head} (what it shows: {seen})" if seen else head


def _summary(plan: pol.Plan, ctx: ctxmod.TurnContext) -> str:
    q = plan.qualification
    bits = [f"stage={plan.lead_stage}"]
    foc = ctx.candidate(q["focus_variant_id"]) if q.get("focus_variant_id") else None
    if foc:
        bits.append(f"interested in {foc['product_name']}")
    for k in ("quantity", "occasion", "timeline", "delivery_location"):
        if q.get(k):
            bits.append(f"{k}={q[k]}")
    if q.get("price_quoted"):
        bits.append("price discussed")
    if q.get("pending_order"):
        bits.append("order pending confirmation")
    return "; ".join(bits)


def _money(amount: Any, currency: str) -> str:
    """An engine-issued amount as the customer reads it: ₹ and Indian digit grouping for rupees (4,500 / 1,25,000), the currency code otherwise.
    The checks read it back as exactly the issued number."""
    q = Decimal(str(amount))
    whole = q == q.to_integral_value()
    n = f"{int(q)}" if whole else f"{q:.2f}"
    head, _, frac = n.partition(".")
    neg = head.startswith("-")
    head = head.lstrip("-")
    if currency == "INR" and len(head) > 3:
        last3, rest = head[-3:], head[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        head = ",".join([*groups, last3])
    elif len(head) > 3:
        head = f"{int(head):,}"
    text = ("-" if neg else "") + head + (f".{frac}" if frac else "")
    return f"₹{text}" if currency == "INR" else f"{text} {currency}"
