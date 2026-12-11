-- 0043 — a WhatsApp number is connected once, platform-wide. Meta lets a number belong to one account at a time, so two live rows for one
-- number are always a mistake (the same number connected twice, or by two businesses). Existing duplicates are kept for history but
-- marked disconnected (the oldest live row of each number stays), then a unique index makes a second live row impossible.
-- The table is FORCE ROW LEVEL SECURITY: the owner role sees no rows unless that is lifted for these statements (else the clean-up
-- silently changes nothing and the unique index fails on the duplicates).
ALTER TABLE whatsapp_numbers NO FORCE ROW LEVEL SECURITY;
WITH ranked AS (
  SELECT id, row_number() OVER (PARTITION BY display_phone ORDER BY created_at, id) AS n
    FROM whatsapp_numbers WHERE status <> 'disconnected')
UPDATE whatsapp_numbers w SET status = 'disconnected', status_reason = 'duplicate of an earlier connection', updated_at = now()
  FROM ranked r WHERE r.id = w.id AND r.n > 1;

CREATE UNIQUE INDEX whatsapp_numbers_one_live_per_phone ON whatsapp_numbers (display_phone) WHERE status <> 'disconnected';

-- One test (simulated) number per business, at most.
WITH ranked AS (
  SELECT id, row_number() OVER (PARTITION BY business_id ORDER BY created_at, id) AS n
    FROM whatsapp_numbers WHERE channel = 'simulator' AND status <> 'disconnected')
UPDATE whatsapp_numbers w SET status = 'disconnected', status_reason = 'only one test number per business', updated_at = now()
  FROM ranked r WHERE r.id = w.id AND r.n > 1;
ALTER TABLE whatsapp_numbers FORCE ROW LEVEL SECURITY;
CREATE UNIQUE INDEX whatsapp_numbers_one_test_number ON whatsapp_numbers (business_id) WHERE channel = 'simulator' AND status <> 'disconnected';

-- Each business's plan limit on live numbers, enforced by the database too (the API checks first and gives the friendly message).
-- plan_limits is written from the plan list in code (billing/plans.py) by the migration job on every deploy, so the two never differ.
-- A plan with no row, or a NULL limit, means no limit from the plan.
CREATE TABLE plan_limits (
  plan         text PRIMARY KEY,
  max_numbers  int CHECK (max_numbers IS NULL OR max_numbers >= 0),
  updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION whatsapp_numbers_plan_limit() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE cap int;
BEGIN
  IF NEW.status = 'disconnected' THEN RETURN NEW; END IF;
  SELECT pl.max_numbers INTO cap FROM subscriptions s JOIN plan_limits pl ON pl.plan = s.plan WHERE s.business_id = NEW.business_id;
  IF cap IS NOT NULL AND (SELECT count(*) FROM whatsapp_numbers
                           WHERE business_id = NEW.business_id AND status <> 'disconnected' AND id <> NEW.id) >= cap THEN
    RAISE EXCEPTION 'this plan allows at most % connected WhatsApp number(s)', cap USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER whatsapp_numbers_plan_limit BEFORE INSERT OR UPDATE OF status, business_id ON whatsapp_numbers
  FOR EACH ROW EXECUTE FUNCTION whatsapp_numbers_plan_limit();

-- A number the business removed: kept for history (chats, audit), hidden from the app, and free to be connected again later.
ALTER TABLE whatsapp_numbers ADD COLUMN removed_at timestamptz;
ALTER TABLE whatsapp_numbers ADD CONSTRAINT whatsapp_numbers_removed_is_disconnected CHECK (removed_at IS NULL OR status = 'disconnected');
