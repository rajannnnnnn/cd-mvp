# 0073 — No wait for the customer to finish: a turn starts the moment a message is filed

Status: accepted (2026-12-12, founder: "drop the wait for customer to finish, entirely destroy it"). Supersedes the turn-detection
parts of ADR 0036 and the end-of-turn model of ADR 0057. Mid-turn handling from ADR 0057 stays.

## Context
Measured on one message, the end-of-turn wait was the largest deliberate delay: at least 1.2 s of quiet, 3.5 s after an unfinished
-looking message, up to 12 s, plus up to 0.8 s for the end-of-turn model, before any work began.

## Decision
- The turn job (`start_turn`, on `message.received` and `conversation.turn_requested`) starts the agent at once.
- Removed: the rules (`eot.py`), the end-of-turn model (`eot_jev.py`, the `EOT_*` settings), the per-shop thresholds
  (`first_check_ms`, `max_wait_ms`, `min_quiet_complete_ms`, `min_quiet_incomplete_ms`, `default_gap_ms`: gone from the API and,
  by migration 0051, from every shop's settings), the labelled corpus and its tests.
- Kept: a message that arrives while a turn runs raises the conversation version, so the running turn is stale (INV-7). It stops
  before the writer, or its parts are refused at send time, and the next turn answers every unanswered message together.
- Migration 0051 renames queued work (`eot_check` jobs, unpublished `conversation.eot_recheck` events) so nothing in flight is lost.

## Consequences
A single message is answered about 1.2–4 s sooner. A customer who writes in several quick pieces may cause a started turn to be
dropped and redone; the cost is a wasted planner call, never a wrong or doubled reply (INV-7 at send time).

## Revisit
If wasted calls from bursts become a real cost (turn records: outcome `superseded`), a fixed short delay can be put back as one
per-shop setting on the `start_turn` job's run time.
