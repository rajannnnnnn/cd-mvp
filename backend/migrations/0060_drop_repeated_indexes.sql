-- 0060 — two indexes that only repeated another one (found in the schema review, ADR 0087). An index holds no data of its own: every row
-- stays exactly as it is, the queries use the index that remains, and each write to these tables does a little less work.
DROP INDEX IF EXISTS console.admin_sessions_account_created_idx;   -- the same (account_id, created_at DESC) as admin_sessions_account_idx from 0022
DROP INDEX IF EXISTS infra.mail_outbox_recent_idx;                  -- (id DESC) is the primary key read backwards, which a B-tree does for free
