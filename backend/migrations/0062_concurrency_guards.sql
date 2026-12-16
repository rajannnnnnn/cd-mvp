-- 0062 — guards for many workers at once (ADR 0090, from the concurrency review).
-- 1. Jobs keep their place in line. The next job of an ordering key (one chat's reply parts, one customer's messages) was picked by run_at,
--    which a retry or a rate-limit wait moves later, so part 2 of a reply could overtake part 1. order_at is set once, when the job is
--    published, and never moved; run_at still says when a job may run.
ALTER TABLE infra.jobs ADD COLUMN IF NOT EXISTS order_at timestamptz;
UPDATE infra.jobs SET order_at = run_at WHERE order_at IS NULL;
ALTER TABLE infra.jobs ALTER COLUMN order_at SET DEFAULT now(), ALTER COLUMN order_at SET NOT NULL;
DROP INDEX IF EXISTS infra.jobs_orderkey_idx;
CREATE INDEX jobs_orderkey_idx ON infra.jobs (queue, ordering_key, order_at, id) WHERE status = 'pending' AND ordering_key IS NOT NULL;

-- 2. A reply part is marked 'sending' just before it goes to WhatsApp. A retry after a crash, a timeout or a lost lease finds it no longer
--    'queued' and does not send it a second time (WhatsApp has no way to drop a duplicate for us).
ALTER TABLE chat.messages DROP CONSTRAINT IF EXISTS messages_status_check;
ALTER TABLE chat.messages ADD CONSTRAINT messages_status_check
  CHECK (status IN ('received','queued','sending','sent','delivered','read','failed','cancelled'));

-- 3. At most one open hand-over per chat and reason, enforced by the database, not only by a check before the insert (two queues can raise
--    the same one at the same moment). Older duplicates are marked handled first, keeping the first one.
UPDATE chat.handoffs h SET status = 'resolved', resolved_at = now()
 WHERE h.status = 'open'
   AND EXISTS (SELECT 1 FROM chat.handoffs o WHERE o.conversation_id = h.conversation_id AND o.reason = h.reason AND o.status = 'open'
                 AND (o.created_at, o.id) < (h.created_at, h.id));
CREATE UNIQUE INDEX IF NOT EXISTS handoffs_one_open_per_reason ON chat.handoffs (conversation_id, reason) WHERE status = 'open';
