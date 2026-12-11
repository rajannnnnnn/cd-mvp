# 0069 — A longer reply goes as a few short messages

Status: accepted (2026-12-11, founder: "ai is always replying in one full message always even it is big. that is the issue")

## Context
ADR 0026 made one message the default: the writer was told "one message unless the answer genuinely needs more", and the shaper joined
the writer's parts back into one unless the total passed 320 characters or the customer wrote in bursts. In practice every reply,
however long, arrived as one block, which is not how people text on WhatsApp.

## Decision
- The writer is told: a short answer is one message; a longer one goes as 2 or 3 short messages, one or two sentences each.
- The shaper keeps the writer's parts as written, and cuts a single part longer than `split_over_chars` (now 160) at paragraph and
  sentence ends into about-even messages, at most `max_reply_parts` (3). A sentence is never cut, and no stray one-liner is left at the end.
  Sentence ends come from punctuation across scripts (. ! ? । ॥ 。 ！ ？ ؟), never from words of a language.
- Existing businesses on the old 320 move to 160 (migration 0050); a value set on purpose is left alone.

## Consequences
More messages per reply. Messages of one reply go out 300 ms apart (ADR 0068), so the customer sees them together.

## How to revisit
`split_over_chars` and `max_reply_parts` are per-business settings.
