# 0076. One model call per turn where it is safe (compose), the writer as the fallback

Status: accepted (2026-12-12)

## Context
A reply took two model calls in sequence: the planner (what does the customer want) and, after the rules and the pricing engine, the writer
(the words). Each call is a full network round trip plus generation, so the model alone took most of a 7–10 s target. Most turns are simple
(a greeting, a product question, a plain price) and the writer adds nothing the planner could not have written. The founder wants one call per
turn where safe, with nothing removed: the two-call path must stay, both as the fallback and as a setting.

## Options
1. Keep two calls; make each faster (smaller models, lower effort). Cuts latency only so far; still two round trips.
2. Run the writer speculatively in parallel with the planner. Two calls' cost every turn; the writer cannot see the engine's decision.
3. **One compose call that plans and drafts; the code decides exactly as before; the draft is sent only when it fits that decision and passes
   every check; otherwise the writer writes from the same plan.**
4. Let one call do everything, including prices. Breaks INV-1/INV-2 (the model would decide or see money). Rejected.

## Decision
Option 3, selected by `AGENT_CALLS` (`one` default, `two` = the old path exactly).
- Stage `compose`, prompt `composer.v1`, schema `ComposeOutput` = `PlannerOutput` + `parts` (0–4) + `not_in_own_words`. Input = the planner's
  floor-free input + the writer's voice fields that do not depend on the plan (honorific, style_examples, first_reply, customer_style, reply_hint).
  It runs on the planner's vendor, model and effort; never the rules tier (it must write too).
- The planning fields go through `pol.build_plan` unchanged: INV-1/INV-2 are untouched; the model never sees the floor and never writes an amount.
  A price in the draft is only a placeholder `{price:<variant_id>}`.
- The draft is used only if ALL hold, else the writer runs from the same plan (the planner is not run again), with the checks' findings as feedback:
  - the plan is not silent / reaction-only (those need no words and use no writer either way);
  - the draft has parts and its own action is `reply`;
  - every directive is of a type the model could write without the code's decision (`DRAFT_OK_DIRECTIVES`: greeting, facts, info, availability,
    a quote, ...). Hand-over notices, orders, visit captures, qualifying asks, order summaries and any unclassified type go to the writer;
  - pictures chosen for the reply were also planned by the draft;
  - every pricing evaluation is a plain exact quote with only a `price` value (no list price, discount, total, offer, free item, condition or urgency);
    any negotiation (concede, hold, accept, needs_concession, ask_qualify, handoff, range, from) goes to the writer;
  - every placeholder names a variant the engine priced in this turn; an unknown, unissued or malformed placeholder goes to the writer;
  - after filling (₹ with Indian grouping), `run_checks` passes (so a raw invented number fails), and the model check runs under the same
    conditions as for a writer reply and passes.
- Audit: a `route/reply_path` step records `compose` or `compose->writer` with the reason; the turn's `checks` carry `path` and `fallback_reason`;
  the planning output is stored under `planner` as before (without the draft). `route_of` is unchanged.
- The local stand-in plans the compose stage and leaves the words empty, so every local turn exercises the writer fallback; tests pin
  `AGENT_CALLS=two` for the existing suite and `tests/test_one_call.py` covers the one-call path.

## Consequences
- Simple turns: one model call (roughly half the model time). Worst case: compose + writer, the old two calls (the compose prompt is longer
  than the planner's, so a fallback turn costs slightly more than before).
- The draft's quality depends on one prompt doing two jobs; the code still owns every price, stock claim, hand-over and check.
- New directive types are written by the writer until someone adds them to `DRAFT_OK_DIRECTIVES`: the safe default.

## How to revisit
Watch the share of `compose->writer` turns and their reasons in turn records. If fallbacks dominate, widen the prompt or the accepted
directives (with tests); if drafts misbehave, set `AGENT_CALLS=two` (no deploy of code needed). Negotiated prices could later be filled by
placeholders too (`{discount:...}`), behind the same check.
