-- 0050 — a longer reply goes as a few short messages (ADR 0069): businesses on the old 320-character split move to 160; a value set on
-- purpose is left alone. `businesses` is FORCE ROW LEVEL SECURITY: lifted for this statement only (see 0046).
ALTER TABLE businesses NO FORCE ROW LEVEL SECURITY;
UPDATE businesses SET conversation_settings = conversation_settings || '{"split_over_chars": 160}'::jsonb
 WHERE (conversation_settings->>'split_over_chars') IS NULL OR (conversation_settings->>'split_over_chars') = '320';
ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
