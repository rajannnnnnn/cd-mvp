"""Event-driven hand-offs (ADR 0074). One LISTEN connection per process turns the database's notifications (migration 0052)
into wake-ups: the outbox relay, the queue workers and a running turn wait on a `Signal` instead of asking on a timer.

A notification is a hint, never the source of truth: whoever wakes still reads the database. So a lost notification costs at
most one backup poll (`WAKE_BACKUP_POLL_MS`, 0.5 s), and while the LISTEN connection is down every waiter falls back to its old
fast poll. Nothing ever depends on a notification arriving."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import defaultdict
from typing import Any

log = logging.getLogger("salesai.wake")

OUTBOX, JOBS, CONVERSATION = "chatdeal_outbox", "chatdeal_jobs", "chatdeal_conversation"


class Signal:
    """A level-triggered wake-up. Pattern, which loses nothing: `clear()`, then look for work, then `wait()` only if there was none
    (a notification that arrives while looking keeps the signal set, so the wait returns at once)."""

    def __init__(self) -> None:
        self._ev = asyncio.Event()

    def set(self) -> None:
        self._ev.set()

    def clear(self) -> None:
        self._ev.clear()

    async def wait(self, timeout_s: float, stop: asyncio.Event | None = None) -> bool:
        """True when woken, False on timeout or stop."""
        waits = [asyncio.ensure_future(self._ev.wait())]
        if stop is not None:
            waits.append(asyncio.ensure_future(stop.wait()))
        try:
            done, _ = await asyncio.wait(waits, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waits:
                w.cancel()
        return self._ev.is_set() and bool(done)


class Waker:
    """Listens on the three channels. `connected` says whether notifications are flowing right now; waiters use their backup poll
    when it is, and their old fast poll when it is not."""

    def __init__(self, dsn: str, backup_poll_s: float = 0.5):
        self.dsn, self.backup_poll_s = dsn, backup_poll_s
        self.connected = False
        self._queues: dict[str, set[Signal]] = defaultdict(set)          # queue name -> workers' signals
        self._outbox: set[Signal] = set()
        self._conversations: dict[str, set[Signal]] = defaultdict(set)   # conversation id -> running turns' signals
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ subscriptions
    def outbox(self) -> Signal:
        s = Signal()
        self._outbox.add(s)
        return s

    def jobs(self, queues: list[str]) -> Signal:
        s = Signal()
        for q in queues:
            self._queues[q].add(s)
        return s

    @contextlib.contextmanager
    def conversation(self, conversation_id: Any) -> Any:
        """A signal for one chat while a turn runs; removed afterwards."""
        key, s = str(conversation_id), Signal()
        self._conversations[key].add(s)
        try:
            yield s
        finally:
            self._conversations[key].discard(s)
            if not self._conversations[key]:
                del self._conversations[key]

    def poll_s(self, fallback_s: float) -> float:
        """How long a waiter sleeps when there is nothing to do: the backup poll while notifications flow, else its own fast poll."""
        return self.backup_poll_s if self.connected else fallback_s

    # ------------------------------------------------------------------ the listening connection
    def dispatch(self, channel: str, payload: str) -> None:
        if channel == OUTBOX:
            targets: set[Signal] = self._outbox
        elif channel == JOBS:
            targets = self._queues.get(payload, set())
        elif channel == CONVERSATION:
            targets = self._conversations.get(payload, set())
        else:
            return
        for s in list(targets):
            s.set()

    def _wake_all(self) -> None:
        """After (re)connecting, anything may have been missed: everyone looks once."""
        for group in (self._outbox, *self._queues.values(), *self._conversations.values()):
            for s in list(group):
                s.set()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        self.connected = False

    async def _run(self) -> None:
        import psycopg
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(self.dsn, autocommit=True, connect_timeout=20) as conn:
                    for ch in (OUTBOX, JOBS, CONVERSATION):
                        await conn.execute(f"LISTEN {ch}")
                    self.connected = True
                    self._wake_all()
                    log.info("listening for database notifications: hand-offs are event-driven")
                    async for n in conn.notifies():
                        self.dispatch(n.channel, n.payload)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                if self.connected:
                    log.warning("notification connection lost; falling back to fast polling while it reconnects", exc_info=True)
                self.connected = False
                await asyncio.sleep(1)
