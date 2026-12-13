-- 0058 — deleting a business that makes money takes two people, or one person and a day (ADR 0086). A console request to delete a paying
-- business is recorded here instead of being carried out: the other admin approves or refuses it with their own fresh authenticator code; with only
-- one admin configured the same admin may confirm it after 24 hours. A request expires after 72 hours. The row outlives the business it names
-- (business_id becomes NULL, the name stays), like the platform audit trail. Platform-only: the console's own login, no shop role (INV-5 test PLATFORM_ONLY).
CREATE TABLE business_deletion_approvals (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id          uuid REFERENCES businesses (id) ON DELETE SET NULL,
  business_name        text NOT NULL,
  reason               text NOT NULL CHECK (char_length(btrim(reason)) >= 10),
  money                jsonb NOT NULL DEFAULT '{}',          -- why it counted as making money when asked: plan, status, paid in 90 days, open invoices
  asked_by             uuid NOT NULL,                         -- the admin's account (no foreign key: the record outlives any account change)
  asked_by_username    text NOT NULL,
  asked_at             timestamptz NOT NULL DEFAULT now(),
  expires_at           timestamptz NOT NULL,
  status               text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'approved', 'executed', 'refused', 'cancelled', 'expired')),
  decided_by           uuid,
  decided_by_username  text,
  decided_at           timestamptz,
  note                 text,
  executed_at          timestamptz,
  rows_deleted         jsonb,
  CHECK (expires_at > asked_at),
  CHECK (status = 'pending' OR decided_at IS NOT NULL),
  CHECK (status <> 'executed' OR executed_at IS NOT NULL),
  -- the asker never approves their own request, except alone (one admin configured) and after the 24-hour cooling-off; the console checks the
  -- number of admins, the database keeps the rule it can see
  CHECK (status NOT IN ('approved', 'executed') OR decided_by IS DISTINCT FROM asked_by OR decided_at >= asked_at + interval '24 hours')
);
-- one open request per business
CREATE UNIQUE INDEX business_deletion_approvals_open_idx ON business_deletion_approvals (business_id) WHERE status IN ('pending', 'approved');
CREATE INDEX business_deletion_approvals_recent_idx ON business_deletion_approvals (asked_at DESC);
