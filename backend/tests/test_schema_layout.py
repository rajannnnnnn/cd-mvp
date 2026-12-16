"""The tables grouped into schemas (migration 0059, ADR 0087): every table is in the schema TABLES below gives it, every login finds it by
name, nobody but the schema owner can create anything next to it, and moving an existing database with data loses nothing."""
from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from salesai.dbschemas import FUNCTION_SEARCH_PATH, SCHEMAS, SEARCH_PATH
from salesai.migrate import migrations_dir, run_migrations
from tests.conftest import PW, ROOT, SUPER, _with_db

# Each table's schema, as migration 0059 (and any later one) places it. A new table is added here with its schema.
TABLES: dict[str, tuple[str, ...]] = {
    "core": ("businesses", "business_users", "accounts", "business_keys", "whatsapp_numbers", "number_connect_requests", "deletion_requests"),
    "auth": ("otp_challenges", "otp_deliveries", "auth_sessions", "email_verifications"),
    "catalog": ("products", "product_variants", "media_images", "catalog_public"),
    "sales": ("pricing_policies", "price_floors", "offers", "negotiations", "deals"),
    "chat": ("customers", "conversations", "messages", "owner_messages", "handoffs", "knowledge_gaps", "learning_observations", "config_proposals"),
    "ai": ("turns", "agent_runs", "ai_steps", "agent_timers", "style_examples"),
    "billing": ("subscriptions", "invoices", "payments", "usage_notices", "plan_limits"),
    "support": ("support_tickets", "support_messages", "support_attachments"),
    "console": ("admin_credentials", "admin_sessions", "admin_email_codes", "break_glass_grants", "business_deletion_approvals", "admin_sign_in_failures", "admin_blocked_networks"),
    "audit": ("audit_log", "platform_audit_log"),
    "infra": ("webhook_events", "channel_events", "outbox", "jobs", "mail_outbox", "heartbeats", "rate_buckets", "idempotency_keys",
              "operator_alerts", "alert_deliveries", "sim_messages"),
}
SCHEMA_OF: dict[str, str] = {t: s for s, ts in TABLES.items() for t in ts}
# Kept in public on purpose: the migration job's own record, made before any migration runs.
IN_PUBLIC: frozenset[str] = frozenset({"schema_migrations"})

OURS = ["public", *SCHEMAS]
LOGINS = ["app_owner", "app_user", "app_pricing", "app_system", "app_console"]


def _relations(c: psycopg.Connection[Any]) -> dict[str, str]:
    rows = c.execute("""SELECT c.relname, n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                         WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p', 'v', 'm')
                           AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')""", (OURS,)).fetchall()
    names = [r[0] for r in rows]
    assert len(names) == len(set(names)), f"a table name is used in two schemas: {sorted(n for n in names if names.count(n) > 1)}"
    return {r[0]: r[1] for r in rows}


def test_every_table_is_in_its_schema(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["super"]) as c:
        where = _relations(c)
    misplaced = {t: (s, SCHEMA_OF.get(t)) for t, s in where.items() if t not in IN_PUBLIC and SCHEMA_OF.get(t) != s}
    assert not misplaced, ("tables not in their schema (table: (where it is, where TABLES puts it)); a new table must be "
                           f"created in its schema, e.g. CREATE TABLE chat.x, and listed in TABLES above: {misplaced}")
    assert all(where.get(t) == "public" for t in IN_PUBLIC)
    missing = set(SCHEMA_OF) - set(where)
    assert not missing, f"TABLES names tables the database does not have: {sorted(missing)}"


def test_every_login_and_the_database_use_the_same_search_path(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["super"]) as c:
        rows = c.execute("""SELECT r.rolname, s.setconfig FROM pg_db_role_setting s LEFT JOIN pg_roles r ON r.oid = s.setrole
                             WHERE s.setdatabase IN (0, (SELECT oid FROM pg_database WHERE datname = current_database()))""").fetchall()
    paths = {(r[0] or "(database)"): next((x.split("=", 1)[1] for x in r[1] if x.startswith("search_path=")), None) for r in rows}
    for who in [*LOGINS, "(database)"]:
        assert paths.get(who) == SEARCH_PATH, f"{who} has search_path {paths.get(who)!r}"
    for login in ["user", "pricing", "system", "console", "owner"]:
        with psycopg.connect(pg_urls[login]) as c:
            got = c.execute("SHOW search_path").fetchone()
            assert got is not None and got[0] == SEARCH_PATH


def test_only_the_schema_owner_can_create_in_our_schemas(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["super"]) as c:
        for s in OURS:
            owner = c.execute("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = %s", (s,)).fetchone()
            assert owner is not None
            if s != "public":
                assert owner[0] == "app_owner", f"schema {s} belongs to {owner[0]}"
            for login in ["app_user", "app_pricing", "app_system", "app_console"]:
                usage, create = c.execute("SELECT has_schema_privilege(%s, %s, 'USAGE'), has_schema_privilege(%s, %s, 'CREATE')",
                                          (login, s, login, s)).fetchone() or (None, None)
                assert usage is True, f"{login} cannot use schema {s}"
                assert create is False, f"{login} may create objects in schema {s}"
            public_create = c.execute("""SELECT EXISTS (SELECT 1 FROM pg_namespace n, aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) a
                                          WHERE n.nspname = %s AND a.grantee = 0 AND a.privilege_type = 'CREATE')""", (s,)).fetchone()
            assert public_create is not None and public_create[0] is False, f"every login may create objects in schema {s}"


def test_functions_that_pin_a_search_path_see_every_schema(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["super"]) as c:
        rows = c.execute("""SELECT p.oid::regprocedure::text, cfg FROM pg_proc p, unnest(p.proconfig) cfg
                             WHERE p.pronamespace = 'public'::regnamespace AND cfg LIKE 'search_path=%%'""").fetchall()
    assert rows, "the price floor functions pin their search path"
    stale = {r[0]: r[1] for r in rows if r[1] != f"search_path={FUNCTION_SEARCH_PATH}"}
    assert not stale, f"functions whose pinned search path misses a schema: {stale}"


def test_the_role_bootstrap_script_uses_the_same_search_path():
    text = (ROOT / "db" / "bootstrap_roles.sql").read_text(encoding="utf-8")
    for login in LOGINS:
        assert re.search(rf"ALTER ROLE {login}\s+SET search_path = {re.escape(SEARCH_PATH)};", text), f"bootstrap_roles.sql: {login}"
    assert f"ALTER DATABASE %I SET search_path = {SEARCH_PATH}'" in text


def _snapshot(c: psycopg.Connection[Any], where: dict[str, str]) -> dict[str, Any]:
    """Everything that must survive the move, per table: its rows (as text, in order), indexes, constraints, policies, triggers, grants."""
    out: dict[str, Any] = {}
    for t, s in sorted(where.items()):
        if t == "schema_migrations":
            continue          # gains the row of 0059 itself
        # plan_limits is rewritten from the plan list in code on every run (its updated_at changes); its content is plan + limit
        row = sql.SQL("(x.plan, x.max_numbers)::text" if t == "plan_limits" else "x::text")
        q = sql.SQL("SELECT count(*), md5(COALESCE(string_agg({r}, '|' ORDER BY {r}), '')) FROM {}.{} x").format(
            sql.Identifier(s), sql.Identifier(t), r=row)
        rows = c.execute(q).fetchone()
        rel = f"{s}.{t}"
        out[t] = {
            "rows": rows,
            "indexes": sorted(re.sub(r" ON \w+\.", " ON ", r[0]) for r in c.execute(       # the definition names the table's schema
                "SELECT pg_get_indexdef(indexrelid) FROM pg_index WHERE indrelid = %s::regclass", (rel,))),
            "constraints": sorted(r[0] for r in c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = %s::regclass", (rel,))),
            "policies": sorted(r[0] for r in c.execute("SELECT polname || ':' || COALESCE(pg_get_expr(polqual, polrelid), '') || ':' || "
                                                       "COALESCE(pg_get_expr(polwithcheck, polrelid), '') FROM pg_policy WHERE polrelid = %s::regclass", (rel,))),
            "rls": c.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass", (rel,)).fetchone(),
            "triggers": sorted(r[0] for r in c.execute("SELECT tgname FROM pg_trigger WHERE tgrelid = %s::regclass AND NOT tgisinternal", (rel,))),
            "grants": sorted(c.execute("""SELECT grantee, privilege_type FROM information_schema.role_table_grants
                                           WHERE table_schema = %s AND table_name = %s AND grantee LIKE 'app\\_%%'""", (s, t)).fetchall()),
            "column_grants": sorted(c.execute("""SELECT grantee, column_name, privilege_type FROM information_schema.column_privileges
                                                  WHERE table_schema = %s AND table_name = %s AND grantee IN ('app_pricing', 'app_system')""", (s, t)).fetchall()),
        }
    out["invoice_number_seq"] = c.execute("SELECT last_value FROM invoice_number_seq").fetchone()
    return out


def test_moving_an_existing_database_with_data_loses_nothing(tmp_path: Path):
    """A database at 0058 with rows in every table (the fake shop in fixtures/sample_at_0058.sql) is moved by 0059: every row, index,
    constraint, policy, trigger and grant is the same afterwards, only the schema differs; and the shop's login still works."""
    name = f"salesai_mig_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(SUPER, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    try:
        subprocess.run([shutil.which("psql") or "psql", "-v", "ON_ERROR_STOP=1", "-q", "-v", f"owner_pw={PW['owner']}", "-v", f"user_pw={PW['user']}",  # noqa: S603
                        "-v", f"pricing_pw={PW['pricing']}", "-v", f"system_pw={PW['system']}", "-v", f"console_pw={PW['console']}",
                        "-f", str(ROOT / "db" / "bootstrap_roles.sql"), _with_db(SUPER, name)], check=True, capture_output=True)
        owner = _with_db(SUPER, name, "app_owner", PW["owner"])
        before = tmp_path / "before"
        before.mkdir()
        for f in sorted(migrations_dir().glob("00[0-5][0-9]_*.sql")):
            if f.name[:4] <= "0058":
                shutil.copy(f, before / f.name)
        fixtures = Path(__file__).parent / "fixtures"
        shutil.copy(fixtures / "grants_at_0058.sql", before / "_grants.sql")      # the grants as they were with 0058
        run_migrations(owner, before)
        with psycopg.connect(_with_db(SUPER, name)) as c:
            c.execute((fixtures / "sample_at_0058.sql").read_text(encoding="utf-8"))
            c.commit()
            where_before = _relations(c)
            assert set(where_before.values()) == {"public"}
            snap_before = _snapshot(c, where_before)
        assert all(v["rows"][0] > 0 for k, v in snap_before.items() if k != "invoice_number_seq" and k not in IN_PUBLIC and k != "catalog_public"), \
            "the fixture has a row in every table"

        upto = tmp_path / "upto_0059"                    # 0059 alone, with the grants of its release: later migrations change things on purpose
        upto.mkdir()
        for f in sorted(migrations_dir().glob("*.sql")):
            if not f.name.startswith("_") and f.name[:4] <= "0059":
                shutil.copy(f, upto / f.name)
        shutil.copy(fixtures / "grants_at_0060.sql", upto / "_grants.sql")
        assert run_migrations(owner, upto) == ["0059_schemas"]
        with psycopg.connect(_with_db(SUPER, name)) as c:
            where_after = _relations(c)
            assert set(where_after) == set(where_before)
            assert all(where_after[t] == SCHEMA_OF.get(t, "public") for t in where_after)
            snap_after = _snapshot(c, where_after)
        changed = {t: [k for k in snap_before[t] if snap_before[t][k] != snap_after[t][k]] if isinstance(snap_before[t], dict) else "value"
                   for t in snap_before if snap_before[t] != snap_after[t]}
        changed = {t: v for t, v in changed.items() if v}
        assert not changed, f"something changed in the move besides the schema (table: what): {changed}"

        # the shop's own login still reads its rows, row-level security still holds, the price floor functions still work
        user = _with_db(SUPER, name, "app_user", PW["user"])
        with psycopg.connect(user) as c:
            c.execute("SELECT set_config('app.business_id', %s, true)", ("b1000000-0000-0000-0000-000000000001",))
            own = c.execute("SELECT count(*) FROM messages").fetchone()
            other = c.execute("SELECT count(*) FROM messages WHERE business_id <> current_business_id()").fetchone()
            variant = c.execute("SELECT id FROM product_variants LIMIT 1").fetchone()
            assert own is not None and own[0] > 0 and other == (0,)
            assert variant is not None
            c.execute("SELECT price_floor_is_set(%s)", (variant[0],))
            c.rollback()
        # going back is possible without touching data (the plan's reverse migration): every table can be moved back to public
        with psycopg.connect(owner) as c:
            for t, s in where_after.items():
                if s != "public":
                    kind = "VIEW" if t == "catalog_public" else "TABLE"
                    c.execute(sql.SQL(f"ALTER {kind} {{}}.{{}} SET SCHEMA public").format(sql.Identifier(s), sql.Identifier(t)))
            c.rollback()
        assert run_migrations(owner)[:1] == ["0060_drop_repeated_indexes"]      # and the rest of today's migrations apply on top
    finally:
        with psycopg.connect(SUPER, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
