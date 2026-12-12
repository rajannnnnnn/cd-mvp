-- 0053 — no deliberate delay at all (founder, 12 Dec 2026, ADR 0075): the parts of one reply no longer wait 300 ms for each other.
-- Their order is kept by the send queue itself: one chat's sends run one at a time, in order, each after Meta accepted the one
-- before. `businesses` is FORCE ROW LEVEL SECURITY: lifted for this statement only (see 0046).
ALTER TABLE businesses NO FORCE ROW LEVEL SECURITY;
UPDATE businesses SET timing_params = timing_params || jsonb_build_object(
  'read_delay',         jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
  'typing_ms_per_char', jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
  'part_gap',           jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0));
ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
