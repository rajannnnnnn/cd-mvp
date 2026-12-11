# 0063: Every AI step is stored, with its reasoning

**Status:** accepted (founder decision, 2026-12-11).

## Context
The agent audit (ADR 0037, `agent_runs`) records what woke the AI, how it routed, what it cost and how it ended, but deliberately
none of the words. The founder wants every AI step auditable: what it was given, what it decided and why.

## Decision
A new business table `ai_steps` (row-level security, append-only for the app login): one row per step of a run, in order, written after
the run whatever its outcome (sent, nothing sent, superseded, failed):
- **model** steps (planner, writer, checker): the exact input the model was given, its structured output, the model's own reasoning when
  the provider returns it (a `reasoning` field, or the text before the JSON answer), tokens, time, the prompt version; or the error.
- **rules** step (`sales_rules`): the intent, lead stage, the directives the code decided, the pings it raised and the knowledge gaps.
- **checks** step (`reply_checks`): the reply parts and which checks passed or failed, per attempt.
Saving never breaks a reply: a failure to save is logged. Price floors never reach a model (INV-1), so none is stored.

## Consequences
Customer words are stored a second time (they are already in `messages`), under the same business isolation. `agent_runs` stays
word-free for platform-wide aggregates. A retention period for `ai_steps` is an open question for the founder.

## How to revisit
Add a retention job if the table grows; add a viewer in the operator console and the business app when needed.
