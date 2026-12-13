"""Event-driven hand-offs (ADR 0074): the database notifies the waiting part the moment there is work, a missed notification costs
at most one backup poll, and with no notifications at all every part still works on its own poll."""
from __future__ import annotations

import asyncio
import time
import uuid

from salesai.events.outbox import emit
from salesai.queue.base import JobSpec
from salesai.queue.worker import HandlerRegistry, WorkerRunner
from salesai.wake import CONVERSATION, JOBS, OUTBOX, Signal, Waker


# ---------------------------------------------------------------- without a database: who is woken by what

async def test_each_notification_wakes_only_its_own_waiters():
    w = Waker("postgresql://unused")
    relay, turns, sends = w.outbox(), w.jobs(["conversation.turns"]), w.jobs(["outbound.actions"])
    with w.conversation("c1") as c1, w.conversation("c2") as c2:
        w.dispatch(JOBS, "conversation.turns")
        assert turns._ev.is_set() and not sends._ev.is_set() and not relay._ev.is_set()
        w.dispatch(OUTBOX, "")
        assert relay._ev.is_set()
        w.dispatch(CONVERSATION, "c2")
        assert c2._ev.is_set() and not c1._ev.is_set()
    assert "c1" not in w._conversations and "c2" not in w._conversations      # a finished turn leaves nothing behind


async def test_a_signal_set_while_looking_is_not_lost():
    s = Signal()
    s.clear()            # the waiter clears, then looks for work...
    s.set()              # ...a notification lands while it looks...
    t0 = time.perf_counter()
    assert await s.wait(5) is True and time.perf_counter() - t0 < 0.1          # ...so the wait returns at once


async def test_without_notifications_waiters_use_their_own_fast_poll():
    w = Waker("postgresql://unused", backup_poll_s=0.5)
    assert w.poll_s(0.05) == 0.05          # not connected: the old fast poll
    w.connected = True
    assert w.poll_s(0.05) == 0.5           # notifications flow: the poll is only a backup


async def test_stop_ends_a_wait_at_once():
    s, stop = Signal(), asyncio.Event()
    stop.set()
    t0 = time.perf_counter()
    assert await s.wait(5, stop) is False and time.perf_counter() - t0 < 0.1


# ---------------------------------------------------------------- against the database: the triggers of migration 0052

async def _listening(rt) -> Waker:
    w = Waker(rt.settings.system_database_url, backup_poll_s=30)
    await w.start()
    for _ in range(100):
        if w.connected:
            return w
        await asyncio.sleep(0.05)
    raise AssertionError("the notification connection did not open")


async def _woken(sig: Signal, within_s: float = 2.0) -> float:
    t0 = time.perf_counter()
    assert await sig.wait(within_s), "not woken"
    return time.perf_counter() - t0


async def test_the_database_wakes_the_relay_the_workers_and_a_running_turn(world):
    rt = world.rt
    shop = await world.make_shop()
    w = await _listening(rt)
    try:
        relay, turns = w.outbox(), w.jobs(["conversation.turns"])
        await world.customer_says(shop, "+919700000101", "hi")              # webhook stored: an outbox row
        await _woken(relay)
        relay.clear()
        await world.drain_for(0.3, ["inbound.events"])                      # filed: the turn job is published
        await _woken(turns)
        [conv] = await world.q(shop, "SELECT id FROM conversations")
        with w.conversation(conv["id"]) as moved:
            await world.customer_says(shop, "+919700000101", "do you have silk?")
            await world.drain_for(0.3, ["inbound.events", "conversation.events"])    # filing it moves the chat's version
            await _woken(moved)
    finally:
        await w.stop()


async def test_a_finished_job_wakes_the_workers_waiting_behind_it(rt):
    w = await _listening(rt)
    q = f"wake-{uuid.uuid4().hex[:6]}"
    try:
        await rt.queue.publish(JobSpec(queue=q, kind="k", payload={}, ordering_key="same-chat"))
        [job] = await rt.queue.claim([q], "w")
        sig = w.jobs([q])
        sig.clear()
        await rt.queue.complete(job)            # frees the chat's place in line
        await _woken(sig)
    finally:
        await w.stop()


async def test_a_worker_takes_new_work_at_once_not_at_its_next_poll(rt):
    w = await _listening(rt)
    q = f"wake-{uuid.uuid4().hex[:6]}"
    seen: list[float] = []
    reg = HandlerRegistry()

    async def handler(job):
        seen.append(time.perf_counter())
    reg.add(q, "k", handler)
    runner = WorkerRunner(rt.queue, reg, [q], tenant_cap=None, poll_s=20, waker=w)     # its own poll would be 20 s
    stop = asyncio.Event()
    task = asyncio.create_task(runner.run(stop))
    try:
        await asyncio.sleep(0.3)                # the worker is idle, waiting
        t0 = time.perf_counter()
        await rt.queue.publish(JobSpec(queue=q, kind="k", payload={}))
        for _ in range(100):
            if seen:
                break
            await asyncio.sleep(0.02)
        assert seen and seen[0] - t0 < 1.0, "the worker waited for its poll instead of being woken"
    finally:
        stop.set()
        await task
        await w.stop()


async def test_emit_in_a_transaction_wakes_only_after_commit(rt, world):
    shop = await world.make_shop()
    w = await _listening(rt)
    try:
        sig = w.outbox()
        sig.clear()
        async with rt.db.system_tx() as c:
            await emit(c, "conversation.state_changed", {"conversation_id": uuid.uuid4()}, business_id=shop.business_id)
            await asyncio.sleep(0.3)
            assert not sig._ev.is_set()         # nothing is said before the row can be seen
        await _woken(sig)
    finally:
        await w.stop()
