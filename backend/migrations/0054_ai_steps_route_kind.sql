-- The agent records which path a turn took (one call or the full pipeline, ADR 0076) as an AI step of kind 'route'.
-- 0042 allowed only model, rules and checks, so every turn's steps failed to save ("ai_steps_kind_check").
ALTER TABLE ai_steps DROP CONSTRAINT IF EXISTS ai_steps_kind_check;
ALTER TABLE ai_steps ADD CONSTRAINT ai_steps_kind_check CHECK (kind IN ('model', 'rules', 'checks', 'route'));
