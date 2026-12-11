-- 0047 — every item is a product or a service (ADR 0067). A product has stock and availability; a service has neither,
-- and may say how long it takes (per option). Existing items are products; the business can switch any of them.
ALTER TABLE products ADD COLUMN kind text NOT NULL DEFAULT 'product' CHECK (kind IN ('product', 'service'));
ALTER TABLE product_variants ADD COLUMN duration_min int CHECK (duration_min IS NULL OR duration_min BETWEEN 5 AND 10080);

-- A service never carries stock: its options are always 'in_stock' (offered) with no count and are hidden with `active` instead.
-- A product never carries a duration. Enforced here so no path (API, import, console) can store the mix.
CREATE OR REPLACE FUNCTION product_variants_kind_rules() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE k text;
BEGIN
  SELECT kind INTO k FROM products WHERE id = NEW.product_id;
  IF k = 'service' THEN
    IF NEW.stock_qty IS NOT NULL OR NEW.availability <> 'in_stock' THEN
      RAISE EXCEPTION 'a service has no stock or availability' USING ERRCODE = 'check_violation';
    END IF;
  ELSIF NEW.duration_min IS NOT NULL THEN
    RAISE EXCEPTION 'only a service has a duration' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER product_variants_kind_rules BEFORE INSERT OR UPDATE ON product_variants
  FOR EACH ROW EXECUTE FUNCTION product_variants_kind_rules();

-- Switching an item's kind clears what the other kind had, so the switch itself never fails on old values.
CREATE OR REPLACE FUNCTION products_kind_switch() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  IF NEW.kind = 'service' THEN
    UPDATE product_variants SET stock_qty = NULL, availability = 'in_stock' WHERE product_id = NEW.id;
  ELSE
    UPDATE product_variants SET duration_min = NULL WHERE product_id = NEW.id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER products_kind_switch AFTER UPDATE OF kind ON products
  FOR EACH ROW WHEN (OLD.kind IS DISTINCT FROM NEW.kind) EXECUTE FUNCTION products_kind_switch();

-- The assistant's catalog view also says which kind each item is and how long a service takes (new columns go at the end).
CREATE OR REPLACE VIEW catalog_public WITH (security_invoker = true) AS
SELECT
  v.business_id, p.id AS product_id, p.name AS product_name, p.description, p.category,
  p.attributes AS product_attributes,
  v.id AS variant_id, v.name AS variant_name, v.attributes, v.availability, v.stock_qty,
  pp.disclosure, pp.currency, pp.list_price, pp.range_min, pp.range_max, pp.negotiable,
  v.is_default,
  (SELECT count(*) FROM product_variants x WHERE x.product_id = p.id AND x.business_id = p.business_id AND x.active)::int AS variant_count,
  p.kind, v.duration_min
FROM product_variants v
JOIN products p          ON p.business_id = v.business_id AND p.id = v.product_id
JOIN pricing_policies pp ON pp.business_id = v.business_id AND pp.variant_id = v.id
WHERE p.active AND v.active;
