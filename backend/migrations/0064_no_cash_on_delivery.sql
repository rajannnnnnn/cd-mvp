-- 0064 — "Cash on delivery" is no longer a payment option (founder, 2026-12-15). Removed from every shop that had picked it, so the assistant
-- never tells a customer it is accepted. The settings screen no longer offers it and the API drops it.
UPDATE core.businesses
   SET profile = jsonb_set(profile, '{payment_modes}',
         (SELECT coalesce(jsonb_agg(m), '[]'::jsonb) FROM jsonb_array_elements(profile->'payment_modes') m WHERE lower(trim(m #>> '{}')) <> 'cash on delivery'))
 WHERE jsonb_typeof(profile->'payment_modes') = 'array'
   AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(profile->'payment_modes') t WHERE lower(trim(t)) = 'cash on delivery');
