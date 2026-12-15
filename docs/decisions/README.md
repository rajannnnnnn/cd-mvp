# Architecture decision records

One file per significant decision: context, options, decision, consequences, how to revisit. Decisions are
superseded by a new ADR, never rewritten. Status is `accepted` unless stated.

| # | Decision |
|---|---|
| [0001](0001-stack.md) | Backend and frontend stack |
| [0002](0002-modular-monolith-and-boundaries.md) | Modular monolith, process roles, CI-enforced boundaries |
| [0003](0003-tenancy-and-database-roles.md) | Tenant isolation by Postgres RLS, four database roles, floors in their own table |
| [0004](0004-queue.md) | Queue abstraction with Postgres and Redis backends |
| [0005](0005-events-and-outbox.md) | Versioned event envelope with a transactional outbox |
| [0006](0006-inv1-floor-prices-as-knowledge.md) | How INV-1 treats a floor that surfaces as an issued quote (**founder to confirm**) |
| [0007](0007-llm-pipeline-and-local-stand-in.md) | LLM pipeline, vendor interface, and the deterministic local stand-in |
| [0008](0008-number-centric-authentication.md) | Number-centric authentication |
| [0009](0009-channels-and-simulator.md) | Channel adapters and the signed-webhook simulator |
| [0010](0010-static-checks.md) | Lint, types and the boundary checker as CI gates |
| [0011](0011-frontend-and-hosting.md) | Client-side-rendered app plus static marketing site; static hosting |
| [0012](0012-deployment-shape.md) | Containers, compose, reverse proxy, demo vs production configuration |
| [0013](0013-pricing-engine.md) | Pure pricing engine and the concession schedule |
| [0014](0014-delivery-pacing.md) | Human-like delivery planner and send-time checks |
| [0015](0015-voice-notes-deferred.md) | Voice-note transcription deferred by the founder; the seam is kept |
| [0016](0016-per-conversation-ordering-and-flood-guard.md) | Outbound ordering per conversation; per-conversation AI turn budget |
| [0017](0017-alert-routing.md) | Alert routing to the platform team |
| [0018](0018-self-serve-signup-onboarding-slugs.md) | Self-serve sign-up, onboarding and shop addresses |
| [0019](0019-billing.md) | Billing: plans, trial, GST invoices, payment provider port |
| [0020](0020-support-tickets.md) | Support tickets from Settings; operators read ticket text |
| [0020](0020-channel-gateway.md) | Channel gateway: receive, inbound, send; Meta tokens reachable only by `send` |
| [0021](0021-table-domains-plan.md) | Grouping the tables into `platform` / `shop` / `convo` / `infra` schemas (step 1 locked for before pilot) |
| [0022](0022-loading-skeletons.md) | Loading skeletons |
| [0023](0023-support-pictures.md) | Pictures on support tickets |
| 0024 | **Reserved** — client-rendered marketing site; the file exists only on the founder's machine (commit `ef05e4f`, unpushed). Do not reuse this number. |
| [0025](0025-three-components-and-their-contract.md) | Three components (web, gateway, agent) plus a migration job, and the contract between them |
| [0026](0026-channel-cost-is-a-budget.md) | Meta per-message cost is counted and budgeted; reply parts are a per-tenant budget |
| [0027](0027-ai-priorities-caching-and-evals.md) | AI priorities: security, answer quality, latency, cost; prompt caching; evals measure selling too |
| [0028](0028-admin-plane-and-founder-dashboard.md) | Founder dashboard on its own origin and API role; aggregates by default, break-glass audited |
| [0029](0029-platform-alerting-to-the-founder.md) | Platform alerts by email to the founder only, with severity, grouping and cooldowns |
| [0030](0030-audit-retention-and-dpdp.md) | Append-only audit log, declared retention schedule, DPDP processor posture |
| [0031](0031-per-tenant-learning-loop.md) | Per-tenant learning loop: propose the narrowest scope, never assume; owner-authored sources only |
| [0032](0032-plan-packaging-by-conversations.md) | Plans sold by conversations included per month, with overage |
| [0033](0033-two-question-pricing-setup.md) | Pricing setup reduced to two questions; the rest derived, advanced fields kept |
| [0034](0034-llm-routing-is-configuration.md) | LLM vendor, model and effort per stage are configuration; gpt-oss-20b is the default |
| [0035](0035-restart-tolerance.md) | Restart tolerance: renewed short leases, fencing, release on stop, and a recovery sweep from the database's own state |
| [0036](0036-turn-detection-rules-first-and-measured.md) | Turn detection: rules first, measured on a labelled corpus and live, with a guard before the writer; a small model only for the unclear band |
| [0037](0037-agent-audit-trail.md) | The agent audit: one `agent_runs` row per AI run with trigger, routing, consolidated cost, tier, outcome and latency |
| [0038](0038-agent-timers.md) | Agent timers: durable follow-back and owner take-over checks, set and moved by every event |
| [0039](0039-tiered-intelligence.md) | Tiered intelligence: rules, then a small model, then the large model; the tier of every decision is recorded |
| [0040](0040-daily-summary-removed.md) | Daily summaries removed (founder decision; supersedes FR-RP-1) |
| [0041](0041-chat-native-adaptation.md) | The AI talks the way the customer talks: style by rules, told to the writer, enforced by a voice check |
| [0042](0042-floor-login-only-for-the-turn-worker.md) | The database login that can read price floors goes to the agent's turn worker only |
| [0045](0045-mocks-live-outside-the-product.md) | Stand-ins for outside services live outside the product and are wired by settings only |
| [0044](0044-deletion-has-a-grace-period.md) | Deleting a shop is scheduled: 60 days of grace, then the scheduler erases it |
| [0043](0043-console-database-login.md) | The founder console gets its own database login; admin sign-in secrets and sessions leave the shared platform role |
| [0047](0047-founder-sign-in.md) | Founder console sign-in: authenticator first, then a WhatsApp code from a new browser |
| [0048](0048-console-sessions-and-security-activity.md) | Console sessions and the security activity screen |
| [0049](0049-email-notifications-founder-and-client.md) | Email: one flow, founder at highest priority; mandatory client mail only (proposed) |
| [0050](0050-database-and-deployment-hardening.md) | Database and deployment hardening: least-privilege grants, per-login limits, owner login only for migrations, private ports |
| [0051](0051-language-neutral-turn-detection-and-replies.md) | Language-neutral turn detection and replies in the customer's language; the named hand-over message |
| [0052](0052-amazon-ses-api-for-founder-mail.md) | Amazon SES API as a second way to send founder alert mail (`EMAIL_TRANSPORT`) |
| [0053](0053-record-of-founder-alert-deliveries.md) | A record of every attempt to tell the founder, shown in the console ("Sent to you") |
| [0054](0054-mail-to-shop-owners.md) | Mail to shop owners: one component, a database outbox, a sender per purpose |
| [0055](0055-co-founder-access-by-email-with-expiry.md) | Co-founder console access by email, granted only by the founder, always with an expiry (proposed, not built) |
| [0056](0056-founder-identity-in-the-environment.md) | The founder's identity (phone, email, authenticator) lives in the environment; a login proves as much as its risk needs; every session is recorded |
| [0057](0057-mid-turn-handling-token-history-no-pacing-and-an-end-of-turn-model.md) | Mid-turn handling at every stage, history by token budget, no human pacing, a small model for the end of the customer's turn |
| [0058](0058-owner-whatsapp-alerts-paused-until-platform-sender.md) | Owner WhatsApp alerts are paused until they leave from the platform's own sender |
| [0059](0059-mock-payment-page.md) | A stand-in payment page (PAYMENT_PROVIDER=mock) |
| [0060](0060-deployment-is-done-when-real-calls-succeed.md) | A deployment is done only when real calls succeed (database, migrations, a real-prompt model call, Meta) |
| [0061](0061-a-handoff-is-a-ping-the-ai-keeps-talking.md) | A hand-over is a ping; the assistant keeps talking (no pause, no fixed message) |
| [0062](0062-chat-window-for-the-model.md) | The model gets up to 48 hours of the chat (hard cap), sized by length, labelled by who said what, never summarised |
| [0063](0063-every-ai-step-is-stored.md) | Every AI step (planner, sales rules, writer, checks) is stored with its input, output and reasoning |
| [0064](0064-pictures.md) | Pictures: 2 per product, 3 per business, one welcome picture; sent with the reply as one message, chosen before writing, never repeated |
| [0065](0065-picture-reading.md) | Every picture has the business's description plus an optional, non-blocking AI reading done in the background; welcome picture again after 3 days |
| [0066](0066-rules-shortcut-off-by-default.md) | The planner's word-list rules shortcut is off by default: the model reads every message in every language |
| [0067](0067-products-and-services.md) | Every item is a product or a service; the business describes itself in its own words, stored as typed |
| [0068](0068-no-deliberate-delays.md) | No deliberate delay in replies: parts 300 ms apart for order only, no after-hours slowing |
| [0069](0069-short-messages.md) | A longer reply goes as 2–3 short messages: the writer splits, and a long single part is cut at sentence ends |
| [0070](0070-fast-writer.md) | The writer thinks less (low effort) and OpenRouter serves it from the fastest host first |
| [0071](0071-one-settings-file-self-checking-containers.md) | One settings file, five keys asked together, build only for new code, containers check themselves before they start |
| [0072](0072-database-from-one-url.md) | The database, its logins and its tables from one URL, in the migration job |
| [0073](0073-no-wait-for-the-customer-to-finish.md) | No wait for the customer to finish: a turn starts the moment a message is filed (supersedes turn detection in 0036 and 0057) |
| [0074](0074-event-driven-hand-offs.md) | Event-driven hand-offs: Postgres LISTEN/NOTIFY wakes the relay, the workers and a running turn; a 0.5 s poll is only the backup |
| [0075](0075-no-gap-between-reply-parts.md) | Not a millisecond of deliberate delay: reply parts back to back, order kept by the send queue (supersedes the 300 ms gap of 0068) |
| [0076](0076-one-call-fast-path.md) | One model call per turn where safe (AGENT_CALLS=one): compose plans and drafts, prices as engine-filled placeholders; the writer when the draft does not fit |
| [0077](0077-every-part-has-its-own-https-door.md) | Every part has its own HTTPS door; the webhook comes in through the gateway's own Caddy |
| [0078](0078-one-env-file-per-part-lists-no-local-database.md) | deploy/.env is the one settings file (was all.env); each part's folder lists its own lines; notes on the same line, compose gets a cleaned copy; no local database container |
| [0079](0079-each-part-gets-only-its-own-settings.md) | Each part receives only the settings its compose file names (no env_file): fixes the INV-11 breach from ADR 0071 |
| [0080](0080-console-deploy-confirms-the-authenticator.md) | The console's deployment makes the authenticator secret, shows its QR code and is done only after the app's code is confirmed |
| [0081](0081-plain-compose-deploy-env-layout.md) | Plain docker compose from each folder with `--env-file ../.env`; deploy/.env in the template's layout without notes; no deploy/.env.compose |
| [0082](0082-mail-check-asks-each-part-for-what-it-sends.md) | The mail check asks each part for what it sends with: the web timers (alert addresses), the console (its sender and the founder); the shop API only queues mail and holds no SES key |
| [0083](0083-start-up-checks-are-pings.md) | Start-up checks are pings, all at the same time: one SELECT 1 per login, one S3 write, one SES call, one model call; separation once in the migration; no per-table reads |
| [0084](0084-business-email-invoice-pdfs-and-stored-file-check.md) | The business email is proven by a code from authenticator@ and gets every business mail but no chat mail; invoices are PDFs kept in S3 and attached to the receipt; the app shows pictures from its own address; the S3 check also finds a stored file |
| [0085](0085-two-console-admins.md) | One or two console admins (ADMIN_1_*, ADMIN_2_*), never more, enforced in settings and the database; sign-in by username and authenticator; every console action recorded as admin:<username> |
| [0086](0086-deleting-a-paying-business.md) | Deleting a business that makes money needs the other admin, or one admin and 24 hours; every delete needs the name, a reason and a fresh code |
| [0087](0087-tables-grouped-into-schemas.md) | The tables grouped into 11 schemas by area (core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra) by rename only; one search path for every login; two duplicate indexes dropped |
| [0088](0088-keep-what-the-law-needs.md) | Soft delete enforced by the database; a closed shop keeps its tax records 8 years (RESTRICT); customer erasure; rolling windows with legal floors checked at start-up |

**Numbering note.** Two ADRs share the number **0020** (`0020-support-tickets.md` and
`0020-channel-gateway.md`). Published files are not renumbered; both are listed above. **0024** is
reserved as noted. New ADRs continue from **0089**.
