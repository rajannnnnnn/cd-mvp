-- 0063 — the console sign-in by email, with network blocking (ADR 0091). Console-only tables: no shop or platform login can read them.
-- Every refused console sign-in attempt, from any email (known or not). Three from one network within 15 minutes block that network; five for one
-- admin within an hour ask that admin for all three codes and a growing wait; ten networks failing within an hour ask everyone for all three.
CREATE TABLE console.admin_sign_in_failures (
  id          bigserial PRIMARY KEY,
  network     text NOT NULL,                       -- /24 for IPv4, /48 for IPv6; 'unknown' when there was no usable address
  account_id  uuid REFERENCES core.accounts(id) ON DELETE CASCADE,   -- the admin it was for; NULL for an email that is no admin
  step        text NOT NULL,                       -- which codes were wrong, e.g. authenticator or whatsapp+email
  at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX admin_sign_in_failures_network_idx ON console.admin_sign_in_failures (network, at);
CREATE INDEX admin_sign_in_failures_account_idx ON console.admin_sign_in_failures (account_id, at);
CREATE INDEX admin_sign_in_failures_at_idx ON console.admin_sign_in_failures (at);

-- A network blocked from the console sign-in. Only the OTHER admin lifts it, in the console; with one admin it lifts after 24 hours (expires_at) or by
-- the server command. One active block per network.
CREATE TABLE console.admin_blocked_networks (
  id            bigserial PRIMARY KEY,
  network       text NOT NULL,
  admin_slot    smallint,                          -- the admin whose sign-in was being tried when it was blocked (NULL: an email that is no admin)
  reason        text NOT NULL,
  blocked_at    timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz,                       -- set only when one admin is configured
  unblocked_at  timestamptz,
  unblocked_by  text                               -- admin:<username>, 'expired' or 'server command'
);
CREATE UNIQUE INDEX admin_blocked_networks_one_active ON console.admin_blocked_networks (network) WHERE unblocked_at IS NULL;
