-- 0051 — no wait for the customer to finish (founder, 12 Dec 2026, ADR 0073): a turn starts the moment a message is filed.
-- Work already queued under the old names is renamed so nothing in flight is lost, and the shops' end-of-turn thresholds,
-- which nothing reads any more, are taken out of their settings. No row is dropped. `businesses` and `outbox` are
-- FORCE ROW LEVEL SECURITY: lifted for these statements only (see 0046).
UPDATE jobs SET kind = 'start_turn', payload = payload - 'rechecks'
 WHERE kind = 'eot_check' AND status IN ('pending', 'running');

ALTER TABLE outbox NO FORCE ROW LEVEL SECURITY;
UPDATE outbox SET event_type = 'conversation.turn_requested', payload = payload - 'rechecks'
 WHERE event_type = 'conversation.eot_recheck' AND published_at IS NULL;
UPDATE outbox SET payload = payload - 'rechecks'
 WHERE event_type = 'message.received' AND published_at IS NULL AND payload ? 'rechecks';
ALTER TABLE outbox FORCE ROW LEVEL SECURITY;

ALTER TABLE businesses NO FORCE ROW LEVEL SECURITY;
UPDATE businesses SET conversation_settings = conversation_settings
       - 'first_check_ms' - 'max_wait_ms' - 'min_quiet_complete_ms' - 'min_quiet_incomplete_ms' - 'default_gap_ms'
 WHERE conversation_settings ?| ARRAY['first_check_ms', 'max_wait_ms', 'min_quiet_complete_ms', 'min_quiet_incomplete_ms', 'default_gap_ms'];
ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
