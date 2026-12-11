# 0061: A hand-over is a ping; the assistant keeps talking

**Status:** accepted (founder decision, 2026-12-10). Supersedes the hand-over pause of PAUSING_REASONS and the fixed
"holding message" of INV-12's earlier reading.

## Context
Almost every chat ended up "handed over": any model failure sent a fixed "please hold on, I'm connecting you to the owner"
message and paused the assistant for two hours, and every later message in that chat was then left unanswered. Requests for a
person, complaints and unknown questions paused the assistant too. The founder: "it is ping, not a full handover, so AI keeps talking".

## Options
1. Keep the pause and fix only the model failures.
2. A hand-over pings the business (dashboard, and the alert channel when it is on) and the assistant stays in the chat.

## Decision
Option 2.
- `create_handoff` records the hand-over and pings; it never pauses the assistant (`PAUSING_REASONS` is empty). Only a person from the
  business replying by hand (or a manual stop) pauses it, as before.
- The writer is told a `handoff_notice` means "the team was pinged": it says so in its own words, keeps helping, never says the chat is
  being transferred, never promises a time or names a person.
- A model that cannot be reached sends nothing at all: no fixed message (no hard-coded assistant text). The turn is retried by the
  queue; when the retries run out, the message stays unanswered, the business is pinged (`system_failure`) and the founder is alerted.
- Replies that fail the checks twice: nothing unchecked is sent; the business is pinged; the next message is answered normally.

## Consequences
A customer is never stuck behind a pause they cannot see. A model outage is silent to the customer for the retry window. INV-12's
intent (no customer message is silently lost) holds through the ping and the founder alert.

## How to revisit
If businesses want a real "take over" mode, add it as an explicit action from the dashboard (a person presses "I'll take it"), not as an
automatic side effect.
