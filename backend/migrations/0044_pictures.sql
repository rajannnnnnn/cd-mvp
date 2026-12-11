-- 0044 — pictures (ADR 0064). A product has up to 2; the business has up to 3 of its own, each with a short description, and one of
-- those may be the welcome picture the assistant sends with its first reply in a new chat. The limits hold in the database too.
-- The bytes live in S3 (object_key) in real use, or in this table (data) for local development.
CREATE TABLE media_images (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id   uuid NOT NULL REFERENCES businesses (id) ON DELETE CASCADE,
  product_id    uuid,                                   -- NULL: one of the business's own pictures
  storage       text NOT NULL CHECK (storage IN ('s3', 'db')),
  object_key    text,
  data          bytea,
  content_type  text NOT NULL CHECK (content_type IN ('image/jpeg', 'image/png')),
  size_bytes    int NOT NULL CHECK (size_bytes BETWEEN 1 AND 5242880),
  description   text CHECK (description IS NULL OR length(description) <= 300),
  is_welcome    boolean NOT NULL DEFAULT false,
  position      smallint NOT NULL DEFAULT 0,
  created_at    timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (business_id, product_id) REFERENCES products (business_id, id) ON DELETE CASCADE,
  UNIQUE (business_id, id),
  CHECK (NOT is_welcome OR product_id IS NULL),                               -- only a business picture can be the welcome picture
  CHECK ((storage = 'db' AND data IS NOT NULL AND object_key IS NULL) OR (storage = 's3' AND object_key IS NOT NULL AND data IS NULL))
);
CREATE INDEX media_images_product_idx  ON media_images (business_id, product_id, position);
CREATE UNIQUE INDEX media_images_one_welcome ON media_images (business_id) WHERE is_welcome;

CREATE OR REPLACE FUNCTION media_images_limits() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  IF NEW.product_id IS NOT NULL THEN
    IF (SELECT count(*) FROM media_images WHERE business_id = NEW.business_id AND product_id = NEW.product_id AND id <> NEW.id) >= 2 THEN
      RAISE EXCEPTION 'a product can have at most 2 pictures' USING ERRCODE = 'check_violation';
    END IF;
  ELSIF (SELECT count(*) FROM media_images WHERE business_id = NEW.business_id AND product_id IS NULL AND id <> NEW.id) >= 3 THEN
    RAISE EXCEPTION 'a business can have at most 3 pictures of its own' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER media_images_limits BEFORE INSERT OR UPDATE OF product_id, business_id ON media_images
  FOR EACH ROW EXECUTE FUNCTION media_images_limits();

SELECT enable_tenant_rls('media_images'::regclass);
