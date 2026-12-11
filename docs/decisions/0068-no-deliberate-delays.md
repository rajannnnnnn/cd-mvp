# 0068 — No deliberate delay in replies

Status: accepted (2026-12-11, founder's decision: "drop all that deliberately delays AI reply. we need fast messaging")

## Context
ADR 0057 removed human-like read and typing delays but kept 1–2 s between the messages of one reply, a reaction-to-reply pause, and the
owner's choice to "reply a little slower" or "wait until we open" when the business is closed.

## Decision
- The messages of one reply go out 300 ms apart, only so WhatsApp shows them in order; a reaction goes 300 ms before the reply.
- The after-hours choice is removed (API, Settings): replies are never slowed or held until opening time. Every business is set to
  `reply_normally` and `slower_multiplier` is dropped (migration 0048).
- What remains is not a deliberate delay: the wait for the customer to finish their turn (end-of-turn detection, ADR 0036/0057) and the
  model's own time.

## Consequences
Follow-ups no longer move to opening hours (the setting they read is always `reply_normally`).

## How to revisit
If a business needs quiet hours, add it as an explicit owner choice with the founder; do not reintroduce pacing.
