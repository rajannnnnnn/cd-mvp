-- The business email is proven before it is kept (ADR 0084): a code goes to the address (sender authenticator@, CLIENT_EMAIL_FROM_CODES)
-- and the address becomes businesses.billing_email only when the code comes back. The code is stored as an HMAC, never as typed.
-- Platform-only like mail_outbox: the web API writes it on the system login; no shop role has a grant (INV-5 test PLATFORM_ONLY).
CREATE TABLE email_verifications (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id  uuid NOT NULL REFERENCES businesses (id) ON DELETE CASCADE,
  email        text NOT NULL CHECK (email ~ '^[^@[:space:],;<>]+@[^@[:space:],;<>]+\.[^@[:space:],;<>]+$'),
  code_hash    text NOT NULL,
  attempts     integer NOT NULL DEFAULT 0,
  expires_at   timestamptz NOT NULL,
  used_at      timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX email_verifications_business_idx ON email_verifications (business_id, created_at DESC);

-- the code mail is its own purpose (sender CLIENT_EMAIL_FROM_CODES, sent on the 2 s pass); 0038 allowed only the four others
ALTER TABLE mail_outbox DROP CONSTRAINT mail_outbox_purpose_check;
ALTER TABLE mail_outbox ADD CONSTRAINT mail_outbox_purpose_check CHECK (purpose IN ('billing', 'support', 'account', 'updates', 'codes'));
