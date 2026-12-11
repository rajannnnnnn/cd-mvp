-- 0049 — the product/service guards from 0047 run as the CALLER, not as the table owner. As the owner they were subject to the forced
-- row security with no business in scope, so outside a business's own session (system jobs, the console) they could not see the item
-- and judged it wrong. As the caller they see exactly what the caller sees: the business's own rows, or every row for the system login.
ALTER FUNCTION product_variants_kind_rules() SECURITY INVOKER;
ALTER FUNCTION products_kind_switch() SECURITY INVOKER;
