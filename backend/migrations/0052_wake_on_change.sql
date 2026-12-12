-- 0052 — event-driven hand-offs (ADR 0074). The database tells the waiting part the moment there is work, instead of the part
-- asking on a timer. Notifications are sent only when the writing transaction commits, so a woken part always sees the row.
-- Several identical notifications in one transaction are delivered once (Postgres folds duplicates). Nothing here changes data.

-- An event was written to the outbox: wake the relay, which turns it into jobs.
CREATE OR REPLACE FUNCTION chatdeal_wake_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_notify('chatdeal_outbox', '');
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS outbox_wake ON outbox;
CREATE TRIGGER outbox_wake AFTER INSERT ON outbox FOR EACH STATEMENT EXECUTE FUNCTION chatdeal_wake_outbox();

-- A job became ready (new, retried, given back) or finished (which frees its chat's turn in line, ADR 0025): wake that queue's workers.
CREATE OR REPLACE FUNCTION chatdeal_wake_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = 'pending' OR (TG_OP = 'UPDATE' AND OLD.status = 'running' AND NEW.status <> 'running') THEN
    PERFORM pg_notify('chatdeal_jobs', NEW.queue);
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS jobs_wake ON jobs;
CREATE TRIGGER jobs_wake AFTER INSERT OR UPDATE OF status ON jobs FOR EACH ROW EXECUTE FUNCTION chatdeal_wake_jobs();

-- The customer wrote again (the chat's version moved): wake a running turn of that chat, so it stops at once (INV-7).
CREATE OR REPLACE FUNCTION chatdeal_wake_conversation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_notify('chatdeal_conversation', NEW.id::text);
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS conversation_wake ON conversations;
CREATE TRIGGER conversation_wake AFTER UPDATE OF version ON conversations FOR EACH ROW
  WHEN (OLD.version IS DISTINCT FROM NEW.version) EXECUTE FUNCTION chatdeal_wake_conversation();
