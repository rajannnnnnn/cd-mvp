-- ADR 0065: what each picture shows, in two parts the assistant reads together.
--   description     : written by the business when it uploads (0044), always theirs to change.
--   ai_description  : written by a vision model in the background, optional. Empty until a vision key is set.
-- ai_status says where the background description stands, so a key added later picks up every picture not yet described.
ALTER TABLE media_images
  ADD COLUMN ai_description   text,
  ADD COLUMN ai_status        text NOT NULL DEFAULT 'pending',
  ADD COLUMN ai_model         text,
  ADD COLUMN ai_error         text,
  ADD COLUMN ai_attempts      int  NOT NULL DEFAULT 0,
  ADD COLUMN ai_fits_note     boolean,           -- false: the business's description seems to be about something else
  ADD COLUMN ai_unsuitable    boolean,           -- true: not sent to customers (blank, a chat screenshot, personal details...)
  ADD COLUMN ai_described_at  timestamptz;

ALTER TABLE media_images
  ADD CONSTRAINT media_images_ai_status_ck CHECK (ai_status IN ('pending', 'done', 'failed', 'off')),
  ADD CONSTRAINT media_images_ai_description_len CHECK (ai_description IS NULL OR length(ai_description) <= 1000),
  ADD CONSTRAINT media_images_ai_error_len CHECK (ai_error IS NULL OR length(ai_error) <= 300);

CREATE INDEX media_images_ai_todo ON media_images (created_at) WHERE ai_status IN ('pending', 'off');
