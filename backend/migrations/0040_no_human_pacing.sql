-- 0040 — no human-like pacing (ADR 0057). The model and the wait for the end of the customer's turn are delay enough, so read ticks and typing no longer wait on purpose,
-- and the messages of ONE reply are spaced one to two seconds apart. Applied to every shop (the founder's decision), keeping each shop's own `slower_multiplier`.
UPDATE businesses SET timing_params = timing_params || jsonb_build_object(
  'read_delay',         jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
  'typing_ms_per_char', jsonb_build_object('mu', 0.0, 'sigma', 0.01, 'min_ms', 0, 'max_ms', 0),
  'part_gap',           jsonb_build_object('mu', 7.31, 'sigma', 0.25, 'min_ms', 1000, 'max_ms', 2000),
  'max_total_delay_ms', 8000);
