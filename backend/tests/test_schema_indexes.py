"""Every foreign key has an index to support it, unless it is on the short list of small or cold tables below.

A foreign key without an index turns each delete or update of the parent row into a scan of the child table, and each lookup by that column
into a table scan; with millions of messages that is the difference between milliseconds and seconds (found with loadtest/scale_data.py)."""
from __future__ import annotations

import psycopg

# (table, constraint) pairs that may go without: tiny, written rarely, or already covered by the primary key of the same shape.
EXEMPT = {
    ("price_floors", "price_floors_business_id_variant_id_fkey"),             # primary key is variant_id
    ("payments", "payments_business_id_invoice_id_fkey"),                      # a handful per shop per year
    ("support_tickets", "support_tickets_opened_by_fkey"),                     # only matters when an account is erased
    ("support_messages", "support_messages_author_account_fkey"),              # same
}


def test_every_foreign_key_is_indexed(pg_urls):
    with psycopg.connect(pg_urls["super"]) as c:
        rows = c.execute(
            """SELECT c.conrelid::regclass::text, c.conname FROM pg_constraint c
               WHERE c.contype = 'f' AND NOT EXISTS (
                 SELECT 1 FROM pg_index i WHERE i.indrelid = c.conrelid AND (i.indkey::int2[])[0:array_length(c.conkey, 1) - 1] = c.conkey)""").fetchall()
    missing = sorted((t, n) for t, n in rows if (t, n) not in EXEMPT)
    assert not missing, f"foreign keys without a supporting index: {missing}"


def test_no_index_repeats_another(pg_urls):
    """An index with the same columns, operator classes and condition as another one (or the same columns all in reverse order, which a
    B-tree reads backwards for free) only slows every write down. 0060 dropped the two that existed; this keeps it that way."""
    with psycopg.connect(pg_urls["super"]) as c:
        rows = c.execute(
            """SELECT i.indrelid::regclass::text, i.indexrelid::regclass::text, i.indkey::text, i.indclass::text, i.indoption::int2[],
                      COALESCE(pg_get_expr(i.indexprs, i.indrelid), ''), COALESCE(pg_get_expr(i.indpred, i.indrelid), ''), am.amname
                 FROM pg_index i JOIN pg_class ic ON ic.oid = i.indexrelid JOIN pg_am am ON am.oid = ic.relam
                 JOIN pg_namespace n ON n.oid = ic.relnamespace
                WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%'""").fetchall()
    seen: dict[tuple, str] = {}
    repeats = []
    for table, index, keys, classes, options, exprs, pred, am in rows:
        flipped = [o ^ 3 if am == "btree" else o for o in options]      # DESC and NULLS FIRST both flipped = the same order backwards
        for opts in {tuple(options), tuple(flipped)}:
            k = (table, keys, classes, opts, exprs, pred, am)
            if k in seen:
                repeats.append((table, seen[k], index))
        seen[(table, keys, classes, tuple(options), exprs, pred, am)] = index
    assert not repeats, f"indexes that repeat another one (table, kept, repeat): {sorted(set(repeats))}"
