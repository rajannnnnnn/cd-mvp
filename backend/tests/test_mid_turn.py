"""ADR 0057: a customer who writes again while the system is working on an answer must never be answered with a stale reply, never pay for it, and never be
held up by it, at ANY stage until the message is handed to Meta. And: the model is given the conversation by token budget, not by message count, and there is no
human-like pacing (only a one to two second gap between the messages of one reply)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from salesai.modules.agent import context as ctxmod
from salesai.modules.delivery import plan_delivery
from salesai.modules.tenants.defaults import CONVERSATION_SETTINGS, TIMING_PARAMS
from tests.test_conversation_flow import shop_with_catalog
from tests.world import settle

# ---------------------------------------------------------------- the conversation is given to the model by token budget

def test_the_token_estimate_is_language_neutral_and_charges_other_scripts_more_per_letter():
    assert ctxmod.estimate_tokens("") == 4 and ctxmod.estimate_tokens(None) == 4
    latin, tamil = "a" * 400, "அ" * 400
    assert ctxmod.estimate_tokens(latin) == 4 + 100 and ctxmod.estimate_tokens(tamil) == 4 + 267            # a quarter of a token vs two thirds per letter


def test_the_window_is_the_newest_messages_that_fit_and_never_fewer_than_four():
    rows = [{"id": i, "body": "x" * 400} for i in range(30, 0, -1)]                    # newest first, ~104 tokens each
    kept = ctxmod.within_budget(rows, 1000)
    assert [m["id"] for m in kept] == list(range(1, 31))[-len(kept):] and 8 <= len(kept) <= 10      # the newest nine or so, oldest first
    assert len(ctxmod.within_budget(rows, 10)) == ctxmod.MIN_HISTORY                                  # even a tiny budget keeps the newest few
    short = [{"id": i, "body": "ok"} for i in range(80, 0, -1)]
    assert len(ctxmod.within_budget(short, 6000)) == 80                                               # short messages: far more than the old 20


def test_the_default_is_a_token_budget_and_the_message_count_setting_is_gone():
    assert CONVERSATION_SETTINGS["history_tokens"] == 1500 and "history_messages" not in CONVERSATION_SETTINGS   # the founder's small window (ADR 0062)


async def _add_history(world, shop, cid, rows):
    async with world.rt.db.tenant(shop.business_id) as c:
        for i, (direction, sender, status, body) in enumerate(rows):
            await c.execute(
                """INSERT INTO messages (business_id, conversation_id, wa_message_id, direction, sender, kind, body, payload, status, answered)
                   VALUES (%s,%s,%s,%s,%s,'text',%s,'{}'::jsonb,%s,true)""", (shop.business_id, cid, f"hist-{uuid.uuid4().hex}-{i}", direction, sender, body, status))


async def test_a_long_chat_is_given_to_the_model_whole_but_not_what_the_customer_never_saw(world):
    shop, _ = await shop_with_catalog(world)
    phone = "+919800030001"
    await world.customer_says(shop, phone, "hello")
    await settle(world, shop, phone)
    [cid] = [r["id"] for r in await world.q(shop, "SELECT id FROM conversations")]
    rows = [("in", "customer", "received", f"question {i}") for i in range(45)]
    rows += [("out", "ai", "cancelled", "a reply that never left"), ("out", "ai", "failed", "a reply that failed")]
    rows += [("out", "ai", "sent", "a reply that was sent")]
    await _add_history(world, shop, cid, rows)
    ctx = await ctxmod.load(world.rt.db, shop.business_id, cid, datetime.now(UTC))
    bodies = [m["body"] for m in ctx.history]
    assert len(ctx.history) > 45 and "question 0" in bodies                                           # far beyond 20 messages
    assert "a reply that never left" not in bodies and "a reply that failed" not in bodies             # never shown as if it had been said
    assert "a reply that was sent" in bodies


# ---------------------------------------------------------------- a newer message re-opens what its cancelled reply left unanswered

async def _a_committed_turn_with_one_queued_part(world, shop, phone, *, sent_part: bool):
    await world.customer_says(shop, phone, "silk saree price?")
    await settle(world, shop, phone)
    [t] = await world.q(shop, "SELECT id FROM turns ORDER BY created_at DESC LIMIT 1")
    [cid] = [r["id"] for r in await world.q(shop, "SELECT id FROM conversations")]
    async with world.rt.db.tenant(shop.business_id) as c:
        await c.execute("UPDATE messages SET status = %s WHERE turn_id=%s AND direction='out'", ("sent" if sent_part else "cancelled", t["id"]))
        await c.execute(
            """INSERT INTO messages (business_id, conversation_id, turn_id, direction, sender, kind, body, status)
               VALUES (%s,%s,%s,'out','ai','text','second part, waiting for its turn','queued')""", (shop.business_id, cid, t["id"]))
    return t["id"]


async def test_when_no_part_of_a_reply_left_the_customers_earlier_message_is_answered_again_with_the_new_one(world):
    shop, _ = await shop_with_catalog(world)
    phone = "+919800030002"
    tid = await _a_committed_turn_with_one_queued_part(world, shop, phone, sent_part=False)
    assert (await world.q(shop, "SELECT answered FROM messages WHERE direction='in' AND turn_id=%s", tid))[0]["answered"] is True
    await world.net.user_sends(shop.business_phone, phone, "and the blue one?")
    await world.drain_for(0.6, ["inbound.events", "conversation.events"])
    assert (await world.q(shop, "SELECT status, error FROM messages WHERE body='second part, waiting for its turn'"))[0]["status"] == "cancelled"
    assert (await world.q(shop, "SELECT answered FROM messages WHERE direction='in' AND body='silk saree price?'"))[0]["answered"] is False      # the next turn answers both


async def test_when_part_of_a_reply_was_already_sent_the_earlier_message_stays_answered(world):
    shop, _ = await shop_with_catalog(world)
    phone = "+919800030003"
    await _a_committed_turn_with_one_queued_part(world, shop, phone, sent_part=True)
    await world.net.user_sends(shop.business_phone, phone, "and the blue one?")
    await world.drain_for(0.6, ["inbound.events", "conversation.events"])
    assert (await world.q(shop, "SELECT status FROM messages WHERE body='second part, waiting for its turn'"))[0]["status"] == "cancelled"        # the rest of it is dropped
    assert (await world.q(shop, "SELECT answered FROM messages WHERE direction='in' AND body='silk saree price?'"))[0]["answered"] is True         # what was said stands


# ---------------------------------------------------------------- the last look before Meta

async def test_a_message_that_lands_while_the_send_is_being_prepared_cancels_it_before_meta(world, monkeypatch):
    from salesai.queue.base import Job, JobSpec
    from tests.test_conversation_flow import sim_texts
    shop, _ = await shop_with_catalog(world)
    phone = "+919800030004"
    await world.customer_says(shop, phone, "hello")
    await settle(world, shop, phone)
    [conv] = await world.q(shop, "SELECT id, version FROM conversations")
    async with world.rt.db.tenant(shop.business_id) as c:
        msg = await (await c.execute(
            """INSERT INTO messages (business_id, conversation_id, direction, sender, kind, body, status) VALUES (%s,%s,'out','ai','text','a reply that must not reach Meta','queued')
               RETURNING id""", (shop.business_id, conv["id"]))).fetchone()
    before = await sim_texts(world, shop, phone)
    real = world.rt.channels.number

    async def number_then_customer_writes(bid, nid):
        out = await real(bid, nid)                                      # the token and the rate limit have been read; the customer's message lands now
        async with world.rt.db.tenant(shop.business_id) as c:
            await c.execute("UPDATE conversations SET version = version + 1")
        return out
    monkeypatch.setattr(world.rt.channels, "number", number_then_customer_writes)
    job = Job(id="j1", attempts=1, spec=JobSpec(queue="outbound.actions", kind="execute", business_id=shop.business_id,
                                                payload={"conversation_id": str(conv["id"]), "action": "send_text", "message_id": str(msg["id"]), "version": conv["version"]}))
    await world.rt.sender.execute(job)
    [row] = await world.q(shop, "SELECT status, error FROM messages WHERE id=%s", msg["id"])
    assert (row["status"], row["error"]) == ("cancelled", "superseded")                    # stopped at the last look, before the call to Meta
    assert await sim_texts(world, shop, phone) == before                                   # nothing reached the customer


# ---------------------------------------------------------------- no deliberate delay at all; the send queue keeps the parts in order (ADR 0075)

def test_the_defaults_have_no_reading_typing_or_part_wait():
    assert TIMING_PARAMS["read_delay"]["max_ms"] == 0 and TIMING_PARAMS["typing_ms_per_char"]["max_ms"] == 0
    assert (TIMING_PARAMS["part_gap"]["min_ms"], TIMING_PARAMS["part_gap"]["max_ms"]) == (0, 0)


def test_a_reply_and_all_its_parts_leave_at_once_in_order():
    acts = plan_delivery(["first part", "second part", "third part"], None, TIMING_PARAMS)
    sends = [a for a in acts if a.action == "send_text"]
    assert [a.part_index for a in sends] == [0, 1, 2] and sends[0].delay_ms == 0 and acts[0].action == "mark_read" and acts[0].delay_ms == 0
    gaps = [sends[1].delay_ms - sends[0].delay_ms, sends[2].delay_ms - sends[1].delay_ms]
    assert all(g == 0 for g in gaps), gaps
    assert [a.text for a in sends] == ["first part", "second part", "third part"]      # planned in order; the queue sends them in that order
    assert [a.action for a in acts].count("typing") <= 1          # no "typing..." call to Meta between parts: it would hold the next part back


def test_a_reaction_goes_with_the_reply_not_300_ms_before_it():
    acts = plan_delivery(["thanks!"], "👍", TIMING_PARAMS)
    assert [a.action for a in acts if a.action in ("send_reaction", "send_text")] == ["send_reaction", "send_text"]
    assert all(a.delay_ms == 0 for a in acts)
    # the typing indicator was already showing while the words were written: the first part still leaves without an extra beat
    acts = plan_delivery(["only part"], None, TIMING_PARAMS, include_read=False, elapsed_ms=3000)
    assert [a for a in acts if a.action == "send_text"][0].delay_ms == 0
