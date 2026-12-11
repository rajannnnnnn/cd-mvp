-- 0042 — every AI step, auditable (ADR 0063): one row per step of a reply, in order. The model steps (planner, writer, checker) with the
-- exact input the model was given, its output and its reasoning when the model returns it; the sales-rules step with the directives it
-- decided; the reply checks with what passed or failed. Kept whatever the outcome (sent, nothing sent, superseded, failed).
-- A business table (row-level security). Price floors never reach a model (INV-1), so none is ever stored here.
CREATE TABLE ai_steps (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id      uuid NOT NULL REFERENCES businesses (id) ON DELETE CASCADE,
  conversation_id  uuid NOT NULL,
  turn_id          uuid,                               -- the turn it led to, when one was recorded
  run_outcome      text,                               -- how the whole run ended: committed, silent, superseded, blocked, failed
  seq              int NOT NULL,                       -- order within the run
  kind             text NOT NULL CHECK (kind IN ('model', 'rules', 'checks')),
  stage            text NOT NULL,                      -- planner, sales_rules, writer, check, reply_checks
  ok               boolean NOT NULL,
  model            text,
  prompt           text,                               -- prompt id@version
  input            jsonb,
  output           jsonb,
  reasoning        text,                               -- the model's own reasoning, when it returns it
  error            text,
  input_tokens     int,
  output_tokens    int,
  latency_ms       int,
  created_at       timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (business_id, conversation_id) REFERENCES conversations (business_id, id) ON DELETE CASCADE
);
CREATE INDEX ai_steps_conversation_idx ON ai_steps (business_id, conversation_id, created_at);
CREATE INDEX ai_steps_turn_idx         ON ai_steps (business_id, turn_id);

SELECT enable_tenant_rls('ai_steps'::regclass);
