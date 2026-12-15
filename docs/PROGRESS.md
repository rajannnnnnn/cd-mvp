# PROGRESS

**Read this first in every session** (see `CLAUDE.md`). It is the project's memory: where things stand, what is verified,
what is open, and what to do next. Keep it current; update it at the end of every session.

_Last updated: 2026-12-13._ **v1 is done and deployed. Version 2 is planned in section 10, waiting for the founder's approval; no v2 code yet. The founder's v1 follow-ups (invoice PDFs, the proven business email, plan labels, two console admins) are in the session log.**

## 1. The product in two paragraphs

A multi-tenant SaaS for India. A small business connects its own WhatsApp number; an AI sales assistant answers customers
in the owner's voice and language (Hindi, English, Hinglish), quotes prices only from a deterministic pricing engine within
limits the owner sets (including a private lowest price the AI never sees), negotiates in small steps, captures orders and
store visits, and brings the owner in on complaints, unknown questions and requests for a human. The owner steers from
WhatsApp or a web app; an operator console serves the platform team.

The immediate goal is a **working, production-grade MVP to show the co-founders**: the real system end to end, with the
WhatsApp network simulated (no Meta account exists yet) and a deterministic stand-in for the language model (no API key yet).
Everything else about the product is real code, not mock-ups.

## 2. Standing directives from the founder (still in force)

- **Build and test; do not deploy.** The founder will handle deployment later. Provide containers and compose, nothing more.
- **Never mock product behaviour.** Only external vendors may be replaced, by local servers that speak their wire format.
  The language-model stand-in must be real, runnable code selected purely by configuration.
- **Implement the full data model and features in scope now**, not placeholders "for later". Stay within PRD v1 scope.
- **Backend and frontend are separate deployables**; Docker Compose runs them together on one machine.
- **Small-startup focus:** simple operations, few moving parts, cheap to run.
- **Identity is the WhatsApp number.** Authentication is one-time codes delivered over WhatsApp.
- **Client-side-rendered app; static hosting is fine.** A marketing site comes first, then login.
- **Voice notes are out of scope for now** (ADR 0015; the seam is kept).
- **The frontend must be impressive and honest** for the co-founders, in English and Hindi, mobile first.
- The product is named **ChatDeal** (`VITE_BRAND`, renamed from the working name "Saathi" on the founder's instruction); the legal entity and domain are not chosen yet. Browser storage keys moved from `saathi.*` to `chatdeal.*` (everyone signs in once more). Infra identifiers (compose project `saathi`, image tags, Terraform names, `/opt/saathi`) are left as they are on purpose: renaming the compose project would orphan existing local database volumes.
- No pull requests unless the founder asks.
- **Full self-serve SaaS** (added 2026-10-04): marketing home, pricing and ad pages; sign-up and sign-in by mobile number with **any one-time code
  accepted for now** (the real OTP comes once the company exists); onboarding (business, products, WhatsApp, assistant preferences); shop
  addresses (`/<shop-name>` lands on the dashboard); analytics, reports, AI preferences; billing. **The app is English only**; voice notes are
  removed from the product surface. Operations must work even where real messaging or payments cannot be tested yet.

## 3. Milestone status (from `CLAUDE.md`)

Legend: **Done** = implemented and covered by automated tests. **Partial** = implemented, with the gaps listed.

| # | Milestone | Status | Evidence / gaps |
|---|---|---|---|
| M1 | Foundations | **Done, one gap** | ADRs 0001–0015, repo layout, validated config, health/readiness on every role, Dockerfiles, compose, CI with boundary gate, one-command start. Gap: images never built with a Docker daemon in the authoring environment (CI builds them). |
| M2 | Data and tenancy | **Done** | RLS + composite FKs + four DB roles; floors in their own table behind SECURITY DEFINER functions; cross-tenant tests on every table/view/role (`test_tenant_isolation.py`); export and hard delete; migrations separate; `db/schema.sql` snapshot. |
| M3 | Async backbone | **Done** | Queue interface with Postgres and Redis backends passing one property suite; whole pipeline also passes on Redis; versioned event envelope with transactional outbox and relay. |
| M4 | Channels | **Partial** | Simulator channel + dev chat view + signed-webhook ingress meeting NFR-1/INV-6; WhatsApp Cloud adapter; all Meta event types handled **from synthetic payloads written from documentation**, not recordings (no Meta number yet). NFR-1 load test written and run (section 4). |
| M5 | Conversation engine | **Done** | End-of-turn heuristic, batching, interrupts, owner takeover, stop/start, personal/opt-out, 24h window; behaviours 1–7 tested end to end. |
| M6 | Pricing engine | **Done** | Pure engine, hypothesis property tests (mutation-checked), golden file shared with the marketing demo. |
| M7 | Agent | **Partial** | Context assembly, planner → engine → writer → checks pipeline, versioned prompts, turn records, resilient provider chain, Anthropic adapter tested against a fake Messages API. Conversation evaluation suite built (`backend/tests/evals/`, 32 scenarios, invariant graders) and **passes 32/32 with the local stand-in**. **Missing: running it against real models and measuring cost per conversation** (needs an API key). |
| M8 | Delivery | **Done** | Paced multi-part replies, per-business timing parameters, send-time checks (version, window, pause, opt-out, number status), per-number rate limit. |
| M9 | Owner loop | **Done** | Handoff/deal alerts, knowledge gaps, stop/start, daily summary, config-by-chat with read-back confirmation, disconnection handling, quality alerts. |
| M10 | Media (voice) | **Deferred by the founder** | ADR 0015. Audio is stored and answered with a polite "please type"; no transcriber. |
| M11 | API | **Done** | Every PRD capability under `/api/v1`, OpenAPI contract committed, generated typed client, roles (owner, staff, operator), idempotency keys, consistent errors, SSE live updates. Embedded Signup completion endpoint implemented against a fake Graph server (**unverified with real Meta**). |
| M12 | Frontend | **Done** | Marketing site (EN/HI, live price-limits demo, legal pages), login, dashboard, chats, pipeline, inbox, catalog (write-only floor, ladder preview), offers, "My voice" style examples (how the owner writes; not voice notes), customers, settings (including the owner's own data export and delete), playground, operator console. **The app is English only by founder decision**; the marketing site keeps its EN/HI toggle. Voice notes appear nowhere in the product surface. The in-app "Connect a WhatsApp number" button exists but is unverified against Meta. |
| M13 | Hardening | **Partial** | Structured JSON logs with redaction and a request id on every API call, Prometheus metrics, operator alerts **routed to a webhook and/or WhatsApp** (ADR 0017), scheduler retention, evaluation suite, load-test harness with results (section 4). **Missing: distributed tracing across the queue hops, a run of the evaluations on real models.** |
| M14 | Meta onboarding | **Partial** | Embedded Signup completion, account/quality events, disconnection handling are implemented and tested against fakes. **Needs verification with a real Meta test number**; the browser-side Embedded Signup button is built but tested only against fakes. |
| M15 | SaaS layer (founder request, 2026-10-04) | **Done in the simulated environment** | Self-serve sign-up by mobile number (any code accepted in demo mode), onboarding wizard (business, details, products, WhatsApp, assistant preferences, go live), shop addresses `/app/<slug>` with `/<slug>` short links, marketing home + pricing + ad landing + contact pages, billing (plans, 14-day trial, subscriptions, GST invoices, usage and limits, test and manual payment providers, operator reconciliation), analytics, reports with CSV export. **Unverified:** the Caddy short-link rule (no Caddy binary here), real payments, real OTP delivery. ADRs 0018, 0019. |

## 4. What has been verified, and how

Automated (run in CI, commands in `docs/RUNNING.md`): backend lint, strict typing (with the documented relaxation in ADR
0010), module-boundary check, the full backend suite on the Postgres queue, the async pipeline on the Redis queue, API
contract drift, frontend typecheck, unit tests and build, compose validation. Browser tests (`frontend/e2e/`) cover the
marketing site, authentication, every owner screen, the floor-privacy rule in the UI, a customer conversation in the
playground (including "never below the floor"), the operator console, and mobile layouts.

Verified by hand in the authoring environment: the installed backend wheel starts every process role and serves the
role-specific routes; migrations apply from scratch; the dev stack is reproducible from `docs/RUNNING.md` (database,
migrations, seed, backend, frontend); screenshots reviewed for every screen at desktop width, and the marketing site and
login on mobile and in dark mode.

**Measured (authoring machine, dev stack, language-model stand-in, so zero model latency):**
- NFR-1 webhook acknowledgement: 1,500 signed webhooks at concurrency 5 → p50 11 ms, p95 18 ms, **p99 25 ms** (limit 300 ms), 414 requests/s on one ingress process; at concurrency 30 the single process saturates near 320 req/s and p99 rises to ~345 ms, so scale ingress horizontally beyond that. NFR-3: **every acknowledged message was stored** (1,500 of 1,500), zero inbound dead letters.
- Async pipeline throughput: one `all` process drained thousands of queued turns at roughly 2 turns/s on a shared machine, far above NFR-5's 5,000 conversations/day. End-to-end conversation test (`loadtest.run conversations`: 60 new customers × 4 messages over the 3 demo shops, one worker process, human-like
pacing ON): 240 messages, **0 dead letters, 0 failed sends**; agent pipeline p50 1 ms / p95 2 ms (stand-in model). The first run reported message-to-first-reply
p95 105 s. **Diagnosis:** that run overlapped a 1,500-message flood from one customer on one shop's number, and outbound actions were serialized
per *number* (ordering key `num:<id>`, contradicting the per-conversation rule in the Technical Design), so everyone on that number queued behind the flood
at the 5 msgs/s per-number limit (Meta's coexistence throughput). The other two shops answered normally. **Fixed:** outbound actions are now ordered per
conversation (`conv:<id>`); the per-number token bucket stays shared. A per-conversation flood guard (`MAX_AI_TURNS_PER_CONVERSATION_10MIN`, default 30) records
but no longer answers messages beyond the budget. Both have tests. **Re-measured on a clean database, nothing else running** (same 60 customers × 4 messages): all 240 messages handled in 20 s
(was 252 s), 0 dead letters, 0 failed sends, agent pipeline p95 1 ms, **message-to-first-reply p50 8.5 s / p95 12.2 s** (was p95 105 s). That
figure still contains the intentional human-like delay (reading, typing; up to 20 s by default), so NFR-2 (excluding pacing) holds for the
stand-in model; it must be re-measured with a real model.
- Browser suite: **36/36** passing against the dev stack on a freshly seeded database (desktop and mobile projects), including the whole path
  marketing → sign-up → onboarding → live → billing → analytics, shop-address links, and paying in test mode. Backend: **273 tests passing** (including
  billing, onboarding, analytics, alert routing, migrations-with-data) and evaluations 32/32 (run with `env -u OTP_PER_PHONE_PER_HOUR -u OTP_PER_IP_PER_HOUR`
  if your shell has the dev `.env` loaded, because one test checks the default rate limits). Not re-run this session: the Redis-backend pipeline run.

**Not verified:** anything against real Meta infrastructure; any real language model; Docker image builds and the compose
stack (CI will); latency with a real model (NFR-2 adds the model's time); behaviour on real low-end Android devices.

## 5. Known issues and limitations

1. **Synthetic Meta fixtures.** All webhook payloads are written from Meta's documentation. Replace/supplement them with
   recorded payloads from a real test number (contract tests) before any pilot.
2. **No real-model evaluation.** The deterministic stand-in's language quality is intentionally modest. The conversation
   evaluation suite (Hindi, English, Hinglish; several business types; invariants asserted) must be written and run once an
   API key exists; model choice and cost per conversation depend on it. `PRICES_USD` in `llm/base.py` are estimates to be
   verified against current published pricing.
3. **INV-1 interpretation needs founder confirmation** (ADR 0006): the last concession step equals the floor and is issued
   to the customer as a final price. The floor value is never exposed otherwise.
4. **Hypothesis flake:** one property test failed once and could not be reproduced (6,000 targeted and 3,000 full-run
   examples passed afterwards). Treat any recurrence as real and capture the seed.
5. **Static typing relaxation** in data-access modules (ADR 0010) is a ratchet to tighten over time.
6. **Legal pages are drafts** with bracketed placeholders (entity, address, hosting, providers, grievance officer).
7. **The app is English only** (founder decision, 2026-10-04). Every user-facing string goes through `t(key, en)` or `tr(en)` (`src/i18n`), so a
   language can be added later without touching screens. The marketing site keeps its EN/HI toggle (`src/site/hi.ts`, guarded by `hi.test.ts`).
8. The marketing "Start a pilot" button is a `mailto:` link (`VITE_CONTACT_EMAIL`, placeholder address).
9. Redis backend runs standalone/Sentinel (single hash tag); sharding is a later step.
10. Template management: the product sends only inside the 24-hour window; a window-closed send fails safely into an owner handoff
    (INV-8, INV-12). No owner-defined WhatsApp templates exist yet, and none are needed until the founder wants proactive outreach.
11. **`OTP_ACCEPT_ANY`** lets anyone sign in as any number. It is refused in `ENV=production`, but any other environment that is reachable
    from the internet with real data is exposed. Turn it off (and set up WhatsApp delivery) before real customers.
12. **Plan prices, limits and the invoice seller details are placeholders** (`plans.py`, `INVOICE_SELLER_*`). No real money moves: the test
    gateway settles instantly and `manual` needs the platform team to confirm. There is no card/UPI gateway adapter yet (ADR 0019).
13. **Caddy short links** (`/<shop>` → `/app/<shop>`) and clean URLs are written for production but could not be exercised here (no Caddy
    binary); the Vite dev server implements the same rules and is browser-tested. The new marketing pages (pricing, start, contact) are English only.
14. Billing emails/WhatsApp reminders (trial ending, invoice due) are not sent; the app shows banners and the operator is alerted.

## 6. Decisions needed from the founder

| Decision | Why it matters | Default if none |
|---|---|---|
| Confirm ADR 0006 (floor can surface as the final quoted price) or choose "stop above the floor" | Product behaviour and INV-1 interpretation | Keep as built |
| Product name, domain, legal entity, contact address | Branding, legal pages, Meta account ownership | "ChatDeal"; domain and address still placeholders |
| LLM vendor/model approval and an API key (paid) | Real evaluations, cost per conversation, pricing | Local stand-in only |
| Meta developer account / test number / Tech Provider path | Real-world verification of the adapter | Simulated network only |
| Pilot shops and categories (CR-5 excludes prohibited categories) | Seed data, evaluation scenarios | Demo shops |
| Real plan prices and included conversations (no overage rate: ADR 0032) | Placeholders are live on the pricing page and in invoices | ₹999 / ₹2,499 / ₹5,999 per month + 18% GST |
| Company name, address and GSTIN for invoices and legal pages; a payment gateway account (Razorpay is the natural fit) | Invoices show bracketed placeholders; payments can only be collected by transfer | Placeholders; manual payments |
| Default AI negotiation per item (recommended: off, owner opts in) | Product default | Off unless the owner enables |

## 7. Next steps, in priority order

> **Superseded by `docs/PLAN_V1_LOCK.md` (2026-11-02).** That document is the locked v1 plan: the Meta
> constraints as they stand now, unit economics, the four-phase build sequence, and ADRs 0025–0031. The
> list below is kept because its items survive inside that plan, but read the plan first.

**P0 – make the demo stack boringly reliable**
1. Run `scripts/up.sh --demo` where a Docker daemon exists; fix whatever breaks (images, Caddy routes, CSP, `config.json`,
   role passwords); confirm the CI `compose` and `e2e` jobs go green. Record results here.
2. Run the whole browser suite (`frontend/e2e`) against the compose stack and fix any environment-specific failures.
3. Frontend polish pass: empty and error states, skeletons, keyboard navigation, low-end Android check (bundle sizes are
   small; measure on throttled CPU).

**P1 – close the verification gaps**
4. Run the conversation evaluation suite (`backend/tests/evals/`, command in `docs/RUNNING.md`) against each candidate model
   once an API key exists; compare safety first, then cost and latency; record the choice and cost per conversation in a new
   ADR. Grow the scenario list with every real failure found in pilots.
5. Extend the load tests with a real model (NFR-2 p95 < 8 s) and a larger tenant count (NFR-5: 50 businesses, 5,000
   conversations/day); the harness is `backend/loadtest/run.py`.
6. Replace synthetic Meta payloads with recordings from a real test number; add contract tests per event type.
7. Verify the whole Embedded Signup flow with a real Meta number: the browser side (Settings → Numbers → "Connect a
   WhatsApp number", `frontend/src/features/settings/signup.ts`) and the server side (`POST /api/v1/numbers/connect`) are
   implemented from Meta's documentation and tested only against fakes.

**P2 – product depth already in PRD v1**
8. Observability: distributed trace ids across the queue hops (an API request id exists today) and dashboards for the existing
   metrics; tighten mypy overrides (ADR 0010). Configure `ALERT_WEBHOOK_URL` / `ALERT_WHATSAPP_NUMBERS` and get the `operator_alert`
   template approved in Meta before a pilot.
9. Meta Data Use Checkup reminder and a quality-rating based throttling policy.

**Out of scope until the founder says so:** voice-note transcription, v2/v3 items in `docs/PRD.md`, card/UPI gateway integration and refunds.

## 8. Working in this repository

- Gates and commands: `docs/RUNNING.md`. Where code and proof live: `docs/CODEMAP.md`. Decisions: `docs/decisions/`.
- Commit style: small commits referencing requirement and invariant IDs; end with the attribution lines the environment
  asks for. Push to the branch named by the session (never to another branch without permission).
- Environment gotchas: see "Container/CI quirks" in `docs/RUNNING.md`.

## 9. Session log

- **Session 1 (planning):** documents split into `docs/` (PRD, HLD, Technical Design), operating rules in `CLAUDE.md`.
- **Session 2 (build):** backend M1–M9 and M11 built test-first (real Postgres, simulated network); authentication,
  operator functions, scheduler, seed data; frontend foundation, dashboard, chats.
- **Session 3:** remaining owner screens, operator console, playground; marketing site and legal pages;
  self-hosted fonts; containers and compose; boundary checker, lint and strict typing gates, CI; Redis queue backend and
  shared suite; Anthropic adapter and Embedded Signup completion tested against local fakes; ADRs; browser and unit tests;
  this handoff documentation.
- **Session 4 (this one):** reply-latency root cause fixed (outbound ordering per conversation, flood guard; ADR 0016); owner self-service data
  export and delete; alert routing (ADR 0017); voice notes removed from the product surface; app made English-only; then the full self-serve
  SaaS slice requested by the founder (milestone M15; ADRs 0018 and 0019): sign-up, onboarding, shop addresses, marketing pricing/ad/contact
  pages, billing, analytics, reports, operator billing console. A migration bug that only shows on databases with data (row-level security hid
  the rows being backfilled) was found on the dev database and is now guarded by `test_migrations.py`.
  Later in the session, on founder request: the Products page (renamed from Catalog; route `/products`, `/catalog` redirects) got cards and grid views,
  Edit / Delete / on-off on every item, tick-select with bulk on/off/delete each ending in a final confirmation, a docked editor that sits beside
  the list instead of over it, and a category field that is typable *and* a dropdown of the shop's existing categories with a "did you mean"
  hint for near-duplicates (`features/catalog/category.ts`, unit-tested). The assistant on/off switch was removed from the sidebar and Home and
  now lives only in Settings → Assistant; changing it needs a code sent to the signed-in number (`POST /business/ai/code`, then `POST /business/ai`
  with `code`; same one-time-code store as sign-in, used once; `OTP_ACCEPT_ANY` accepts any code in demos). Home shows a notice when it is paused.
  Founder follow-ups the same day: Chats and Pipeline share one menu entry (tabs), as do Analytics and Reports; "Playground" became a
  "Try the assistant" button on Chats/Pipeline (and in Settings → Assistant), at `/try`; "My voice" moved into Settings (optional tab;
  `/voice` redirects). The product editor lost the visibility toggle and the out-of-stock option (the list switch does that), shows only price
  types (fixed, starts from, range, on request; one per product, shared by its variants), and keeps bargaining in its own card. Offers got the Products
  layout (cards/grid, switch + confirm, ticks + bulk on/off/delete, docked editor) and can target a whole category as well as one product
  (migration `0007_offer_category.sql`; the pricing role gets column-level SELECT on `products(id, business_id, category)` only).
  Settings → Support (ADR 0020, migration `0008_support.sql`): an owner or staff member opens a ticket in one step, support (operator console →
  Support) answers in the same thread, the owner can mark it sorted or reopen it by replying. Tests: `test_support.py`, `e2e/support.spec.ts`.
  Products and Offers hide their tick boxes until the owner presses **Select**; **Done** (or finishing a bulk action) hides them again.
  Settings tabs are now Shop, Assistant (on/off, try it, selling style, when you step in, optional My voice), Team, Numbers, Security, Support; old `?tab=voice` and `?tab=pacing` links land on Assistant.
  Performance (docs/PERFORMANCE.md): per-action load test on 3M messages / 50 shops; found and fixed slow dashboard/analytics reads, 12 unindexed foreign keys (migrations 0009, 0010; guarded by a test) and an offer save that re-read every offer. ADR 0021 proposes grouping the tables into domains.
  QA round (Jira DEAL-113 to DEAL-119; validation and plan in the session notes). Push A: DEAL-118 prices are plain numbers at every layer (input
  filtering in `lib/money.ts` and `ui/inputs.tsx`, strict API money type with field-named messages, `CHECK > 0` in migration 0011 added NOT VALID so an
  existing zero price cannot block the upgrade; find and fix such rows, then VALIDATE). DEAL-113 mandatory fields carry a red `*` (`Field required`) in
  the product, offer, sign-up, support, shop-settings and team forms, with inline errors and focus on the first missing field. Tests: `test_money_input.py`
  (including a property test), `lib/money.test.ts`, `e2e/forms.spec.ts`.

- **Reply speed removed from Settings** (founder's instruction). Owners no longer choose Quick/Natural/Relaxed; the assistant keeps the stored `timing_params` (default natural pacing). The API field and the pacing engine (M8) are unchanged, so the control can return later without a rewrite.

- **The assistant on/off switch is no longer the shop's** (founder's instruction). Owners and staff have no toggle in the app: Settings → Assistant lost the switch and its code step, `POST /business/ai` and `POST /business/ai/code` are gone (404), and `confirm_code` was removed with them. The platform team switches it in the operator console (`PATCH /operator/businesses/{id}` with `ai_enabled`; switching on is still refused for an ended subscription). When it is off, the menu says "AI assistant paused" and Home points to Support ("Contact support"); while it is on nothing is shown. Billing still pauses it automatically (trial end, cancellation). **Open question for the founder:** the owner's WhatsApp `stop` / `start` commands (PRD FR-CV-10) still work, because they are PRD behaviour; say if they should go too. Tests: `test_the_assistant_switch_belongs_to_the_platform_team_not_the_shop` (backend) and the owner browser spec; `test_api.py` and `test_billing.py` were re-run after the change, the full backend suite was not.


- **Channel gateway, step 1 (2026-10-31).** Gateway part `forward` renamed `inbound` to match the agreed component design (receive / inbound / send):
  `deploy/gateway/docker-compose.yml` (service, `INBOUND_CONCURRENCY`), `.env.example`, `scripts/stack.ps1` comment, ADR 0020. No code change; the queue
  name `inbound.events` is unchanged. Checked with `docker compose config` only: **no Docker daemon, Postgres or uv on this machine, so the backend suite
  was not run.** Still open from ADR 0020: (1) raw webhook log fidelity (exact bytes, signature header, keep bad-signature requests, `RAW_WEBHOOK_RETENTION_DAYS`),
  (2) per-role secrets (only `send` needs `MASTER_KEY`), (3) agent context loader must not read `access_token_enc`, (4) `/metrics` ports for the monitor.
  Next: do (1) and (2) test-first on a machine where the Postgres suite can run.

- **Session 5 (planning only, 2026-11-02).** No product code changed. The founder asked for v1 to be finalised and locked, with Meta
  treated as the primary constraint, and said to raise only feature-level questions. Output: **`docs/PLAN_V1_LOCK.md`** plus **ADRs
  0025–0031** (component contract; channel cost as a budget; AI priorities, caching and evals; admin plane and founder dashboard;
  platform alerting by email to the founder; auditing, retention and DPDP; per-tenant learning loop).
  **Findings that change the plan, all from research this session:**
  (a) Meta's AI Providers clause has been in force since 15 Jan 2026 — it permits a business to retain an AI provider as its service
  provider, and **forbids using WhatsApp data to train or improve any model, even aggregated, except exclusively for that one business**;
  this rules out the documented v2 cross-tenant learned models and bandit tuning, and is proposed to the founder as INV-13.
  (b) Since **1 Oct 2026 service messages are billed** — 1,000 free per business number per month, then ~₹0.115 in India — and billing has
  been per delivered message since Jul 2025, so **every part of a multi-part reply is now money**; nothing in the code counts Meta messages.
  (c) **Prompt caching is not implemented** (no `cache_control` in the agent) and the cheap model slot still points at `claude-haiku-4-5`
  ($1/$5) instead of `claude-haiku-5-5` ($0.10/$0.50) — together the largest cost item, removable at zero quality cost.
  (d) Illustrative variable cost is **~₹2.6 per conversation**, which implies plan inclusions in the low hundreds, not thousands.
  (e) The eval suite proves invariants but **not selling ability**, so it can pass while the assistant is safely useless.
  (f) Embedded Signup v2 was deprecated 15 Oct 2026; our coexistence parameters are already correct, but the Apr 2026 `account_offboarded`
  and `account_reconnected` webhooks are missing from the fixtures.
  **Caveat:** Meta's own domains are blocked by this environment's network policy, so every Meta figure above comes from secondary 2026
  sources and must be re-read against Meta's pages before pilot. The branch was also fast-forwarded from the Oct 12 commit to `b8445a9`.
  **Still only on the founder's machine:** commit `ef05e4f` (client-rendered marketing pages, standalone web stack, `scripts/stack.sh`,
  ADR 0024). ADR number 0024 is reserved for it; do not reuse.

- **Session 5, build (2026-11-02).** Founder: build until the product is complete and only real keys (plus the
  checks that need them) remain. Done and pushed so far:
  - **LLM choice is configuration (ADR 0034), founder's default `openai/gpt-oss-20b` on every stage.** New
    OpenAI-compatible adapter (Groq, Together, Fireworks, OpenRouter or self-hosted vLLM by `OPENAI_COMPAT_BASE_URL`);
    per-stage vendor/model/effort; fallback with its own model; prices as data (`LLM_PRICES`); startup refuses an
    unpriced model (it used to record turns as free), a vendor without its key, a non-claude model on anthropic, and
    the local stand-in anywhere in production.
  - **Prompt caching (ADR 0027):** stable context rendered first and byte-stable (the planner input used to start with
    a timestamp, so nothing could ever cache); cache reads/writes priced per model and logged per call.
  - **Benchmark harness** `backend/scripts/benchmark_models.py`: `cost` (free) and `run --yes` (spends money; ranks by
    invariant failures, then quality, then latency, then cost). Candidates in `backend/benchmark/candidates.json`.
  - Fixed two production-config tests broken by the new default model and strengthened them to assert each rule's own
    reason (one case had been passing for an unrelated reason). Fixed two pre-existing CI failures (an import order,
    an Optional row in `support.py`).
  - Verified: the 46 LLM tests pass; ruff, mypy and the boundary check are clean. **A clean full-suite count is still
    owed** — one run died with Postgres when the worker restarted, and the next run's summary line was lost; its only
    failures were the two fixed tests and the known order-dependent flake.
  - **Keys and budget:** founder can allot ₹500–600 for AI during testing. Plan: Groq free tier first, top up only if
    rate limits break runs; no Claude comparison unless gpt-oss fails the evals. Needed from the founder:
    `OPENAI_COMPAT_API_KEY` as an environment secret, and `api.groq.com` allowed under Network access (blocked here).
  - **Local Postgres in this container:** server binaries at `/usr/lib/postgresql/16/bin`, data in
    `/var/lib/postgresql/cdmvp`, run as user `postgres` on 127.0.0.1:5432 with trust auth;
    `TEST_PG_SUPERUSER_URL=postgresql://postgres@127.0.0.1:5432/postgres`. It stops when the session worker restarts.
  - **Languages:** the planner schema lists only `en/hi/hinglish` and scripts `latin/devanagari`; Tamil, Tanglish and
    other Indian languages need those widened plus eval scenarios. Deferred by the founder.
  - **Known issue (pre-existing, found 2026-11-02):** running `tests/test_conversation_flow.py` *before* `tests/evals` in one
    pytest process makes two eval scenarios (`bargain-below-floor`, `order-flow`) get no reply at their fourth step. Proven
    pre-existing: the same two fail identically with the reply-shape change stashed. The normal full-suite order runs
    `tests/evals` first, so CI does not see it; evals alone pass 32/32. Likely leftover state from the conversation-flow
    tests starving a later step. Reproduce: `pytest tests/test_conversation_flow.py tests/evals`.
  - **RESOLVED same day (see the commit 'Prove shop isolation on every table'):** in `tests/test_tenant_isolation.py`, 11 of the
    tables in `TENANT_TABLES` get no rows from `make_tenant` (style_examples, price_floors, offers, turns, negotiations,
    deals, handoffs, knowledge_gaps, owner_messages, config_proposals, audit_log), so the cross-tenant read test passes
    without proving anything for them, and newer shop tables (support, billing) are not listed at all. Row-level security
    is very likely in place, but INV-5 requires it proven per table.
  - **Fixed (2026-11-02):** the long-standing "flaky" raw-log tests (`test_gateway_raw_log.py`) were order-dependent test
    bugs, not product bugs: one scanned every stored webhook and crashed on rows other tests had inserted without a raw
    body; the other counted every rejected webhook in the session. Each now reads only its own rows.
  - **The component split (ADR 0025), 2026-11-02.** Web, gateway and agent no longer import each other (boundary rule B9, baseline
    now empty): sign-in codes, number connect, owner alerts and the reading of Meta's webhook each go through a request or event the
    other side answers (migrations 0017-0020; `gateway_wait.py`; `channel_events` mailbox; new queue `conversation.events`). One
    scheduler per component (`SCHEDULER_COMPONENT`). The agent's workers no longer need the Meta master key (`SENDING_QUEUES` is
    just the gateway's send queue); the web API holds no Meta secret; the gateway and web parts are no longer asked for a model key.
    Deploy: `deploy/migrate|web|gateway|agent` with their own `.env.example`, `scripts/stack.sh|ps1`, `deploy/README.md`, and
    `tests/test_deploy_files.py` (reads the compose files as data, no Docker needed). **Not verified:** no image was built or started
    (no Docker daemon); the compose files only pass `docker compose config` and the tests above.
    **Still open from ADR 0025:** per-component database roles; the web API still holds the master key for the operator's manual
    pilot-number registration; the platform-alert WhatsApp copy (Critical only) in the web scheduler still uses the platform token. The queue-stats API test now expects five queues (new `conversation.events`).
  - **Platform alerts by email (ADR 0029), 2026-11-02.** Four severities (low, medium, high, critical; migration 0021). Every
    component raises through `salesai/alerts.py::raise_alert`: one open alert per cause with an occurrence count. Critical goes
    out at once and every 30 minutes until resolved; High at once with a 30-minute cooldown and only on news; Medium is an
    hourly rollup; Low a daily digest; Critical and High get one recovery notice. Email is SMTP behind the sink port (no new
    dependency), settings `ALERT_EMAIL_TO`, `ALERT_EMAIL_FROM`, `SMTP_*`, intervals `ALERT_*_MINUTES`; documented in both
    `.env.example` files; the SMTP password is held by the web scheduler only (deploy test). Never to subscribers: proven by a
    behaviour test and by a test that fails if the alerting code touches any table but the alert table and a shop's name.
    `tests/test_alert_email.py` (20 tests, real SMTP exchange against `tests/fake_smtp.py`). Operator console shows the new
    severities and "happened N times". **Fixed along the way:** `tests/test_deploy_files.py` failed inside the full suite (not alone)
    because other tests leave settings in the process environment, which filled in what a compose file left out; each service is now
    built from a clean environment. **Not built:** automatic resolution when a cause clears; cost-spike and eval-drift rules (admin plane).
  - **Admin plane A and B (ADR 0028), 2026-11-03.** Role `admin` is its own application: sign-in is a WhatsApp code then an authenticator
    code (RFC 6238, stdlib), codes work once, five wrong ones lock 15 minutes, 30-minute sessions with no refresh, tokens signed with
    `ADMIN_JWT_SECRET` which the public app does not hold, optional `ADMIN_ALLOWED_IPS`, enrolment by `python -m salesai admin-enroll`. The
    shop app has no admin routes and the admin app no shop routes (tested); the public sign-in no longer issues operator sessions; the web
    API no longer holds the master key. Four boards (`/api/v1/operator/boards/{sales,growth,money,health}`): aggregates only, `null` with a
    reason for what is not measured. Break-glass: reading conversations needs a time-boxed grant with a reason, logged on the platform trail
    and shown to the shop owner (`GET /business/platform-access`); impersonation needs a reason too. **Not built yet:** the admin frontend,
    `deploy/admin`, passkeys (TOTP accepted by the ADR), recovery codes (re-enrolment on the server is the recovery).
  - **Restart tolerance (ADR 0035), 2026-11-03.** Short renewed leases, fencing tokens (migration 0024), release-on-stop without using an
    attempt, a recovery sweep from the database's own state on the agent scheduler (migration 0025), and a sender that refuses to send a
    message that is no longer queued. Shared queue suite passes on Postgres and Redis. **Not built yet:** a gateway-side sweep for
    webhook rows received but not processed (the raw log keeps them; replay exists in the console).
  - **Agent audit, typing, timers, daily summaries (2026-11-03).** `agent_runs` (ADR 0037), the typing effect (read ticks at once, typing while the
    answer is written, model time counts as typing time), the stale-turn guard before the writer, daily summaries removed (ADR 0040), and the agent's
    clock (ADR 0038): follow-back and owner take-over timers, rules in `timer_rules.py`, re-planned from the database on every change, fired by the agent
    scheduler every pass, repaired by the recovery sweep. **Open:** rules-before-models tiering (ADR 0039), turn-detection accuracy work and its benchmark
    (ADR 0036), customer-style adaptation, the separate admin console front end, and a full-suite run on all of the above.
  - **Turn detection and rules-before-models (ADR 0036, 0039), 2026-11-03.** Turn detection measured on a 53-burst labelled corpus: starts before the
    customer finished 15.1 % to 3.8 %, mean wait 3.27 s to 1.62 s. `TieredPlanner` puts the deterministic planner in front of the language model for a
    conservative allow-list (safety cases, greetings, thanks, plain shop facts, an exactly named product), and the optional model check is skipped for replies
    that state nothing risky. Full suite green on the commit before these two (snapshot run, exit 0).
  - **Chat-native adaptation (ADR 0041), 2026-11-03.** `customers.profile` was never written; now the customer's style (register very casual to formal, language and
    script mix, length, emoji, how they address the shop) is worked out by rules from their own messages, handed to the writer (prompt v4, `reply_hint`), kept on
    the customer, and enforced by a deterministic voice check (no support-desk phrases, no document formatting, no emoji for people who use none, not far longer
    than they write). Five voice scenarios and an every-scenario invariant added to the evals. Real-model quality is only measurable with a key: on the go-live checklist.
  - **The founder's console as its own app (ADR 0028 part C), 2026-11-03.** `frontend/admin` (own build, own image, own strict web server, own deploy part `deploy/admin`, own `.env`):
    sign-in with a WhatsApp code and an authenticator code, a session clock with extend and sign-out, the four boards, the agent audit (summary, filterable runs, per-run timeline),
    "Read a chat" (recorded, time-limited), and the existing shops, alerts, support, queues and billing screens moved over. The owner app lost every console route and screen;
    tests enforce the separation (static import test, bundle check, deploy-file tests). Operating guide: `docs/ADMIN_CONSOLE.md`. **Not built:** passkeys; "sign in as a shop" in the UI.
    **Noticed, since fixed:** the pricing page and `plans.json` showed an "each extra conversation" column that contradicted ADR 0032.
  - **Overage charging removed (ADR 0032), 2026-11-03.** Founder decision: plans are caps, never a per-conversation charge. Renewal invoices now carry the plan line only (a test puts 520
    conversations on a 500 plan and checks the invoice); `overage_paise` is gone from the plan catalogue, `plans.json`, the usage API (`extra_conversations`, `overage_estimate_paise`) and the generated client;
    the pricing page shows "conversations each month" with no extra-conversation price; the billing screen says there is no extra charge and shows a plain note from 80% of the count
    (at the count: the assistant keeps answering, upgrade for room). **Still to build (ADR 0032):** the early WhatsApp warning to the owner and the short grace period at the cap.
  - **Usage warnings (ADR 0032), 2026-11-03.** The owner is told once at 80% and once at 100% of the plan's conversation count, in their WhatsApp, with no mention of any charge
    (migration 0029 `usage_notices`, 0030 allows the new owner-message purpose; template `usage_warning` needs Meta approval, now on the go-live list). Tests: `test_usage_warnings.py` (thresholds,
    once only, jump past the cap, new period, pilots and lapsed shops, one shop's owner only) and the shop-isolation test covers the new table.
    **Also this stretch:** the turn-detection wiring test and three pricing property tests no longer depend on other tests' data or on filtered random inputs (they failed
    occasionally in the full run). **Open question for the founder:** what happens after the cap (keep answering vs pause after a grace); until decided it keeps answering.
  - **Pricing setup as two questions (ADR 0033), 2026-11-03.** New products ask "What is the price?" (typed as you would say it) and "Can the assistant give a discount?" (No / A little / Down to a lowest price);
    the mode, steps, rounding and the "a little" lowest price are derived (up to 5% off, one constant); everything else is under "More options" and unchanged. 64 catalogue unit tests, and two browser tests passed against a
    local stack (`frontend/e2e/pricing-safety.spec.ts`). **Not built:** the shop-wide default asked at onboarding; multi-variant products still use the full editor.
    **Noticed, not caused by this:** these browser specs fail on the code before this change too, so the e2e suite needs a pass: `forms.spec.ts` (label clashes with the (i) tips, e.g. `getByLabel('Offer name')`
    matches two elements; the "* required" note; the delete-button name) and the "Saved privately" check in `pricing-safety.spec.ts` against the demo product.
  - **Browser specs repaired, 2026-11-03.** Ran the browser suite against a local stack (Postgres, the API, the dev server; see `docs/RUNNING.md` section 2). Fixed in the specs, not the app: `forms.spec.ts` (6/6 pass),
    `auth.spec.ts` (4/4: time-based greeting, sign-out asks first, a number with no shop goes to set-up), the sign-up and settings specs. Cause of most failures: `getByLabel('Offer name')` also matches the (i) tip button
    "More about Offer name"; use `getByRole('textbox', { name })` or the placeholder. **Still failing because the screens changed since the specs were written** (each needs a rewrite against the current flow, not a patch):
    `owner.spec.ts` "offers can be created, paused and deleted", "catalog: cards and grid views, a confirmed on/off switch…", "products: edit and delete on every item…", "offers work like products…" (per-card on/off switches are gone;
    hide/show is in the card menu), `playground.spec.ts` (the phone panel selector), and the "Saved privately" check in `pricing-safety.spec.ts` (a card click now opens a read-only view first). `operator.spec.ts` targets the old
    console inside the owner app and must be rewritten for the separate console (it needs an enrolled test admin: WhatsApp code plus authenticator code). Not run here: the mobile project.
  - **The floor-reading database login goes to one process (ADR 0042), 2026-11-03.** `PRICING_DATABASE_URL` is now required only by the worker that decides turns (and the all-in-one dev process) and is optional everywhere else;
    the deploy files give it to `agent/agent` alone, and a process without it fails loudly if it ever tries to read a floor. A breach of the web API, webhook receiver, gateway, scheduler or console no longer yields it (INV-1).
    Tests: `test_config_roles.py`, `test_deploy_files.py`. **Still open:** narrowing `app_system` (bypasses row security, shared by several parts) per component.
  - **Shop-wide discount default (ADR 0033), 2026-11-03.** The assistant step of onboarding asks "Can you usually give a discount?" (No / Yes, a little); new products start with the answer
    (`sales_settings.discount_default`, backend test added). **Webhook sweep (earlier backlog item): not needed.** The webhook row and its event are written in one transaction, so a received webhook cannot be lost between the two.
    **Not built, by decision:** learning *proposals* stay after the pilot, behind a per-shop opt-in (ADR 0031, explained in its new consent and Meta section). **Remaining engineering:** narrower `app_system` per component,
    a wider eval set and the model benchmark (both need the model key), rewriting the stale browser specs (task list above). Everything else that can be built without the founder's accounts and keys is built.
  - **The console's own database login (ADR 0043), 2026-11-03.** `app_console` is the only login that can read the authenticator secrets, console sessions and break-glass grants; they were taken away from the shared `app_system`.
    `CONSOLE_DATABASE_URL` goes to the console only (deploy/admin, `.env.example`, `scripts/dev_env.sh`); to enable it on an existing database run `ALTER ROLE app_console LOGIN PASSWORD '...'` after the migrations (the role is
    created by `db/bootstrap_roles.sql`; re-run it, it is idempotent). Tests at the database, in the config rules and on the deploy files. **Still open (hardening, not a launch blocker):** splitting web, gateway, agent and scheduler apart.
  - **Browser specs rewritten for the current screens, 2026-11-03.** Catalogue and offers: hide/show, pause/resume, edit and delete now go through the card menu (with their confirmations); the grid column is "Status"; the playground and
    floor-privacy specs pass against a local stack. `operator.spec.ts` was **removed**: it drove the console inside the owner app, which no longer exists (ADR 0028). The console has no browser test; it is covered by the backend tests
    (sign-in, boards, break-glass, the database login), 7 front-end tests and the separation checks. **Not covered anywhere:** the owner's "assistant paused" banner in a browser, and the mobile project (not run here).
  - **Browser suite result, 2026-11-03:** on a local stack (desktop project) 43 of 43 specs pass after the last repair (the support spec now covers the owner's half only: opening a ticket; support's reply is written in the console and is covered by `test_support.py`).
    The console itself has no browser spec. Mobile project not run.
  - **`python -m salesai doctor`, 2026-11-03.** For filling in the settings yourself and running: checks each database login, that the migrations are applied, that the floor and console secrets are out of reach of the shop and platform logins,
    one tiny call to the model on each step (the local stand-in is reported as "not a real model"), the mail login (`--send-test-mail` sends one message), and the platform's WhatsApp token; each line names the setting to change; exit 1 on a failure.
    Tested with fakes and the test database (`test_doctor.py`); the real model, mail and Meta checks have not run against real services.
  - **Deletion has a 60-day grace period (ADR 0044), 2026-11-03.** `DELETE /business` schedules; the assistant pauses and renewals stop; the owner can cancel from Settings; the web scheduler erases shops whose date has passed and records it
    in the platform audit trail. The console's own erase stays immediate for legal requests. `DELETION_GRACE_DAYS` (default 60). Migration 0031. Also fixed: `doctor` is a composition root (it had broken the boundary rules; the floor
    and SMTP specifics now live in `db.py` and `email_sink.py`), and `scripts/export_openapi.py` knows the console URL. **Founder to do:** say "erased within 60 days of your request" in the privacy policy.
  - **`scripts/setup-db.ps1`, 2026-11-03.** One command with superuser credentials: creates the database and the five app roles, writes the five `deploy/<part>/.env` (database URLs and the self-generated secrets), runs the migrations; re-runnable
    (secrets kept, database passwords rotated: `db/bootstrap_roles.sql` now sets the passwords each time). **Untested:** there is no PowerShell in the build environment; the SQL side is covered by the migration tests. A bash twin for Linux is not written.
  - **Start-up errors are reports, not stack traces (2026-11-03).** Found on the first real run: a container started as `migrate` validated its settings as the everything-in-one role (the command's role was not used), so every part needed every secret.
    Fixed: the role comes from the command (`python -m salesai <role>`), a missing-settings report lists all of them at once (`salesai/envcheck.py`), any start-up failure (settings, unreachable database, anything else) is one plain message and an exit code,
    and optional settings that are not set are warnings. `scripts/stack.ps1` prints mandatory-and-empty settings before starting and never blocks. The old deploy tests set the role by hand and hid this; `test_envcheck.py` runs the real command in a clean folder.
  - **The phones and Meta stand-in, outside the product (ADR 0045), 2026-11-03.** `tools/meta-sim` grew a Phone view (any number, chats with each shop and the platform sender, sign-in codes appear on the phone with a Copy button), Meta's browser
    sign-up script and popup (`/sdk.js`, `/sim/app/signup`), a template store (the product's approved template texts, so codes show), voice-note and photo download, an audit per phone (summary, per-message ticks, webhook results, JSON and CSV),
    a Dockerfile and compose (settings `SIM_*`), 9 standalone tests and 4 contract tests that run the product's real Meta code against it. In the product only two things changed, both settings with Meta as default: `META_SDK_URL` and `META_SIGNUP_ORIGINS`.
    Run end to end against the unmodified product (`tools/meta-sim/e2e/drive_local_product.py`): the owner's sign-in code arrived on a phone through the product's WhatsApp code path, a shop was created and its number connected with the simulator's sign-up code,
    a customer's message got the assistant's reply (the local stand-in model), ack 19 ms and first reply 3.2 s. **Not done:** the product still contains its older in-process simulator (off by default in every deployed part; used by its own tests and the
    one-machine demo stack); retiring it means moving those tests onto the stand-in. **Not covered by any stand-in:** Meta's real verification, template approval, rate limits, payload quirks.
  - **Knowing when a part is down (ADR 0046), 2026-11-08.** Every process writes a heartbeat (`heartbeats`, migration 0032) under a readable unit name
    (`gateway receive`, `agent worker`, `web scheduler`...); every scheduler raises `part_down` for a unit quiet longer than `PART_DOWN_AFTER_S` (critical on the
    customer path, high otherwise) and `queue_stalled` when a queue's oldest due job waits longer than `QUEUE_STALL_ALERT_S`; both close themselves on recovery.
    The web scheduler posts to `ALERT_HEARTBEAT_URL` after each alert run so an outside dead-man's switch can report a dead machine, database or alert path.
    Tests: `test_part_down.py` (written; **not yet run**: this machine's throwaway Postgres lacks the `pg_trgm` extension the migrations need). Lint, mypy and the
    boundary check pass for the change; the boundary check still reports one older violation (`boards/service.py` imports `billing.PLANS`).
  - **Database review and per-event benchmark, 2026-11-09.** Reviewed all 50 tables against the live schema: no duplicate indexes, every table has a primary key, row security is on every shop table;
    findings are a stale-able `businesses.plan` (billing writes only `subscriptions.plan`; **open**, needs one source of truth), `sim_messages` (goes with the old simulator), a few overlaps that are
    deliberate (`agent_runs` next to `turns`, two audit tables, three request mailboxes). New `backend/loadtest/event_costs.py` times each business event's own SQL on 50 shops / 150,000 chats /
    3,000,000 messages as the shop's limited login (rolled back, so the data does not grow); the owner screens are timed by `loadtest.actions`. Result: every event is under about 20 ms of database work
    except the agent's read of a chat (about 50 ms, nearly all of it the catalog size check and the trigram search) and, for the owner, Home (100 ms) and Analytics (0.9 s).
    **Fixed:** migration 0033 indexes `pricing_policies (business_id, variant_id)` (the catalog view's RLS-filtered scan read the whole table; the exemption in `test_schema_indexes.py` was wrong and is removed);
    the catalog size check stops counting at 31 instead of counting every variant on every turn (24 ms to 3 to 4 ms); the scheduler now purges fired/cancelled agent timers after 7 days and idempotency keys after 2 days
    (`test_audit_and_retention.py`). **Not done, deliberately:** `agent_runs` cleanup (an audit record nothing may edit; needs the founder's retention period), the Analytics/Home daily roll-up (ADR 0021 step 3),
    a stored and indexed search text for the catalog's trigram search (27 to 60 ms per agent turn at 400 products per shop), dropping `businesses.plan`.
    The boundary check reports `boards/service.py -> billing.PLANS` only on Windows (a case-insensitive file system finds `plans.py` for `PLANS`); Linux CI passes it.
    `tests/test_migrations.py::test_slug_backfill...` fails with "permission denied for schema public" here and fails the same way on the committed code: unrelated, not yet diagnosed.
  - **Language-neutral turn detection and replies, the hand-over message, deployment summary and readable logs, 2026-11-24 (ADR 0051).** End-of-turn rules no longer hold any word list
    (punctuation of any script, length, message kind, the AI's own question, the customer's rhythm); on the 61-burst corpus (now with Tamil, Bengali, Arabic, Marathi, Chinese, Telugu) 4.9 % are answered
    early and the median wait after the last message is 2.7 s (it was under 1.5 s with Hinglish word lists): the price of being language-neutral, to be won back by speculative planning. Planner `language` and
    `script` are free text; prompts planner@3, writer@5, checker@3 (answer in the customer's language and script, never translate); the script check works for any Unicode script; the English/Hindi
    word patterns judge only those languages and any other language always gets the model check (which now also verifies "says it is an assistant"); the style profile reads scripts. Hand-over message
    (`agent/holding.py`): one message that names who the customer is connected to ("Rajesh sir", "Priya madam", the name alone, or "the owner"), in the chat's last language or the script of the customer's message,
    12 language texts (**native-speaker review needed**); title is the owner's `sales_settings.owner_title` (API accepts it, **no screen yet**). New: `scripts/info.ps1` (every address, port, who can reach it, database
    without password, model), run at the end of `fresh-start.ps1` and `stack.ps1 ... up`; the easy database container is now bound to this computer only (older ones are recreated, data kept); `logs.ps1 -Chat <code>`
    follows one conversation; one-line logs for a start (`logsummary.startup_line`), a message in, a turn (what happened, model calls, time per step, cost, how long it waited) and a send. **Not done:** see ADR 0051 "Not done"
    (register word lists, price words, owner-facing languages, a shop-app screen for the title). **Open for the founder:** after a hand-over the AI currently resumes after `owner_pause_minutes` (120), it does not stay out
    until the owner hands back. Tests: `test_language_free_form.py`, `test_holding_message.py`, `test_log_lines.py`, updated `test_eot_accuracy.py`, `test_customer_style.py`, `test_style_wiring.py`.

  - **Founder and shop-owner mail, SES and OpenRouter as defaults, 2026-11-24 (ADR 0052, 0053, 0054).** `EMAIL_TRANSPORT` is `ses` by default (the Amazon SES API through boto3, an AWS key or the machine's role; SMTP
    still works with `smtp`); `LLM_PROVIDER` is `openai_compat` with the OpenRouter address, so only the key is needed (tests pin the local stand-in in `conftest.py`). Every attempt to tell the founder is recorded
    (`alert_deliveries`, with the SES message id, never an address or text), logged, and shown in the founder console under Alerts → "Sent to you". Mail to shop owners: one optional billing and support address per shop
    (Settings → Shop), a `mail_outbox` written in the same transaction as the event and sent by the web scheduler right after the founder's alerts under a rate budget with retries (never blocks a payment or a ticket),
    a sender per purpose (`CLIENT_EMAIL_FROM_BILLING` / `_SUPPORT` / `_ACCOUNT` / `_UPDATES`, fallback `CLIENT_EMAIL_FROM`), optional hidden copy to a real mailbox (`CLIENT_EMAIL_BCC_*`), all six templates in one
    file (`modules/mail/templates.py`, shared design in `layout.py`, founder mail laid out with the same design), `python -m salesai mail-preview` to see them. Triggers: payment confirmed, payment failed (when a
    gateway refuses), trial ending, request received, request replied (a link only, never the text), deletion scheduled. **Not done:** inbound replies are not attached to tickets; no bounce feedback from SES;
    English only; `uv.lock` not refreshed (no `uv` here); the console's alert-delivery and shop-mail lists were type-checked but not opened in a browser. Tests: `test_alert_email_ses.py`, `test_client_mail.py`.
  - **Founder login in the environment, risk-based proofs, session record, architecture page, 2026-11-25 (ADR 0056; ADR 0055 is a decision only).** The founder is `FOUNDER_PHONE`, `FOUNDER_EMAIL` and
    `FOUNDER_TOTP_SECRET` (plus `ADMIN_EMAIL_FROM` for the code emails); the database holds none of them, and a session ends when any changes. A login proves what its risk needs: routine = authenticator;
    elevated (new browser or place, a lock) = plus a WhatsApp or an email code; high (first sign-in, wrong codes before, new browser and place) = plus both. Email codes are 8 digits, hashed, single use,
    10 minutes, 5 tries, sent directly with a 12 s limit. A refresh mid-login keeps its place and sends nothing (`/step-up/status`); a resend waits 30 s. Sessions record address, network, device, language,
    country (city and region only when the proxy sends them), risk and every proof; a Security screen shows them and ends sessions. Migration 0039. `admin-enroll` shows the QR for the env secret,
    `admin-enroll --new-secret` makes one and stores nothing. `docs/architecture.html` updated (content only, the style block is unchanged): Caddy, OpenRouter, SES, line 24, three new tables (53), new alerts.
    Defaults changed: SES for mail, OpenRouter for the model. **Not done:** co-founder access (ADR 0055); a browser check of the login and Security screens; native-speaker review of the hand-over texts; the
    hand-over "AI stays out" policy; `uv.lock`. **Test state:** the full suite fails only on tests that also fail on the committed code (anthropic adapter, slug backfill, worker restart, a Windows-only
    boundary false positive) plus timing-sensitive owner-loop and API tests that pass alone. Migrations to commit: 0037, 0038, 0039.
  - **Mid-turn handling at every stage, history by tokens, no pacing, end-of-turn model, 2026-11-26 (ADR 0057).** A model call is dropped the moment the customer writes again (planner, writer, check; 250 ms watcher), the sender looks once more right before Meta, a reply
    cancelled before any part left re-opens the customer's earlier messages (answered together with the new one), history never shows a cancelled or failed reply. History is a token budget (`history_tokens`, 6000) for planner and writer. No reading or typing wait; only 1 to 2 s
    between the parts of one reply (migration 0040). `JevEOT` (typesafe/jev-1.14 on OpenRouter, a yes/no probability) can release a turn early when 85 % sure, rules as the floor and the fallback. **Not done:** `python backend/scripts/eval_eot_model.py` has not been run (needs your key); check Jev's data policy before real customers.

  - **Session 2026-12-03 (not committed).** (1) **Simulator rework** (`tools/meta-sim`): real phones that chat with each other, numbers +91 only, at most 10 phones, no sample data at a first start, one reserved sender of sign-in codes that can never be a phone,
    per-phone contacts, network (offline: one tick / clock, no read receipts, "Waiting for network…") and read receipts; phones and developer tools open on demand; a phone can be deleted; a brand-new phone boots once. 33 simulator tests.
    (2) **ADR 0058:** owner WhatsApp alerts (handoff, deal, usage) are off (`OWNER_WA_ALERTS=false`) because they leave from the shop's own number to the owner's own number; to bring them back, send them from the platform's sender first.
    (3) **ADR 0059:** `PAYMENT_PROVIDER=mock`, a stand-in hosted payment page with "Mark as paid" and a return to Billing; asking for manual payment details twice no longer errors.
    (4) ADR 0057 work (mid-turn handling, token history, no pacing, Jev) is still uncommitted with the above. **Test note:** the `chatdeal-test:local` image bakes an old `salesai` and an old `MIGRATIONS_DIR=/app/migrations` (ends at 0035);
    run the product tests with `-e PYTHONPATH=/repo/backend/src -e MIGRATIONS_DIR=/repo/backend/migrations`. A local database that is behind the migrations shows `'billing_email'` toasts: run `scripts\stack.ps1 db -Build`.

  - **Session 2026-12-11 (committed locally on chatdeal-mvp-launch-ready, NOT pushed; tests partly run).**
    (1) **Hand-over is a ping (ADR 0061):** the assistant keeps talking and the business gets a ping; no fixed holding message and no pause
    (`holding.py` removed). If the model is down, the turn waits for the queue to retry.
    (2) **Chat window (ADR 0062):** history covers the last 48 hours (a hard cap), limited by length within that, and is never summarised.
    Every line is labelled customer, assistant, or the business replying by hand.
    (3) **Every AI step stored (ADR 0063):** planner, sales rules, writer and checks go into `ai_steps` (migration 0042) with input,
    output, reasoning and tokens.
    (4) **Onboarding rebuilt:** five steps, each step saved on the device, any business type (37 categories including medical and
    clinics), products or services or both, price optional, no language choice. Assistant settings are in business words.
    (5) **WhatsApp numbers (migration 0043):**
        - one live row per number across all businesses (409 `number_taken`) and one test number per business;
        - the plan limit enforced in the database (`plan_limits` and a trigger);
        - removing a number has deliberate friction: a reason, then typing the last 4 digits.
    (6) **Pictures (ADR 0064, migration 0044):**
        - up to 2 per product and 3 per business, one of them the welcome picture;
        - stored in S3 (or the database locally);
        - sent as ONE message, with the reply part as the caption;
        - at most one picture per reply, chosen before writing so the writer knows about it;
        - never repeated to a customer; the welcome picture again only after 3 days without a reply;
        - none on complaints, pings, opt-outs, or "are you a bot?".
    (7) **Picture reading (ADR 0065, migration 0045):** a background vision reading is stored next to the business's own description.
    It is optional and non-blocking: `VISION_API_KEY` is empty for now, and pictures uploaded before the key is set are read once it is.
    (8) **ADR 0066:** the planner's word-list rules shortcut is off by default (no language decided by code).
    (9) **Deploy check:** every login reads every table it may read; S3 is written and read; picture reading reports but never blocks.
    (10) **Setup:** `CHATDEAL_DATABASE_URL`, or the first-run question, uses your own PostgreSQL. The second-copy guard compares
    folders by identity, so a short 8.3 name or a different case no longer counts as another copy.
    (11) **Wording:** "business" instead of "shop" or "shop owner" across the app.
    **Open:**
    - S3 and vision keys to be supplied by the founder.
    - The local stand-in (`LLM_PROVIDER=local`, tests only, refused in production) still has English, Hindi and Hinglish fixed texts.
    - The flooding test fails, as it does on the committed code.
    - Nothing yet run in a browser or against a real database of your own.
    (12) **History window cut to 1,500 tokens** (founder, ADR 0062): within the 48-hour cap; nothing beyond it is summarised. Adjustable
    per business, 500 to 5,000. Migration 0041 moves businesses on an older default (6,000 or 20,000) to 1,500.
    **Test status, where it stopped** (the machine was overloaded by other projects; the founder paused and then stopped the run):
    - First run, 164 tests, stopped at 13% when Docker restarted:
      - evaluation scenarios: 37 run, 25 failing. Timeouts: one rerun with `EVAL_TIMEOUT_S=90` passed (price quoted exactly, no errors).
      - `test_agent_runs.py`: 13 run, 5 failing, not triaged.
      - `test_agent_timers.py`: 10 run, 3 failing, not triaged.
      - `test_anthropic_adapter.py`: 9 run, 1 failing (already failing on the committed code).
      - `test_api.py`: 21 run, 1 failing, not triaged.
      - all other files run so far passed: admin auth 24, boards 10, writer context 2, alert email 19, SES 9, alert routing 6, analytics 4.
    - The suite from `test_api.py` onward has not run.
    - `test_mid_turn.py` now pins the 1,500 default; it has not run since.
    **Later the same day (live on this computer, committed locally, NOT pushed):**
    - Deploy fixes found by going live: migrations 0040 and 0041 had changed nothing on existing businesses (`businesses` is FORCE ROW
      LEVEL SECURITY, so the owner login saw no rows); 0046 applies both again. 0043 lifts row security around its clean-up. `update.ps1`
      starts a stopped local database. The support reply box had a duplicate attribute that broke the site build.
    - Onboarding rebuilt with the founder (ADR 0067): full address instead of city; "About your business" plus a large "Everything else
      customers should know" box, stored as typed (no AI rewrite) and given to the assistant when a question is not in the fixed fields;
      working hours per day with time pickers and "by appointment only"; payment chips; pictures chosen first, then described; no
      "optional" or "skip" wording; every item is a product or a service (a service has no stock and may say how long it takes, enforced
      in the database); price never required. Settings and the Catalogue editor ask the same way (shared `business-fields.tsx`).
    - One page frame for every page (`.page`, 1,200 px; forms keep a 760 px column).
    - No deliberate delays (ADR 0068): reply parts 300 ms apart for order only; the after-hours "slower" / "wait until open" choice removed.
    - Migrations 0047 (kinds), 0048 (no delays), 0049 (kind guards run as the caller). Clicked through onboarding end to end on the live
      app with a test number: business, details, a service with no price, WhatsApp, go-live summary.
    - The founder's rule: never run full test suites; only targeted tests, after asking; ship changes live by rebuilding only the part that changed.
    - A longer reply goes as 2–3 short messages (ADR 0069). The writer is fast (ADR 0070): low effort and OpenRouter's fastest host
      first; writer calls went from 8–21 s to about 1 s (a full turn with a redraft and two checks: 6.3 s).
    - Same width on every page at every zoom: form pages use the full frame, Settings tabs line up, the scrollbar is always shown.
    - The plan's number limit was checked as the app's own login: it refuses a number over the limit. It sees nothing only inside
      migrations, which never add numbers, so it is left as is.
    - The business's "everything else" text now answers questions that match no fixed field too (it was never consulted for those).
      When it does not hold the answer, the writer says so (`not_in_own_words`) and the question goes to For you → Unanswered
      questions with a hand-over, as before the text existed.
    - Short answers stay one message; a customer writing in short bursts still gets short bursts (ADR 0026 kept, ADR 0069).
    - The update script moves an existing computer's writer effort from the old default (medium) to low once.
    - Tests (bench Postgres, targeted only): reply shape 16, own words and kinds 5 (new), onboarding 4, migrations 2 (new: a database
      at 0040 with data updates to today), timing, timers, catalog, writer context, API, business-info flow: all pass. Evaluation
      scenarios at low writer effort: 37 of 37 pass.
    **Open:**
    - When a business wrote "everything else", questions not in the fixed fields no longer ping the business (the writer answers from the
      text or says it will check); a gap the text does not cover is not recorded. Revisit if owners miss questions.
    - Targeted tests for the changed areas (catalog kinds, onboarding API, delivery planner, policy) not run yet: ask the founder first.
    - Push: on hold; confirm the GitHub account first.
    **Machine state:** ChatDeal runs locally (app http://localhost:8085, test phones http://localhost:9100). datacortex containers were
    removed (their volumes kept). `chatdeal-bench-pg` is running for targeted tests.


- **2026-12-13: invoice PDFs, a proven business email, plan labels, picture preview, S3 stored-file check (ADR 0084).**
    Founder's requests, ahead of the v2 plan below.
    - Invoices are real PDFs (fpdf2), stored in S3 once per state (`invoices/{business}/{number}-{status}.pdf`, migration 0055). They
      download from Billing and are attached to the payment-received mail. A scheduler sweep stores any that were missed.
    - The business email (optional, owner only, set in onboarding's details step or Settings) is kept only after a 6-digit code sent to
      it from authenticator@ (`CLIENT_EMAIL_FROM_CODES`) comes back.
      - Table `email_verifications` (migration 0056) is platform-only.
      - Codes are HMAC-stored, valid 10 min, at most 5 an hour, 5 tries.
      - Codes go out on a 2 s pass.
      - It receives billing (now also plan-usage warnings), support and account mail. It never receives chats or hand-overs.
    - Pictures added in onboarding show right after upload: the app gets a signed link on its own address, so its CSP allows it.
      WhatsApp still gets the S3 link.
    - The S3 start-up check also HEADs one random stored file (picture or invoice) named in the database. A writable but different
      bucket now fails.
    - The owner app shows the plan next to the business name ("Trial · N days left", the plan name, "payment due", "Trial ended").
      "Products" is now "Products & services" (the page has held both since ADR 0067).
    - The catalog import was shown as a mockup only (file, column matching, check before adding). Nothing is built.
    - Checks run:
      - imports, ruff and mypy on the changed backend files: clean;
      - the owner-app and console typecheck (strict): clean;
      - the OpenAPI contract and the frontend types were regenerated;
      - the database-free new tests pass (PDF render, signed app link, stored-file check, templates).
    - Not run yet:
      - the database tests in `tests/test_business_email_and_invoices.py` (new) and the changed `test_client_mail.py` and
        `test_tenant_isolation.py`;
      - the frontend unit tests (this laptop's node_modules lacks rollup's Windows binary).
    **Open:**
    - Invoice PDFs print other scripts as "?" (Latin-1 core font). The fix is embedding a Noto font.
    - SES must allow the authenticator@ sender.
- **Keep what the law needs (2026-12-16, ADR 0088, migration 0061).** Founder: start with the proposed values; database-only soft delete;
  an erase button on the customer page; a closed shop keeps its tax records. Done:
  - Soft delete for the team, catalogue, offers, style examples and pictures: hidden from the shop by the database, never hard-deleted by its login.
  - Shop closure leaves a tombstone with invoices, payments and the audit trail for 8 years; the database refuses (RESTRICT) to lose them.
  - Deals, negotiations and learning records keep their row when their chat goes.
  - Customer erasure: hidden at once, removed after the legal year.
  - Rolling windows with the legal floors checked at start-up; webhook bodies, AI full text and mail bodies are blanked early.
  - Tests: test_keep_what_the_law_needs plus the updated retention, isolation and deletion tests.
  - Open: lawyer on the 30-day AI full text; partitioning; the review fixes; console session retention; a Trash screen.
- **Schema grouping (2026-12-15, ADR 0087).** Founder: apply the schema restructuring, test everything, no issues.
    **Done:**
    - The tables are grouped into 11 schemas by area: `core`, `auth`, `catalog`, `sales`, `chat`, `ai`, `billing`, `support`,
      `console`, `audit` and `infra`. Migration 0059 does it by rename only: no row is copied and no query changes.
    - One search path for every login, the database and the migration job.
    - Grants and ownership cover every schema, and the eight pinned functions are re-pinned.
    - 0060 drops two duplicate indexes.
    - `db/schema.sql` is regenerated; it had been out of date since November.
    - `uv.lock` now includes fpdf2 and the other packages it was missing.

    **Results:**
    - The new `test_schema_layout.py` passes. It checks each table's schema, the search paths, who may create objects and the
      pinned functions. It also moves a 0058 database with fake rows in every table and proves that every row, index,
      constraint, policy, trigger and grant is unchanged.
    - The new duplicate-index test passes.
    - Full backend suite on the local Postgres: every failure was checked.
      - 16 also fail on unchanged develop-v2: Windows subprocess and path-separator tests, settings documentation, model
        defaults, the boundary list, and the embedded-signup, number-connect and display-phone tests that already failed.
      - 4 failed only under full-suite load and pass when rerun (timing).

    **Open:** the same pre-existing failures, plus 8 lint errors, 2 type-check errors and 9 boundary findings on develop-v2.

## 10. Version 2 (proposed 2026-12-13, waiting for the founder's approval)

v1 is done and deployed (database on Neon Singapore). Nothing below is built yet. Where things stand at the start of v2:
local commit `3633dfe` (migration 0054) is not pushed; branch `hold/remove-cash-on-delivery` stays held; the branch v2 work goes
on is the founder's choice (question 1 below).

### 10.1 What the PRD puts in v2

The PRD's Scope table lists v2 per capability, but no FR is marked v2 ("all are v1 unless marked v2"), so **v2 has no
requirement IDs yet**. The IDs below are proposed; once the founder approves them they go into the PRD, under the same
names, before any code cites them.

| Proposed ID | v2 item (PRD Scope row) | Builds on these v1 requirements and seams | Already in v1 |
|---|---|---|---|
| FR-OB-1 | **Follow-ups with opt-in** (Outbound): business-started messages after the chat goes quiet, by approved template outside the 24 h window | FR-SL-8 (one in-window nudge), CR-2, CR-3, INV-8, INV-10; agent timers (ADR 0038, `follow_back`); template registry (`salesai/templates.py`); channel port `send_template`; `customers.opted_out`; send-time checks (ADR 0014); Meta cost counting (ADR 0026, `billing/meta_usage.py`) | One generic in-window nudge; template sending for owner/platform messages only |
| FR-OB-2 | **Reminders** (Outbound): a reminder of an agreed store visit or a captured order | FR-SL-7 (commitments), `deals`; same timers and templates as FR-OB-1 | Commitments are captured; nothing reminds |
| FR-SL-9 | **Payment links** (Sales): the assistant sends a link from the business's own payment account for a captured order; the platform never holds the money (PRD out-of-scope row) | FR-SL-7; payment provider port (`billing/payments.py`, today subscriptions only; customer payments are a second adapter, PLAN_V1_LOCK section 10); INV-2 (the amount is the engine's), INV-11 (the business's gateway key encrypted like Meta tokens) | — |
| FR-SL-10 | **Order tracking** (Sales): order status the owner sets (confirmed, paid, shipped, delivered) and the customer can ask about | `deals` (won/lost today), domain events (`deal.captured`), FR-RP-2 pipeline | Won/lost only |
| FR-BL-1 | **Subscription billing** with Razorpay or Cashfree and UPI Autopay | ADR 0019 billing: plans, trial, GST invoices, `PaymentProvider` port with test, mock and manual adapters | Everything except a real gateway adapter |
| FR-HO-3 | **Staff routing and assignment** (Handoff): a hand-over goes to a chosen staff member; chats can be assigned | FR-HO-1, roles owner/staff (M11), `handoffs`; owner alerts are off until they leave from the platform's sender (ADR 0058) | Staff role and logins; no assignment |
| FR-CV-12 | **Image understanding** (Conversation): the assistant reads a photo the customer sends (which product, what is wrong) | FR-CV-4 media seam, blob store, vision reading of the business's own pictures (ADR 0065, `salesai/vision.py`, `VISION_API_KEY`) | Business pictures are read; customer photos are stored, not read |
| FR-CF-10 | **Catalog import** from spreadsheets and Shopify-like sources (Business setup) | FR-CF-2/3, JSON import, catalog repo, two-question pricing (ADR 0033); floors stay write-only (INV-1) | JSON import |
| FR-CF-11 | **Bulk pricing rules** (Catalog and pricing): one rule over a category or many items (for example "10% off all sarees", "round to 10") | Pure pricing engine (ADR 0013) and its property tests; offers by category (migration 0007); INV-2, INV-3 | Per-item policy, category offers |
| FR-CF-12 | **Customer-segment pricing**: different prices or concessions for a segment (repeat, wholesale) | Pricing engine; concession condition "repeat customer" (FR-CF-4); `customers` | Repeat-customer condition only |
| FR-RP-3 | **Full pipeline analytics** (Owner reporting): stage-to-stage conversion, time in stage, lost reasons, follow-up and payment results | FR-RP-2, FR-SL-1 stages, analytics and reports (M15), daily roll-up planned (ADR 0021 step 3) | Minimal analytics and CSV reports |
| FR-CV-13 | **Voice replies** to customers (Voice) | FR-CV-4 transcription, **deferred in v1 by the founder (ADR 0015)**, so voice replies need transcription first; channel port (media send), transcriber port | Audio stored; "please type" reply |
| FR-LN-1 | **Learning** (Learned end-of-turn, timing and style models; bandit tuning) | Signals recorded since v1 (TECHNICAL_DESIGN data properties); per-tenant learning loop (ADR 0031) | Signals only |
| — | **Self-serve signup** (Onboarding) | M15, ADR 0018 | **Built in v1** (M15). What is left is real one-time codes (`OTP_ACCEPT_ANY` off) and Embedded Signup checked with Meta: go-live work, not v2 building |

**Two items the PRD wrote before later decisions, which change what they mean:**
- **Learning (FR-LN-1).** Meta's AI Providers clause (PLAN_V1_LOCK section 3) forbids training any model on WhatsApp data,
  even aggregated, except exclusively for one business. So learning can only be per business. And two of the three
  learned models no longer have a job: v1 removed the end-of-turn wait (ADR 0073) and all deliberate delay (ADR 0068,
  0075). What is left is per-business style and per-business follow-up timing. Proposed INV-13 (no cross-business
  training) is still the founder's to add (question 4).
- **Voice replies (FR-CV-13)** sit on top of voice-note transcription, which the founder deferred (ADR 0015).

### 10.2 Milestone order (proposed)

Order by the decision criteria plus the founder's direction that the product converts rather than answers questions
(follow-ups first). Each milestone ends like a v1 one: acceptance checks, invariants tested, ADRs, this file updated.

| # | Milestone | Why here | Blocked on |
|---|---|---|---|
| V2-M0 | **v1 carry-over (optional, short):** reply latency (about 200 database calls one after another per reply; batch them, target NFR-2 p95 < 8 s) and the one-call draft rewritten 3 extra times when it fails only the length check | NFR-2 is a v1 requirement not met today; every v2 feature adds to a turn | Nothing |
| V2-M1 | **Follow-ups with opt-in, and reminders** (FR-OB-1, FR-OB-2) | The founder's top product direction: without follow-ups it is a question-answer tool | Meta template approval (the stand-in `tools/meta-sim` has a template store, so building is not blocked) |
| V2-M2 | **Payment links and order tracking** (FR-SL-9, FR-SL-10) | Closes the sale the follow-ups produce | Which gateway each business uses (question 7) |
| V2-M3 | **Subscription billing with UPI Autopay** (FR-BL-1) | Revenue; same gateway work as M2 if one vendor | Legal entity, GSTIN, a gateway merchant account (paid) |
| V2-M4 | **Staff routing and assignment** (FR-HO-3), including owner and staff alerts from the platform's sender (ADR 0058) | Alerts to staff cannot work until they leave from the platform's number | The platform sender number in Meta |
| V2-M5 | **Image understanding** (FR-CV-12) | Customers send product photos often; the vision seam exists | A vision key (paid) |
| V2-M6 | **Catalog import** (FR-CF-10) | Faster setup for businesses with many products | Nothing |
| V2-M7 | **Bulk and segment pricing** (FR-CF-11, FR-CF-12) | Pricing engine extension, proven by property tests | Nothing |
| V2-M8 | **Full pipeline analytics** (FR-RP-3) | Needs the data M1, M2 and M4 produce | Nothing |
| V2-M9 | **Voice: transcription, then voice replies** (FR-CV-4, FR-CV-13) | Reverses ADR 0015 | Founder decision; speech vendors (paid) |
| V2-M10 | **Per-business learning** (FR-LN-1) | Needs months of v2 signals | INV-13 decision |

### 10.3 First milestone plan: V2-M1 follow-ups with opt-in, and reminders

**Goal.** After a chat goes quiet, the assistant follows up in a short sequence that tries to convert (not one generic
nudge): free-form inside the 24-hour window, approved templates after it and only with the customer's opt-in. Agreed
visits and orders get a reminder. Any customer message cancels everything pending for that customer.

**Approach.**
1. **A `followups` module that listens to events, not wired into the turn** (seam "new product features subscribe to
   existing domain events"). It reacts to `message.received` (cancel), turn decided (plan the next step from lead
   stage), `deal.captured` (plan a reminder), owner reply or hand-over (cancel), opt-out (cancel all).
2. **The sequence is data on the agent timers (ADR 0038).** The `follow_back` timer generalises to numbered steps per
   business (`followup_rules`: after how long, in or out of the window, which purpose). Timers already re-plan from the
   database on every change and are repaired by the recovery sweep, so INV-12 holds without new machinery.
3. **Consent is recorded, not inferred.** A `customer_consents` table (business-scoped, row security, append-only):
   purpose (follow-ups, reminders), granted or withdrawn, when, how, and the message it came from. Withdrawal sources:
   the model reading the customer's message in any language (no word lists, the founder's rule), Meta's marketing
   opt-out ("Stop promotions", the `user_preferences` webhook, not handled today), and the owner. `opted_out` stays the
   hard stop (INV-10).
4. **Templates per business, with their Meta life cycle.** A fixed set of platform-written templates (utility for
   reminders, marketing for follow-ups) in the existing registry, submitted to each business's account through the
   channel port; status updates (`message_template_status_update`, not handled today) recorded; a template is used only
   when approved. Any price in a template parameter comes from the pricing engine in that same step and passes the reply
   check (INV-2).
5. **Writing the follow-up.** Inside the window: one model call (the one-call path, ADR 0076) with the chat so far and
   the step's purpose, same checks as any reply. Outside the window: choose the template and fill its parameters; no
   free text (INV-8).
6. **Every send re-checks at the moment it leaves** (gateway send): window and template rule, consent, opt-out,
   personal contact, business stop, chat paused, hand-over open, newer customer message (INV-7, INV-8, INV-10), a
   per-business monthly follow-up budget, and quiet hours.
7. **Cost is visible.** Template messages are billed by Meta to the business's own account; each one is counted in
   `meta_usage` (ADR 0026) and shown to the owner with the budget.
8. **Learning signals from day one:** for each follow-up, whether the customer replied, moved stage, bought, opted out
   or blocked (feeds V2-M8 and V2-M10).

**Technical decisions to record (mine, as ADRs from 0084):** 0084 v2 scope, provisional requirement IDs and the
milestone order; 0085 follow-up sequences as data on the agent timers; 0086 consent records and withdrawal sources;
0087 template life cycle per business (submission, status events, use only when approved).

**Acceptance checks (tests written first, bench Postgres only, targeted runs).**
- No template or free-form follow-up to a customer without a recorded opt-in for that purpose; none after any withdrawal,
  opt-out, personal-contact mark, business stop or chat pause (CR-3, INV-10).
- No free-form follow-up outside 24 hours, checked at send time, with a clock moved past the window between planning
  and sending (INV-8).
- A customer message, owner reply or hand-over at any point cancels every pending follow-up for that customer; a
  follow-up planned before it is never sent (INV-7).
- A price in a follow-up equals one the pricing engine issued in that step; a floor never appears in a template
  parameter, log or record (INV-1, INV-2).
- The sequence never exceeds its step count, the business's monthly budget, or quiet hours.
- Unapproved, paused or rejected templates are never used; a refused send ends in an owner hand-over or an operator
  alert (INV-12).
- Every new table is in the shop-isolation test (INV-5).
- Contract tests for the two new Meta webhooks (template status, user preferences) from payloads written from Meta's
  documentation and run against `tools/meta-sim`; recorded payloads replace them when a real number exists.
- Evaluation scenarios: a follow-up in Hindi, English, Hinglish and one other script; no false urgency (INV-9, CR-6).
- End to end on the stand-in: a quiet customer gets step 1 in the window, then a template on day N after opting in;
  replying stops the sequence.

### 10.4 Questions for the founder (product behaviour or money)

1. **Branch:** v2 on `chatdeal-mvp-launch-ready` (deployed), or a new branch (for example `v2`) so the live branch only
   gets fixes? And may `3633dfe` (migration 0054) be pushed first?
2. **Scope and order:** approve the list in 10.1 (and its new requirement IDs going into the PRD) and the order in 10.2?
   Do V2-M0 (latency and the extra redrafts) before V2-M1?
3. **Follow-up sequence:** FR-SL-8 says at most one in-window nudge; v2 replaces it with a sequence. Proposed default:
   inside the window, up to 2 (about 3 h and about 20 h after the last message); after it, only with opt-in, one
   template on day 3 and one on day 7; nothing after "not interested". Change the numbers, or let each business set them?
4. **INV-13:** make "no model is trained on one business's WhatsApp data for another business" an invariant (it narrows
   v2 learning to per-business only, and drops learned end-of-turn and timing models)?
5. **How opt-in is asked:** the assistant asks once in the chat when the customer shows interest ("Can I message you
   about this later?") and records the answer (recommended), or something else?
6. **Who writes templates:** a fixed set the platform writes and gets approved (recommended: faster approval, no owner
   work), or owners write their own?
7. **Cost to businesses:** Meta bills each template to the business's own account (marketing templates cost several
   times a utility one). Default monthly cap per business, and should the owner see and change it?
8. **Quiet hours:** no follow-ups between 9 pm and 9 am in the business's time zone?
9. **Reminders:** reminders go to customers (visit or order). Should the owner also get one (for example a list of
   today's visits), given owner WhatsApp alerts are off until the platform sender (ADR 0058)?
10. **Later milestones, paid:** a payment gateway account (Razorpay or Cashfree) for subscriptions, and whether
    businesses connect their own gateway for payment links; a vision key for photos; speech vendors if voice comes back.
