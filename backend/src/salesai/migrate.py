"""Versioned SQL migrations, run as a separate one-off step (never at process start).

Files: migrations/NNNN_name.sql applied in order, each in its own transaction, recorded in
schema_migrations with a checksum. migrations/_grants.sql is re-applied after every run.
Policy: each migration must be backward compatible with the previous release (add, don't
rename/drop in the same release) so old and new workers can run side by side."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Any

import psycopg

from salesai.dbschemas import SEARCH_PATH

log = logging.getLogger("salesai.migrate")

LOCK_ID = 7_283_461_001


def migrations_dir() -> Path:
    env = os.environ.get("MIGRATIONS_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "migrations"


def run_migrations(url: str, directory: Path | None = None) -> list[str]:
    d = directory or migrations_dir()
    files = sorted(p for p in d.glob("*.sql") if not p.name.startswith("_"))
    applied_now: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        # the same search path as every login (ADR 0087), whatever the role running this has: a table made by a migration without
        # naming its schema lands in public (a test then asks for its schema), and schema_migrations stays where it has always been
        conn.execute(f"SET search_path = {SEARCH_PATH}")
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            done = {r[0]: r[1] for r in conn.execute("SELECT version, checksum FROM schema_migrations")}
            for f in files:
                sql = f.read_text()
                checksum = hashlib.sha256(sql.encode()).hexdigest()
                if f.stem in done:
                    if done[f.stem] != checksum:
                        raise RuntimeError(f"migration {f.name} was modified after being applied")
                    continue
                log.info("applying %s", f.name)
                with conn.transaction():
                    conn.execute(sql)
                    conn.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)", (f.stem, checksum))
                applied_now.append(f.stem)
            grants = d / "_grants.sql"
            if grants.exists():
                with conn.transaction():
                    conn.execute(grants.read_text())
            _sync_plan_limits(conn)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
    return applied_now


def _sync_plan_limits(conn: psycopg.Connection[Any]) -> None:
    """The database enforces each plan's limits too (migration 0043): write them from the one plan list in code on every run."""
    exists = conn.execute("SELECT to_regclass('plan_limits') IS NOT NULL").fetchone()
    if not exists or not exists[0]:
        return
    from salesai.modules.billing.plans import PLANS
    with conn.transaction():
        for p in PLANS.values():
            conn.execute("INSERT INTO plan_limits (plan, max_numbers, updated_at) VALUES (%s, %s, now()) "
                         "ON CONFLICT (plan) DO UPDATE SET max_numbers = EXCLUDED.max_numbers, updated_at = now()", (p.code, p.max_numbers))
        conn.execute("DELETE FROM plan_limits WHERE NOT (plan = ANY(%s))", (list(PLANS),))
