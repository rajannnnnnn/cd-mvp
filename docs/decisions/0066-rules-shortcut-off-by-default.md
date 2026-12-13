# 0066 — The planner's rules shortcut is off by default

Status: accepted · 2026-12-11 · changes the default set by ADR 0039

## Context
ADR 0039 put deterministic rules in front of the planner model. For greetings, thanks and similar messages, the rules answered alone, with no model call.

Those rules recognise messages through word lists written for English, Hindi and Hinglish, and they also set the conversation's language. The founder's rules are:
- language is the model's job;
- no language word lists in code;
- never a bias towards any one language.

Under the shortcut, a customer writing in one of those three languages got their language decided by code. Customers writing in any other language got the model.

## Decision
- `TIERING_ENABLED` now defaults to false, so the model reads every message, in every language.
- The code stays as a seam and can be turned back on by setting `TIERING_ENABLED=true`.
- The local stand-in (`LLM_PROVIDER=local`, with its fixed English, Hindi and Hinglish texts) is a test fixture only. Production already refuses it on every stage, so its texts never reach a customer.

## Consequences
- Greetings and thanks now cost one planner call each, and are a little slower.
- No customer's language is decided by a word list.

## How to revisit
Turn the shortcut back on only with rules that are language-neutral: for example, emoji-only messages, or a model-free classifier that covers every language the product serves.
