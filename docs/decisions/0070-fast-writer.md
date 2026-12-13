# 0070 — The writer thinks less and runs on the fastest host

Status: accepted (2026-12-11, founder: "why is the writer taking 14-20 seconds")

## Context
The writer (openai/gpt-oss-20b through OpenRouter) took 6–21 s per call. The reply a customer sees is 40–80 tokens, but the
model spent 400–1,500 tokens reasoning first at medium effort, and OpenRouter routed it to hosts producing about 70–80 tokens a
second. The same model runs at several hundred to over a thousand tokens a second on the fastest hosts, at a similar price.

## Decision
- Writer effort low (planner was already low in deployment; check stays low). The planner, the price checks and the reply
  check still guard every reply (INV-2), so less thinking in the writer does not loosen what may be said.
- On OpenRouter every request asks for the fastest host first (`provider.sort = throughput`), with fallback to the others, so a
  slow or failing host is never the only choice. Setting `OPENAI_COMPAT_PROVIDER_SORT`; ignored for other base URLs.

## Consequences
Faster replies; per-token prices vary a little by host. Answer quality at low effort should be checked with the evaluation scenarios.

## How to revisit
`LLM_EFFORT_WRITER` back to medium, or `OPENAI_COMPAT_PROVIDER_SORT` to latency, price or empty.
