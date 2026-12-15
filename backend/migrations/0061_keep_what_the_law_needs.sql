-- 0061 Nothing important is deleted by accident; the rest is deleted on a schedule (ADR 0088).
--
-- 1. Soft delete. "Delete" on the team, catalogue, offers, style examples and pictures keeps the row (deleted_at, deleted_by,
--    delete_reason) and hides it from the shop's logins with a restrictive policy. The shop's login loses DELETE on those tables:
--    it soft-deletes through soft_delete(), which runs as the schema owner because a row the shop's login cannot see is one it
--    cannot update either.
-- 2. A closed shop is a tombstone, not a hole. close_shop() ends access, destroys the shop's key and catalogue, and keeps the
--    business row (legal name, GSTIN, address) with its invoices, payments and audit trail; tax law needs them for 8 years, and
--    the database now refuses (RESTRICT) to delete a business that still has them. purge_closed_shop() removes the rest after that.
-- 3. Sales records outlive the chat they came from: deals, negotiations and learning records keep their row when the conversation,
--    customer or product they point to is removed by the rolling windows (ON DELETE SET NULL of that one column).
-- 4. A customer can be erased (DPDP): hidden at once, physically removed by the retention job after the legal year.

-- ---------------------------------------------------------------- 1. soft delete
ALTER TABLE business_users   ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by uuid, ADD COLUMN delete_reason text;
ALTER TABLE products         ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by uuid, ADD COLUMN delete_reason text;
ALTER TABLE product_variants ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by uuid, ADD COLUMN delete_reason text;
ALTER TABLE offers           ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by uuid, ADD COLUMN delete_reason text;
ALTER TABLE style_examples   ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by uuid, ADD COLUMN delete_reason text;
ALTER TABLE media_images     ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by uuid, ADD COLUMN delete_reason text;

-- the shop's logins never see a deleted row (screens, the AI's catalogue, pricing); the platform's logins bypass row security
CREATE POLICY hide_deleted ON business_users   AS RESTRICTIVE FOR SELECT TO app_user, app_pricing USING (deleted_at IS NULL);
CREATE POLICY hide_deleted ON products         AS RESTRICTIVE FOR SELECT TO app_user, app_pricing USING (deleted_at IS NULL);
CREATE POLICY hide_deleted ON product_variants AS RESTRICTIVE FOR SELECT TO app_user, app_pricing USING (deleted_at IS NULL);
CREATE POLICY hide_deleted ON offers           AS RESTRICTIVE FOR SELECT TO app_user, app_pricing USING (deleted_at IS NULL);
CREATE POLICY hide_deleted ON style_examples   AS RESTRICTIVE FOR SELECT TO app_user, app_pricing USING (deleted_at IS NULL);
CREATE POLICY hide_deleted ON media_images     AS RESTRICTIVE FOR SELECT TO app_user, app_pricing USING (deleted_at IS NULL);

-- a removed member can be added again; a deleted picture frees its welcome slot and its place in the picture limits
ALTER TABLE business_users DROP CONSTRAINT business_users_business_id_account_id_key;
CREATE UNIQUE INDEX business_users_one_live_membership ON business_users (business_id, account_id) WHERE deleted_at IS NULL;
DROP INDEX media_images_one_welcome;
CREATE UNIQUE INDEX media_images_one_welcome ON media_images (business_id) WHERE is_welcome AND deleted_at IS NULL;

CREATE OR REPLACE FUNCTION media_images_limits() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.deleted_at IS NOT NULL THEN
    RETURN NEW;                                   -- deleting never breaks a limit
  END IF;
  IF NEW.product_id IS NOT NULL THEN
    IF (SELECT count(*) FROM media_images WHERE business_id = NEW.business_id AND product_id = NEW.product_id AND id <> NEW.id
          AND deleted_at IS NULL) >= 2 THEN
      RAISE EXCEPTION 'a product can have at most 2 pictures' USING ERRCODE = 'check_violation';
    END IF;
  ELSIF (SELECT count(*) FROM media_images WHERE business_id = NEW.business_id AND product_id IS NULL AND id <> NEW.id
           AND deleted_at IS NULL) >= 3 THEN
    RAISE EXCEPTION 'a business can have at most 3 pictures of its own' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

CREATE FUNCTION soft_delete(p_table text, p_id uuid, p_actor uuid, p_reason text DEFAULT NULL) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE n int;
BEGIN
  IF current_business_id() IS NULL THEN RAISE EXCEPTION 'no tenant context'; END IF;
  IF p_table NOT IN ('business_users', 'products', 'product_variants', 'offers', 'style_examples', 'media_images') THEN
    RAISE EXCEPTION 'soft delete is not allowed on %', p_table;
  END IF;
  EXECUTE format('UPDATE %I SET deleted_at = now(), deleted_by = $1, delete_reason = $2
                   WHERE id = $3 AND business_id = current_business_id() AND deleted_at IS NULL', p_table)
    USING p_actor, p_reason, p_id;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n > 0 AND p_table = 'products' THEN          -- a product takes its variants, their offers and its pictures with it
    UPDATE offers SET deleted_at = now(), deleted_by = p_actor, delete_reason = 'product deleted'
     WHERE business_id = current_business_id() AND deleted_at IS NULL
       AND variant_id IN (SELECT id FROM product_variants WHERE product_id = p_id AND business_id = current_business_id());
    UPDATE product_variants SET deleted_at = now(), deleted_by = p_actor, delete_reason = 'product deleted'
     WHERE product_id = p_id AND business_id = current_business_id() AND deleted_at IS NULL;
    UPDATE media_images SET deleted_at = now(), deleted_by = p_actor, delete_reason = 'product deleted'
     WHERE product_id = p_id AND business_id = current_business_id() AND deleted_at IS NULL;
  END IF;
  RETURN n > 0;
END $$;

-- a removed member's row (their name, the link to their phone) goes after the people window; the function refuses a shorter one
CREATE FUNCTION purge_removed_members(p_days int) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE n int;
BEGIN
  IF current_business_id() IS NULL THEN RAISE EXCEPTION 'no tenant context'; END IF;
  IF p_days < 180 THEN RAISE EXCEPTION 'people are kept at least 180 days after they leave (IT Rules 2021, rule 3(1)(h))'; END IF;
  DELETE FROM business_users WHERE business_id = current_business_id() AND deleted_at < now() - make_interval(days => p_days);
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- ---------------------------------------------------------------- 3. sales records outlive their chat
ALTER TABLE deals ALTER COLUMN conversation_id DROP NOT NULL;
ALTER TABLE deals DROP CONSTRAINT deals_business_id_conversation_id_fkey,
  ADD CONSTRAINT deals_business_id_conversation_id_fkey FOREIGN KEY (business_id, conversation_id)
      REFERENCES conversations (business_id, id) ON DELETE SET NULL (conversation_id);
ALTER TABLE negotiations ALTER COLUMN conversation_id DROP NOT NULL, ALTER COLUMN variant_id DROP NOT NULL;
ALTER TABLE negotiations DROP CONSTRAINT negotiations_business_id_conversation_id_fkey,
  ADD CONSTRAINT negotiations_business_id_conversation_id_fkey FOREIGN KEY (business_id, conversation_id)
      REFERENCES conversations (business_id, id) ON DELETE SET NULL (conversation_id);
ALTER TABLE negotiations DROP CONSTRAINT negotiations_business_id_variant_id_fkey,
  ADD CONSTRAINT negotiations_business_id_variant_id_fkey FOREIGN KEY (business_id, variant_id)
      REFERENCES product_variants (business_id, id) ON DELETE SET NULL (variant_id);
ALTER TABLE learning_observations ALTER COLUMN conversation_id DROP NOT NULL, ALTER COLUMN customer_id DROP NOT NULL;
ALTER TABLE learning_observations DROP CONSTRAINT learning_observations_business_id_conversation_id_fkey,
  ADD CONSTRAINT learning_observations_business_id_conversation_id_fkey FOREIGN KEY (business_id, conversation_id)
      REFERENCES conversations (business_id, id) ON DELETE SET NULL (conversation_id);
ALTER TABLE learning_observations DROP CONSTRAINT learning_observations_business_id_customer_id_fkey,
  ADD CONSTRAINT learning_observations_business_id_customer_id_fkey FOREIGN KEY (business_id, customer_id)
      REFERENCES customers (business_id, id) ON DELETE SET NULL (customer_id);

-- ---------------------------------------------------------------- 4. customer erasure
ALTER TABLE customers ADD COLUMN erased_at timestamptz, ADD COLUMN erased_wa_id text;   -- the number, kept only for the legal year
COMMENT ON COLUMN customers.erased_wa_id IS 'The erased customer''s WhatsApp number, kept with the processing log until the retention job removes the customer.';

-- the rolling windows delete AI step records by age, shop by shop
CREATE INDEX ai_steps_business_time_idx ON ai_steps (business_id, created_at);

-- ---------------------------------------------------------------- 2. closed shops keep their tax records
ALTER TABLE businesses ADD COLUMN deleted_at timestamptz;   -- set when the shop is closed; the row stays as the tombstone
ALTER TABLE invoices DROP CONSTRAINT invoices_business_id_fkey,
  ADD CONSTRAINT invoices_business_id_fkey FOREIGN KEY (business_id) REFERENCES businesses (id) ON DELETE RESTRICT;
ALTER TABLE payments DROP CONSTRAINT payments_business_id_invoice_id_fkey,
  ADD CONSTRAINT payments_business_id_invoice_id_fkey FOREIGN KEY (business_id, invoice_id) REFERENCES invoices (business_id, id) ON DELETE RESTRICT;
ALTER TABLE subscriptions DROP CONSTRAINT subscriptions_business_id_fkey,
  ADD CONSTRAINT subscriptions_business_id_fkey FOREIGN KEY (business_id) REFERENCES businesses (id) ON DELETE RESTRICT;
ALTER TABLE usage_notices DROP CONSTRAINT usage_notices_business_id_fkey,
  ADD CONSTRAINT usage_notices_business_id_fkey FOREIGN KEY (business_id) REFERENCES businesses (id) ON DELETE RESTRICT;
ALTER TABLE audit_log DROP CONSTRAINT audit_log_business_id_fkey,
  ADD CONSTRAINT audit_log_business_id_fkey FOREIGN KEY (business_id) REFERENCES businesses (id) ON DELETE RESTRICT;

CREATE FUNCTION close_shop(p_business uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
  out jsonb := '{}';
  n int;
BEGIN
  PERFORM set_config('app.business_id', p_business::text, true);
  IF NOT EXISTS (SELECT 1 FROM businesses WHERE id = p_business) THEN RETURN NULL; END IF;
  IF EXISTS (SELECT 1 FROM businesses WHERE id = p_business AND deleted_at IS NOT NULL) THEN RETURN '{}'; END IF;   -- already closed
  -- access ends: sessions, the encryption key (every stored token becomes unreadable), the numbers, pending work
  DELETE FROM auth_sessions WHERE business_id = p_business;           GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('auth_sessions', n);
  DELETE FROM business_keys WHERE business_id = p_business;           GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('business_keys', n);
  UPDATE whatsapp_numbers SET status = 'disconnected', removed_at = coalesce(removed_at, now()), access_token_enc = NULL,
         phone_number_id = 'closed:' || id::text, status_reason = 'shop closed'
   WHERE business_id = p_business;                                    GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('whatsapp_numbers', n);
  DELETE FROM agent_timers WHERE business_id = p_business;            GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('agent_timers', n);
  DELETE FROM idempotency_keys WHERE business_id = p_business;        GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('idempotency_keys', n);
  DELETE FROM channel_events WHERE business_id = p_business;          GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('channel_events', n);
  DELETE FROM number_connect_requests WHERE business_id = p_business; GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('number_connect_requests', n);
  DELETE FROM email_verifications WHERE business_id = p_business;     GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('email_verifications', n);
  DELETE FROM deletion_requests WHERE business_id = p_business;
  -- the catalogue and the shop's own knowledge (no customer data; old deals keep their own copy of what was sold)
  DELETE FROM offers WHERE business_id = p_business;                  GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('offers', n);
  DELETE FROM media_images WHERE business_id = p_business;            GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('media_images', n);
  DELETE FROM products WHERE business_id = p_business;                GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('products', n);
  DELETE FROM style_examples WHERE business_id = p_business;          GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('style_examples', n);
  DELETE FROM knowledge_gaps WHERE business_id = p_business;          GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('knowledge_gaps', n);
  DELETE FROM config_proposals WHERE business_id = p_business;        GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('config_proposals', n);
  DELETE FROM learning_observations WHERE business_id = p_business;   GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('learning_observations', n);
  -- the team leaves (their rows go after the people window); deals keep what was sold and its value, not the customer's details
  UPDATE business_users SET deleted_at = coalesce(deleted_at, now()), delete_reason = coalesce(delete_reason, 'shop closed'),
         name = 'Former member', notify = false
   WHERE business_id = p_business;                                    GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('business_users', n);
  UPDATE deals SET details = '{}' WHERE business_id = p_business;     GET DIAGNOSTICS n = ROW_COUNT; out := out || jsonb_build_object('deals_redacted', n);
  UPDATE subscriptions SET status = 'canceled', cancel_at_period_end = true WHERE business_id = p_business;
  -- the tombstone: what the invoices need, nothing else
  UPDATE businesses SET status = 'churned', ai_enabled = false, deleted_at = now(),
         slug = 'closed-' || replace(id::text, '-', ''),
         profile = (SELECT coalesce(jsonb_object_agg(k, v), '{}') FROM jsonb_each(profile) AS e(k, v)
                     WHERE k IN ('legal_name', 'gstin', 'address', 'state', 'pan'))
   WHERE id = p_business;
  RETURN out;
END $$;

-- after the billing period the law sets, the tombstone and everything still under it goes; the function refuses a shorter one
CREATE FUNCTION purge_closed_shop(p_business uuid, p_days int) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER AS $$
BEGIN
  IF p_days < 2922 THEN RAISE EXCEPTION 'billing records are kept 8 years (Companies Act 2013, section 128(5))'; END IF;
  PERFORM set_config('app.business_id', p_business::text, true);
  IF NOT EXISTS (SELECT 1 FROM businesses WHERE id = p_business AND deleted_at < now() - make_interval(days => p_days)) THEN
    RETURN false;
  END IF;
  DELETE FROM payments WHERE business_id = p_business;
  DELETE FROM invoices WHERE business_id = p_business;
  DELETE FROM usage_notices WHERE business_id = p_business;
  DELETE FROM subscriptions WHERE business_id = p_business;
  DELETE FROM audit_log WHERE business_id = p_business;
  DELETE FROM businesses WHERE id = p_business;                       -- everything else of the shop follows by cascade
  RETURN true;
END $$;

ALTER FUNCTION soft_delete(text, uuid, uuid, text) SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION purge_removed_members(int) SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION close_shop(uuid) SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION purge_closed_shop(uuid, int) SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
ALTER FUNCTION media_images_limits() SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra;
REVOKE ALL ON FUNCTION soft_delete(text, uuid, uuid, text), purge_removed_members(int), close_shop(uuid), purge_closed_shop(uuid, int) FROM PUBLIC;

-- the rolling windows blank bulky copies before the record goes: these find the rows still holding them without reading the rest
CREATE INDEX webhook_events_untrimmed_idx ON webhook_events (received_at) WHERE raw_body IS NOT NULL OR payload IS NOT NULL;
CREATE INDEX ai_steps_untrimmed_idx ON ai_steps (business_id, created_at)
  WHERE prompt IS NOT NULL OR input IS NOT NULL OR output IS NOT NULL OR reasoning IS NOT NULL;
