-- 0057 — the console has one or two admins, never more (ADR 0085). Who they are lives in the environment (ADMIN_1_*, ADMIN_2_*); the database keeps
-- each one's state row and refuses, on its own, to hold a third: a state row has a slot that is 1 or 2 and unique, and a trigger refuses a third
-- operator account. The username is kept on the state row so the database itself can say whose row it is.

-- Operator accounts with no state row are not console admins (ADR 0047 already gave them no access): they stop being operators.
UPDATE accounts SET platform_role = NULL
 WHERE platform_role = 'operator' AND id NOT IN (SELECT account_id FROM admin_credentials);

-- The founder's one state row becomes admin 1's (trusted browsers and the last sign-in are kept). Any other row is state only and is dropped; the
-- console recreates what the environment names on its next request.
DELETE FROM admin_credentials k WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.id = k.account_id AND a.platform_role = 'operator');
DELETE FROM admin_credentials WHERE account_id NOT IN (
  SELECT account_id FROM admin_credentials ORDER BY last_login_at DESC NULLS LAST, enrolled_at DESC LIMIT 1);
UPDATE accounts SET platform_role = NULL
 WHERE platform_role = 'operator' AND id NOT IN (SELECT account_id FROM admin_credentials);

ALTER TABLE admin_credentials
  ADD COLUMN slot     smallint,
  ADD COLUMN username text;
UPDATE admin_credentials SET slot = 1;
ALTER TABLE admin_credentials
  ALTER COLUMN slot SET NOT NULL,
  ADD CONSTRAINT admin_credentials_slot_check CHECK (slot IN (1, 2)),
  -- deferred, so the console can swap who is admin 1 and who is admin 2 inside one transaction
  ADD CONSTRAINT admin_credentials_slot_key UNIQUE (slot) DEFERRABLE INITIALLY DEFERRED,
  ADD CONSTRAINT admin_credentials_username_check CHECK (username IS NULL OR username ~ '^[a-z0-9._-]{3,32}$'),
  ADD CONSTRAINT admin_credentials_username_key UNIQUE (username) DEFERRABLE INITIALLY DEFERRED;

-- At most two operator accounts. The lock makes two transactions that promote at the same time take turns, so they cannot both see one.
CREATE OR REPLACE FUNCTION accounts_two_operators_at_most() RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path = public AS $$   -- invoker: the platform login that makes operators sees every account; as the owner, row security hid them all and the count was always 0
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('chatdeal-console-admins'));
  IF (SELECT count(*) FROM accounts WHERE platform_role = 'operator' AND id <> NEW.id) >= 2 THEN
    RAISE EXCEPTION 'at most two console admins (operator accounts) may exist (ADR 0085)' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER accounts_two_operators_at_most BEFORE INSERT OR UPDATE OF platform_role ON accounts
  FOR EACH ROW WHEN (NEW.platform_role = 'operator') EXECUTE FUNCTION accounts_two_operators_at_most();
