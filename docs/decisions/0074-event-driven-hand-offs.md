# 0074 — Event-driven hand-offs: the database notifies, the poll is only a backup

Status: accepted (2026-12-12, founder: "if the gateway is not event driven make it event driven"; "make it 0.5 seconds")

## Context
A customer message crosses three hand-offs (webhook → filing → turn → send). Each was found by asking the database on a timer:
the relay every 100 ms, each worker every 50–100 ms, a running turn every 250 ms for a newer message. With a database far away
each ask is itself a round trip, so hand-offs cost about 0.3 s or more per message, and idle parts kept the database busy.

## Options
1. Shorter polls: more load, still a wait per hop.
2. A message broker (Redis streams, NATS): a new moving part, a second source of truth next to the outbox.
3. Postgres LISTEN/NOTIFY on the tables we already write.

## Decision
Option 3. Migration 0052 adds triggers: a new outbox row notifies `chatdeal_outbox`; a job that becomes ready, or finishes (which
frees its chat's place in line), notifies `chatdeal_jobs` with its queue; a chat whose version moves notifies
`chatdeal_conversation` with its id. Postgres sends them only at commit, and folds duplicates within one transaction.
`salesai/wake.py` keeps one LISTEN connection per long-running process (worker, scheduler) and wakes exactly the waiters concerned:
the relay, the workers of that queue, a turn of that chat. A notification is a hint; the woken part still reads the database.

- Backup poll: `WAKE_BACKUP_POLL_MS` (500 ms) catches a notification that was ever missed.
- While the LISTEN connection is down, every part uses its old fast poll (50 ms, 100 ms, 250 ms) until it is back; on reconnect every
  waiter looks once. `WAKE_ENABLED=false` turns it all off.
- Tests and one-shot tools never open the connection; the Redis queue backend keeps its own polling.

## Consequences
Each hand-off costs a notification (a few milliseconds plus one network trip) instead of up to a poll period plus a query. Idle
parts ask the database twice a second instead of 10–20 times. One more connection per process.

## Revisit
If a broker is ever introduced for other reasons, the `Signal`/`Waker` seam takes its wake-ups the same way.
