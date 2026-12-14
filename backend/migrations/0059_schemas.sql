-- 0059 — the tables grouped into schemas by area of the business (ADR 0087; tests/test_schema_layout.py lists them).
-- A rename only: ALTER ... SET SCHEMA keeps every row, index, constraint, row-level security policy, grant, trigger and owned sequence
-- exactly as they are; nothing is copied, rewritten or dropped, and it takes seconds whatever the size of the tables. Every login finds
-- the tables through its search path (set on the role by dbsetup / bootstrap_roles.sql, and by the migration job on its own connection),
-- so no query changes. The functions, the pg_trgm extension and schema_migrations stay in public.
-- Going back is the same statements the other way round (ALTER ... SET SCHEMA public), also without touching any data.

-- the schemas belong to the schema owner; no other login may create anything in them
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS auth;
CREATE SCHEMA IF NOT EXISTS catalog;
CREATE SCHEMA IF NOT EXISTS sales;
CREATE SCHEMA IF NOT EXISTS chat;
CREATE SCHEMA IF NOT EXISTS ai;
CREATE SCHEMA IF NOT EXISTS billing;
CREATE SCHEMA IF NOT EXISTS support;
CREATE SCHEMA IF NOT EXISTS console;
CREATE SCHEMA IF NOT EXISTS audit;
CREATE SCHEMA IF NOT EXISTS infra;
GRANT USAGE ON SCHEMA core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra TO app_user, app_pricing, app_system, app_console;

-- core
ALTER TABLE public.businesses SET SCHEMA core;
ALTER TABLE public.business_users SET SCHEMA core;
ALTER TABLE public.accounts SET SCHEMA core;
ALTER TABLE public.business_keys SET SCHEMA core;
ALTER TABLE public.whatsapp_numbers SET SCHEMA core;
ALTER TABLE public.number_connect_requests SET SCHEMA core;
ALTER TABLE public.deletion_requests SET SCHEMA core;
-- auth
ALTER TABLE public.otp_challenges SET SCHEMA auth;
ALTER TABLE public.otp_deliveries SET SCHEMA auth;
ALTER TABLE public.auth_sessions SET SCHEMA auth;
ALTER TABLE public.email_verifications SET SCHEMA auth;
-- catalog
ALTER TABLE public.products SET SCHEMA catalog;
ALTER TABLE public.product_variants SET SCHEMA catalog;
ALTER TABLE public.media_images SET SCHEMA catalog;
ALTER VIEW public.catalog_public SET SCHEMA catalog;
-- sales
ALTER TABLE public.pricing_policies SET SCHEMA sales;
ALTER TABLE public.price_floors SET SCHEMA sales;
ALTER TABLE public.offers SET SCHEMA sales;
ALTER TABLE public.negotiations SET SCHEMA sales;
ALTER TABLE public.deals SET SCHEMA sales;
-- chat
ALTER TABLE public.customers SET SCHEMA chat;
ALTER TABLE public.conversations SET SCHEMA chat;
ALTER TABLE public.messages SET SCHEMA chat;
ALTER TABLE public.owner_messages SET SCHEMA chat;
ALTER TABLE public.handoffs SET SCHEMA chat;
ALTER TABLE public.knowledge_gaps SET SCHEMA chat;
ALTER TABLE public.learning_observations SET SCHEMA chat;
ALTER TABLE public.config_proposals SET SCHEMA chat;
-- ai
ALTER TABLE public.turns SET SCHEMA ai;
ALTER TABLE public.agent_runs SET SCHEMA ai;
ALTER TABLE public.ai_steps SET SCHEMA ai;
ALTER TABLE public.agent_timers SET SCHEMA ai;
ALTER TABLE public.style_examples SET SCHEMA ai;
-- billing
ALTER TABLE public.subscriptions SET SCHEMA billing;
ALTER TABLE public.invoices SET SCHEMA billing;
ALTER TABLE public.payments SET SCHEMA billing;
ALTER TABLE public.usage_notices SET SCHEMA billing;
ALTER TABLE public.plan_limits SET SCHEMA billing;
-- support
ALTER TABLE public.support_tickets SET SCHEMA support;
ALTER TABLE public.support_messages SET SCHEMA support;
ALTER TABLE public.support_attachments SET SCHEMA support;
-- console
ALTER TABLE public.admin_credentials SET SCHEMA console;
ALTER TABLE public.admin_sessions SET SCHEMA console;
ALTER TABLE public.admin_email_codes SET SCHEMA console;
ALTER TABLE public.break_glass_grants SET SCHEMA console;
ALTER TABLE public.business_deletion_approvals SET SCHEMA console;
-- audit
ALTER TABLE public.audit_log SET SCHEMA audit;
ALTER TABLE public.platform_audit_log SET SCHEMA audit;
-- infra
ALTER TABLE public.webhook_events SET SCHEMA infra;
ALTER TABLE public.channel_events SET SCHEMA infra;
ALTER TABLE public.outbox SET SCHEMA infra;
ALTER TABLE public.jobs SET SCHEMA infra;
ALTER TABLE public.mail_outbox SET SCHEMA infra;
ALTER TABLE public.heartbeats SET SCHEMA infra;
ALTER TABLE public.rate_buckets SET SCHEMA infra;
ALTER TABLE public.idempotency_keys SET SCHEMA infra;
ALTER TABLE public.operator_alerts SET SCHEMA infra;
ALTER TABLE public.alert_deliveries SET SCHEMA infra;
ALTER TABLE public.sim_messages SET SCHEMA infra;
ALTER SEQUENCE public.invoice_number_seq SET SCHEMA billing;     -- the invoice numbers: not owned by a column, so it moves on its own

-- functions that pin their own search path (they read and write the tables above) now look in every schema
ALTER FUNCTION public.set_price_floor(uuid, numeric) SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION public.clear_price_floor(uuid) SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION public.price_floor_is_set(uuid) SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION public.whatsapp_numbers_plan_limit() SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION public.media_images_limits() SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION public.product_variants_kind_rules() SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION public.products_kind_switch() SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION public.accounts_two_operators_at_most() SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
