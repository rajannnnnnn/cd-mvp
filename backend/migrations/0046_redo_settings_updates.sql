-- 0046 — 0040 (no human pacing) and 0041 (1,500-token chat window) changed nothing on existing businesses: `businesses` is
-- FORCE ROW LEVEL SECURITY, so the migration login (the table owner) saw no rows and each UPDATE matched zero rows without an error.
-- Both are applied again here, with row security lifted for these statements only. Same values as 0040 and 0041.
ALTER TABLE businesses NO FORCE ROW LEVEL SECURITY;

UPDATE businesses SET timing_params = timing_params || jsonb_build_object(
  'read_delay',         jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
  'typing_ms_per_char', jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
  'part_gap',           jsonb_build_object('mu', 7.31, 'sigma', 0.25, 'min_ms', 1000, 'max_ms', 2000),
  'max_total_delay_ms', 8000);

UPDATE businesses SET conversation_settings = conversation_settings || '{"history_tokens": 1500}'::jsonb
 WHERE (conversation_settings->>'history_tokens') IN ('6000', '20000');

ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
