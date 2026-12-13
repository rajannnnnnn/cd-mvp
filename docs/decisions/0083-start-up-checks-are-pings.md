# 0083: Start-up checks are pings, run at the same time

Status: accepted (2026-12-12). Founder: "do not do a network call for every table, just one ping from the relevant db url"; "just one [AI call] should be enough"; "make everything minimal".

## Context
Against a database in us-east-2 (about 0.25 s a round trip, 2 s to open a connection from India) the start-up checks took minutes:
the migration read all 122 tables twice with each login (about 600 trips), every check ran one after another, the agent made five model
calls and a picture-reading call, and S3 was written, read back and deleted.

## Decision
One call per thing a part depends on, all at the same time (asyncio.gather):
- database: one SELECT 1 per login, the logins in parallel; the list of applied migrations (one query).
- the login separation (INV-1): once, in the migration job, which holds every login. The per-table reads are gone: the migration creates the tables and grants.
- S3: one put of a small object at one fixed key (overwritten each start).
- SES: one call (the mail check); the alert check only looks at the settings.
- the model: one planner call with the real prompt. Picture reading is not probed at start-up (it never blocks, ADR 0065).
- Meta: unchanged (one call each).

## Consequences
Starts take seconds, not minutes. A broken writer or checker stage, or a table whose grant is missing, now shows on the first real turn
(alerts and the turn records report it) instead of at start-up. INV-1 is still proven at deployment (separation check) and by the test suite.

## How to revisit
If a stage-specific failure reaches customers, add that one stage back to the probe, in parallel.
