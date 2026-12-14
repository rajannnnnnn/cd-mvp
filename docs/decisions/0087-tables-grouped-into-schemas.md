# 0087: The tables are grouped into 11 schemas by area, by rename only

Status: accepted (2026-12-15). Founder: "apply our schema restructuring to the application … test all … I want no issues."

## Context
- All 60 tables were in one schema, `public`. Finding one's way around them is hard: a chat table sits next to a sign-in table and the job queue.
- The restructuring plan (reviewed with the founder on 2026-12-14) groups the tables by area of the business. It applies to production
  through migrations, never by rebuilding the database.
- Every query names tables without a schema, and the logins already had a fixed `search_path` (ADR 0050).

## Options
1. **Leave everything in `public`.** Nothing changes, and nothing gets clearer.
2. **Recreate the database in the new layout and copy the data.** Needs downtime and a copy of every row, with a risk of losing some.
3. **Move the tables with `ALTER TABLE … SET SCHEMA` and let every login find them through its search path.** This renames the
   catalogue entry only. Rows, indexes, constraints, row-level security, grants, triggers and owned sequences stay as they are.
   It takes seconds whatever the size, and no query changes. Chosen.
4. **Option 3 and also write the schema into every query.** Hundreds of edits for no gain, and a later move would mean the same
   edits again.

## Decision
1. **Schemas** (`salesai/dbschemas.py`): `core`, `auth`, `catalog`, `sales`, `chat`, `ai`, `billing`, `support`, `console`,
   `audit`, `infra`. `tests/test_schema_layout.py` lists each table's schema; migration 0059 puts it there. `public` keeps
   the functions, `pg_trgm` and `schema_migrations`.
2. **One search path for everyone:** `public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra, pg_catalog`.
   It is set:
   - on every login, in `dbsetup.ensure` and `db/bootstrap_roles.sql`;
   - on the database, so the main login and a person in psql see the same thing;
   - by the migration job on its own connection.

   `public` comes first, so a table that a future migration creates without naming a schema lands in `public`. The layout test
   then fails until the table is put in its schema.
3. **Safety is unchanged:**
   - Every schema belongs to `app_owner`.
   - The app logins get `USAGE` only, never `CREATE`, and `PUBLIC` gets nothing.
   - A name can still only mean one of our own objects (ADR 0050).
   - The eight functions that pin their search path (the price-floor functions, two `SECURITY DEFINER` limits and three trigger
     rules) are re-pinned to the new list in the same migration.
4. **Grants** (`_grants.sql`) revoke and grant across all of our schemas. `dbsetup` hands over ownership in all of them too.
5. **Indexes:** two exact duplicates are dropped in 0060. `admin_sessions` had the same index twice, and `mail_outbox` had a
   descending copy of its primary key. Indexes hold no data; the rows stay as they are.

## Consequences
- `test_schema_layout.py` proves the following on every run:
  - every table is in its schema;
  - every login and the database use the same search path;
  - only the schema owner can create anything;
  - every pinned function sees every schema;
  - an existing 0058 database with rows in every table (fake fixture) moves with every row, index, constraint, policy, trigger
    and grant unchanged, and the shop login still reads only its own rows.
- **Deploy:** the migration job runs `dbsetup` first, which sets the logins' search path, then 0059.
  - The parts that are restarted after the migration open new connections and find the tables at once.
  - A part still running the old release during the minute of the update keeps old connections whose search path is
    `public, pg_catalog`. Until it restarts, its queries on moved tables fail with "relation does not exist", and the queue
    retries them.
  - The usual one-command update restarts every part right after the migration, so the window is the restart itself. Doing the
    update at a quiet hour removes even that.
- **Going back** is the same statements the other way round (`ALTER TABLE x.t SET SCHEMA public`), also without touching data;
  the layout test checks it can be done.

## How to revisit
- To move a table later, add one `ALTER TABLE … SET SCHEMA` migration and update `TABLES` in the layout test. Queries do not change.
- To drop the grouping, run the reverse of 0059 and put the old search path back.
