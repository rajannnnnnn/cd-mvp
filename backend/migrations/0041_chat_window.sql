-- What the model is given of a chat (ADR 0062): never older than 48 hours (a hard cap in code), and within that, the newest messages that
-- fit 1,500 estimated tokens. Nothing beyond that is summarised. Businesses on an older default (6,000 or 20,000) move to 1,500; a value
-- set on purpose is left alone.
UPDATE businesses SET conversation_settings = conversation_settings || '{"history_tokens": 1500}'::jsonb
 WHERE (conversation_settings->>'history_tokens') IN ('6000', '20000');
