# 0062: What the model is given of a chat

**Status:** accepted (founder decision, 2026-12-11).

## Context
The model was given the newest messages that fitted a 6,000-token budget, plus a one-line summary of the chat. The founder: keep the
history (WhatsApp chats are small), never summarise it, never go beyond 48 hours, size it by content length rather than a message count,
and make it clear who said what.

## Decision
- **48 hours is a hard cap** (`HISTORY_HOURS` in code, not a setting): nothing older ever reaches the model.
- Within those 48 hours, the newest messages are kept **by length**: as many as fit 1,500 estimated tokens (the founder: small, not about cost; changed from 20,000 on 2026-12-11)
  (`conversation_settings.history_tokens`, adjustable per business from 500 to 5,000), no fixed message count. The newest few are always
  kept. Nothing beyond the window is summarised or carried over.
- Nothing is summarised for the model; the dashboard's one-line chat summary is no longer model input.
- Every message carries `who`: "customer", "assistant (you, the AI)", "the business (a person from the business, replying by hand)" or
  "system note". Prompts writer v6 and planner v4 explain these and how to use the history.
- Migration 0041 moves businesses on an older default (6,000 or 20,000) to 1,500.

## How to revisit
Change the length budget per business in conversation settings; the 48-hour cap changes only by a new ADR. Evaluate with the scenario suite when either changes.
