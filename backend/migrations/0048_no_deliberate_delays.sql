-- 0048 — no deliberate delay anywhere (ADR 0068, the founder's decision): replies are never slowed down after hours or held until
-- opening time, and the messages of one reply go out back to back (a third of a second apart only so WhatsApp keeps their order).
-- `businesses` is FORCE ROW LEVEL SECURITY: lifted for these statements only, or the owner role would match no rows (see 0046).
ALTER TABLE businesses NO FORCE ROW LEVEL SECURITY;

UPDATE businesses SET
  timing_params = (timing_params - 'slower_multiplier') || jsonb_build_object(
    'read_delay',         jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
    'typing_ms_per_char', jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
    'part_gap',           jsonb_build_object('mu', 5.7, 'sigma', 0.01, 'min_ms', 300, 'max_ms', 300)),
  conversation_settings = conversation_settings || '{"business_hours_behavior": "reply_normally"}'::jsonb;

ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
