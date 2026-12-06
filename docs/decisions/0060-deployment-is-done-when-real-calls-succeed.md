# 0060 A deployment is done only when real calls succeed

**Status:** accepted · 2026-12-03 · founder: "during deployment check with an API call; deployment is not done without a successful LLM API key call, in real deployments too and also in easy; make the necessary checks, DB call, LLM call and all; not only reachable but also truncation and other possible issues; you can make the call with a real prompt"; "currently not Meta"

## Context
Containers that are "healthy" proved little: a part with a key the network cannot reach (an `openrouter.ai` handshake blocked by the office network), a database that is behind its migrations (`'billing_email'` errors in the app), or a model reply that is cut off, all looked deployed.

## Decision
`python -m salesai doctor <role> --deploy` runs what the part needs, every check a real call, none skippable: **every part** logs in to the database with each of its logins and finds every migration applied; **the shop API and the console** also check the separation of secrets; **the agent** makes real model calls with the shipped planner, writer and checker prompts, the production output limits and effort, on a made-up shop, in English and in Hindi, and fails on: the stand-in model, a call that errors (with the reason), a reply cut off or too close to its limit, a reply that is not valid for the schema, a host that returns no token usage, a model with no price, text that comes back garbled, a product id that was not in the list, or a step slower than 25 s; **the gateway** checks that Meta (or the stand-in address) answers, and that the platform token is accepted when there is one. When Meta is not connected at all (no app id, no token, the default address) that one check is skipped and says why.
`scripts/stack.ps1` and `scripts/stack.sh` run it after every `up` (the db part after its migrations): they wait for the part's containers to be healthy, then run it inside the part's own container with its real settings. A failure ends with "DEPLOYMENT NOT DONE" and a non-zero exit, and `scripts/update.ps1` (the easy deploy) stops there. There is no flag to skip it; `-Only` (a subset of services) is the one case that is not verified, and says so.

## Consequences
A deploy takes a few seconds longer and costs a handful of model tokens (five small calls). The stand-in model can no longer be deployed through the stack scripts (it still runs in the tests and in `scripts/demo.ps1`). A blocked network path to the model now stops the deploy with the reason, instead of failing on the first customer.

## How to revisit
Each check is a function in `backend/src/salesai/doctor.py` (`verify`). Add a check there and it is part of every deployment.
