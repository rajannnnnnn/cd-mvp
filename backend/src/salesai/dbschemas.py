"""Where each table lives (migration 0059, ADR 0087): the tables are grouped into schemas by area of the business.

Every login finds a table by its name through the same search path, so no query names a schema and moving a table between schemas
never changes a query. `public` keeps the functions, the pg_trgm extension and schema_migrations. It comes first, so a table that a
new migration creates without naming a schema lands in `public`, where tests/test_schema_layout.py (which lists each table's schema)
fails until the table is placed in its schema.
Only the schema owner (app_owner) may create anything in any of these schemas, so a name can only ever mean one of our own objects."""
from __future__ import annotations

SCHEMAS: tuple[str, ...] = ("core", "auth", "catalog", "sales", "chat", "ai", "billing", "support", "console", "audit", "infra")

# For the logins (ALTER ROLE ... SET search_path) and for the migration job's own connection.
SEARCH_PATH = ", ".join(("public", *SCHEMAS, "pg_catalog"))
# For functions that pin their own search path (SECURITY DEFINER and trigger functions): pg_catalog is searched first anyway.
FUNCTION_SEARCH_PATH = ", ".join(("public", *SCHEMAS))
