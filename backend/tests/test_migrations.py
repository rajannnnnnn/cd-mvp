"""Migrations that touch existing rows must work on a database that already has data (a fresh test database has none)."""
from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path

import psycopg

from salesai.migrate import migrations_dir, run_migrations
from tests.conftest import PW, ROOT, SUPER, _with_db


def test_slug_backfill_gives_every_existing_business_a_unique_valid_slug(tmp_path: Path):
    name = f"salesai_mig_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(SUPER, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    try:
        subprocess.run(["psql", _with_db(SUPER, name), "-v", "ON_ERROR_STOP=1", "-q", "-v", f"owner_pw={PW['owner']}", "-v", f"user_pw={PW['user']}",  # noqa: S603,S607
                        "-v", f"pricing_pw={PW['pricing']}", "-v", f"system_pw={PW['system']}", "-f", str(ROOT / "db" / "bootstrap_roles.sql")], check=True, capture_output=True)
        owner = _with_db(SUPER, name, "app_owner", PW["owner"])
        before = tmp_path / "before"
        before.mkdir()
        for f in sorted(migrations_dir().glob("000[1-4]_*.sql")):
            shutil.copy(f, before / f.name)
        shutil.copy(Path(__file__).parent / "fixtures" / "grants_at_0004.sql", before / "_grants.sql")   # the grants of that era
        run_migrations(owner, before)                                           # the schema as it was before slugs existed
        with psycopg.connect(_with_db(SUPER, name), autocommit=True) as c:      # existing shops, some with the same or awkward names
            for n in ("Sharma Sarees & Fabrics", "Sharma Sarees & Fabrics", "Gupta Mobile!!", "###", "Pricing"):
                c.execute("INSERT INTO businesses (name) VALUES (%s)", (n,))
        run_migrations(owner)                                                   # now apply 0005 and later on top of that data
        with psycopg.connect(_with_db(SUPER, name), autocommit=True) as c:
            slugs = [r[0] for r in c.execute("SELECT slug FROM businesses ORDER BY created_at, id")]
            policy = c.execute("SELECT relforcerowsecurity FROM pg_class WHERE relname='businesses'").fetchone()
        assert len(slugs) == len(set(slugs)) == 5 and all(3 <= len(s) <= 40 for s in slugs)
        assert slugs[0] == "sharma-sarees-fabrics" and slugs[1] == "sharma-sarees-fabrics-2" and slugs[2] == "gupta-mobile" and slugs[3] == "shop"
        assert policy is not None and policy[0] is True                         # row-level security is forced again afterwards
    finally:
        with psycopg.connect(SUPER, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_an_installation_at_0040_updates_to_today_with_its_data(tmp_path: Path):
    """The shared one command on a computer set up before 11 Dec 2026: its database is at 0040 with real rows; the update applies
    0041 and later. Every data change must land on existing rows (businesses is FORCE ROW LEVEL SECURITY; see 0046), and nothing breaks."""
    name = f"salesai_mig_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(SUPER, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    try:
        subprocess.run(["psql", _with_db(SUPER, name), "-v", "ON_ERROR_STOP=1", "-q", "-v", f"owner_pw={PW['owner']}", "-v", f"user_pw={PW['user']}",  # noqa: S603,S607
                        "-v", f"pricing_pw={PW['pricing']}", "-v", f"system_pw={PW['system']}", "-f", str(ROOT / "db" / "bootstrap_roles.sql")], check=True, capture_output=True)
        owner = _with_db(SUPER, name, "app_owner", PW["owner"])
        before = tmp_path / "before"
        before.mkdir()
        for f in sorted(migrations_dir().glob("00[0-4][0-9]_*.sql")):
            if f.name[:4] <= "0040":
                shutil.copy(f, before / f.name)
        shutil.copy(Path(__file__).parent / "fixtures" / "grants_at_0040.sql", before / "_grants.sql")   # the grants as pushed with 0040
        run_migrations(owner, before)
        old_timing = {"read_delay": {"mu": 7.0, "sigma": 0.3, "min_ms": 800, "max_ms": 4000}, "slower_multiplier": 2.5,
                      "part_gap": {"mu": 7.31, "sigma": 0.25, "min_ms": 1000, "max_ms": 2000}}
        old_conv = {"history_tokens": 6000, "split_over_chars": 320, "business_hours_behavior": "slower", "max_wait_ms": 9000, "owner_pause_minutes": 45}
        with psycopg.connect(_with_db(SUPER, name), autocommit=True) as c:
            bid = c.execute("INSERT INTO businesses (name, timing_params, conversation_settings) VALUES ('Old Shop', %s, %s) RETURNING id",
                            (psycopg.types.json.Jsonb(old_timing), psycopg.types.json.Jsonb(old_conv))).fetchone()[0]
            pid = c.execute("INSERT INTO products (business_id, name) VALUES (%s, 'Silk saree') RETURNING id", (bid,)).fetchone()[0]
            c.execute("INSERT INTO product_variants (business_id, product_id, name, availability, stock_qty) VALUES (%s, %s, 'Red', 'limited', 4)", (bid, pid))
        applied = run_migrations(owner)                                         # what the update does
        assert applied and applied[0].startswith("0041") and applied[-1] >= "0050"
        with psycopg.connect(_with_db(SUPER, name), autocommit=True) as c:
            timing, conv = c.execute("SELECT timing_params, conversation_settings FROM businesses WHERE id=%s", (bid,)).fetchone()
            kind, stock, minutes = c.execute("SELECT p.kind, v.stock_qty, v.duration_min FROM products p JOIN product_variants v ON v.product_id=p.id").fetchone()
            forced = c.execute("SELECT bool_and(relforcerowsecurity) FROM pg_class WHERE relname IN ('businesses','products','product_variants')").fetchone()[0]
        assert "slower_multiplier" not in timing and timing["read_delay"]["max_ms"] == 0
        assert (timing["part_gap"]["min_ms"], timing["part_gap"]["max_ms"]) == (0, 0)                  # 0053, ADR 0075
        assert conv["history_tokens"] == 1500 and conv["split_over_chars"] == 160                         # 0041/0046, ADR 0069
        assert conv["business_hours_behavior"] == "reply_normally" and conv["owner_pause_minutes"] == 45   # the owner's own choice is kept
        assert "max_wait_ms" not in conv                                                                  # 0051: the end-of-turn wait is gone (ADR 0073)
        assert (kind, stock, minutes) == ("product", 4, None)                                              # ADR 0067: an existing item is a product
        assert forced is True
        assert run_migrations(owner) == []                                      # a second update changes nothing
    finally:
        with psycopg.connect(SUPER, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
