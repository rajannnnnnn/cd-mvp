-- Re-applied after every migration run (idempotent). Least privilege per role.
-- Tenant tables are protected by RLS for app_user / app_pricing; app_system bypasses RLS by attribute.
-- The tables live in the schemas of ADR 0087 (salesai/dbschemas.py); every login may look into them, only app_owner may create there.
GRANT USAGE ON SCHEMA public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra TO app_user, app_pricing, app_system, app_console;

REVOKE ALL ON ALL TABLES IN SCHEMA public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra FROM app_user, app_pricing, app_system, app_console;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra FROM app_user, app_pricing, app_system, app_console;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra FROM app_user, app_pricing, app_system, app_console;

-- ---------------------------------------------------------------- app_user (tenant work)
GRANT SELECT, INSERT, UPDATE ON
  businesses, business_users, whatsapp_numbers, style_examples,
  products, product_variants, pricing_policies, offers,
  customers, conversations, turns, messages,
  negotiations, deals, handoffs, knowledge_gaps,
  owner_messages, config_proposals, idempotency_keys
TO app_user;
-- Deleting is narrower than editing (ADR 0050, 0088): only the tables the code really deletes from, and only through the shop's own role (RLS limits it to
-- that shop's rows). The team, catalogue, offers, style examples and pictures are never hard-deleted by the shop's login: it calls soft_delete(), which
-- keeps the row. The rest is removed by the rolling windows (conversations, customers, AI records, owner alerts) or with a closed shop by close_shop().
-- A new DELETE grant needs a reason here.
GRANT DELETE ON conversations, customers, messages, turns, owner_messages, idempotency_keys, agent_runs, ai_steps TO app_user;
GRANT UPDATE (prompt, input, output, reasoning) ON ai_steps TO app_user;   -- the rolling window blanks an AI step's full text before its record goes
GRANT EXECUTE ON FUNCTION soft_delete(text, uuid, uuid, text), purge_removed_members(int) TO app_user;
GRANT SELECT, INSERT ON audit_log TO app_user;            -- append-only from tenant code
GRANT SELECT ON accounts TO app_user;                      -- RLS limits it to the tenant's members
GRANT SELECT ON catalog_public TO app_user;
GRANT INSERT ON outbox TO app_user;                        -- never SELECT/UPDATE (event integrity)
GRANT USAGE ON SEQUENCE audit_log_id_seq, outbox_seq_seq TO app_user;
GRANT EXECUTE ON FUNCTION current_business_id(), set_price_floor(uuid, numeric),
  clear_price_floor(uuid), price_floor_is_set(uuid) TO app_user;
-- NOTE: no grant on price_floors for app_user (INV-1).

-- ---------------------------------------------------------------- app_pricing (pricing component only)
GRANT SELECT ON pricing_policies, price_floors, offers, product_variants TO app_pricing;
GRANT SELECT (id, business_id, category) ON products TO app_pricing;      -- only to match category offers; nothing else about a product

GRANT EXECUTE ON FUNCTION current_business_id() TO app_pricing;

-- ---------------------------------------------------------------- app_system (platform work, BYPASSRLS)
GRANT SELECT, INSERT, UPDATE ON
  accounts, otp_challenges, auth_sessions, business_keys, webhook_events, outbox, jobs,
  rate_buckets, operator_alerts, sim_messages, heartbeats, alert_deliveries, mail_outbox, email_verifications
TO app_system;
GRANT DELETE ON heartbeats TO app_system;   -- the rolling window forgets parts not seen for a week (ADR 0088)
GRANT DELETE ON accounts, otp_challenges, auth_sessions, webhook_events, outbox, jobs, rate_buckets, operator_alerts, sim_messages, alert_deliveries, mail_outbox, email_verifications TO app_system;   -- retention and the hard delete of a shop
GRANT SELECT ON schema_migrations TO app_system;           -- `doctor` reads which migrations are applied, without the schema owner's login
GRANT SELECT, INSERT, UPDATE ON businesses TO app_system;   -- onboarding; a shop is closed by close_shop() and removed only by purge_closed_shop() (ADR 0088)
GRANT EXECUTE ON FUNCTION close_shop(uuid), purge_closed_shop(uuid, int) TO app_system;
GRANT SELECT ON business_users, whatsapp_numbers, conversations, customers TO app_system;
GRANT UPDATE (status, quality_rating, status_reason) ON whatsapp_numbers TO app_system;
GRANT SELECT ON audit_log TO app_system;
-- operator console aggregates (counts only; no tenant content is returned by operator endpoints)
GRANT SELECT ON turns, messages, handoffs TO app_system;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra TO app_system;
GRANT EXECUTE ON FUNCTION current_business_id() TO app_system;

-- ---------------------------------------------------------------- billing (platform writes, tenants read their own rows)
GRANT SELECT ON subscriptions, invoices, payments TO app_user;
GRANT SELECT, INSERT, UPDATE ON subscriptions, invoices, payments TO app_system;       -- money records are never deleted by any login (tax records must be kept)
GRANT USAGE ON SEQUENCE invoice_number_seq TO app_system;

-- ---------------------------------------------------------------- support tickets (shop writes its own; support = app_system)
GRANT SELECT, INSERT, UPDATE ON support_tickets TO app_user;
GRANT SELECT, INSERT ON support_messages TO app_user;
GRANT USAGE ON SEQUENCE support_messages_id_seq TO app_user, app_system;
GRANT SELECT, INSERT, UPDATE ON support_tickets TO app_system;
GRANT SELECT, INSERT ON support_messages TO app_system;
GRANT SELECT, INSERT, DELETE ON support_attachments TO app_user;   -- DELETE for per-shop retention of resolved tickets (ADR 0030)
GRANT SELECT, INSERT ON learning_observations TO app_user;   -- never edited; kept while the shop is open, its customer link goes with the chat (ADR 0031, 0088)
GRANT SELECT ON support_attachments TO app_system;

-- ---------------------------------------------------------------- platform audit trail (0016, ADR 0030)
GRANT SELECT, INSERT ON platform_audit_log TO app_system;   -- append-only; the shop role has no access at all (ADR 0030)
GRANT SELECT, INSERT, UPDATE, DELETE ON otp_deliveries TO app_system;   -- the web side writes it, the gateway answers it (ADR 0025)
GRANT SELECT, INSERT, UPDATE ON number_connect_requests TO app_user;          -- the web side asks and may give up (ADR 0025)
GRANT SELECT, UPDATE, DELETE ON number_connect_requests TO app_system;        -- the gateway answers; retention clears
GRANT SELECT, INSERT, UPDATE ON channel_events TO app_user;     -- the gateway hands events over, the agent marks them handled (ADR 0025)
GRANT SELECT, DELETE ON channel_events TO app_system;           -- retention removes handled events

-- ---------------------------------------------------------------- admin plane (app_console only; ADR 0028, 0043)
-- The console's sign-in secrets, sessions and break-glass grants are readable by its own login and by no other part's.
GRANT SELECT, INSERT, UPDATE, DELETE ON admin_credentials, admin_sessions, admin_email_codes TO app_console;
GRANT USAGE ON SEQUENCE admin_email_codes_id_seq TO app_console;
GRANT SELECT, INSERT, UPDATE, DELETE ON admin_sign_in_failures, admin_blocked_networks TO app_console;   -- console sign-in guards (0063, ADR 0091)
GRANT USAGE ON SEQUENCE admin_sign_in_failures_id_seq, admin_blocked_networks_id_seq TO app_console;
GRANT SELECT, INSERT, UPDATE ON break_glass_grants TO app_console;
-- console requests to delete a paying business, approved by the other admin (0058, ADR 0086); no shop role has a grant
GRANT SELECT, INSERT, UPDATE ON business_deletion_approvals TO app_console;
-- the boards count deals and sum their value; the customer's order details never leave the shop's own role
GRANT SELECT (id, business_id, conversation_id, kind, value, status, created_at, closed_at) ON deals TO app_system;
-- the recovery sweep looks for work nobody is doing; it reads ids, states and ages, never message text
GRANT SELECT (id, business_id, business_user_id, direction, purpose, status, created_at) ON owner_messages TO app_system;
-- the agent audit (ADR 0037): the agent writes its own shop's runs; the platform reads them as aggregates and never edits them
GRANT SELECT, INSERT, UPDATE ON agent_runs TO app_user;
GRANT SELECT ON agent_runs TO app_system;
GRANT SELECT, INSERT ON ai_steps TO app_user;           -- every AI step, append-only (ADR 0063)
GRANT SELECT ON ai_steps TO app_system;
GRANT SELECT, INSERT, UPDATE ON media_images TO app_user;   -- pictures (ADR 0064); limits enforced by a trigger; removed by soft_delete() (ADR 0088)
GRANT SELECT ON media_images TO app_system;     -- the media link endpoint and the sender
-- the agent's clock (ADR 0038): the agent writes its own shop's timers; the platform's scan for due ones reads them, never edits
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_timers TO app_user;
GRANT SELECT ON agent_timers TO app_system;
-- usage notices (ADR 0032): the platform records them as the billing cycle runs; the shop can read what it was told
GRANT SELECT ON usage_notices TO app_user;
GRANT SELECT, INSERT ON usage_notices TO app_system;
-- scheduled deletion (0031): the platform records, reads and removes the request; the shop's own role has no access
GRANT SELECT, INSERT, DELETE ON deletion_requests TO app_system;
