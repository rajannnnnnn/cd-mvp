-- Run ONCE per database cluster as a superuser. Passwords come from psql variables
-- (never hard-coded):  psql -v owner_pw=... -v user_pw=... -v system_pw=... -v pricing_pw=... -f bootstrap_roles.sql
--
--   app_owner   owns the schema; used ONLY by the migration job. FORCE RLS still applies to it.
--   app_user    all tenant work (API, workers). Row-Level Security applies. No access to price_floors.
--   app_pricing the pricing component ONLY. Row-Level Security applies. May read price_floors (INV-1).
--   app_system  platform work (webhook tenant resolution, queue, outbox relay, auth). BYPASSRLS.
SELECT format('CREATE ROLE app_owner   LOGIN PASSWORD %L', :'owner_pw')   WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_owner')   \gexec
SELECT format('CREATE ROLE app_user    LOGIN PASSWORD %L', :'user_pw')    WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_user')    \gexec
SELECT format('CREATE ROLE app_pricing LOGIN PASSWORD %L', :'pricing_pw') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_pricing') \gexec
SELECT format('CREATE ROLE app_system  LOGIN PASSWORD %L BYPASSRLS', :'system_pw') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_system') \gexec

-- Re-running this script sets the passwords again (rotation), so the passwords you pass are always the ones in force.
SELECT format('ALTER ROLE app_owner PASSWORD %L', :'owner_pw') \gexec
SELECT format('ALTER ROLE app_user PASSWORD %L', :'user_pw') \gexec
SELECT format('ALTER ROLE app_pricing PASSWORD %L', :'pricing_pw') \gexec
SELECT format('ALTER ROLE app_system PASSWORD %L', :'system_pw') \gexec

-- app_console: the founder's console ONLY (ADR 0043). It holds everything app_system holds (it is a member of that role) plus the console's own
-- tables (admin sign-in secrets and sessions, break-glass grants), which no other part can read. Pass -v console_pw=... to give it a login;
-- without it the role exists but cannot log in, and `ALTER ROLE app_console LOGIN PASSWORD '...'` enables it later.
\if :{?console_pw}
SELECT format('CREATE ROLE app_console LOGIN PASSWORD %L BYPASSRLS', :'console_pw') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_console') \gexec
SELECT format('ALTER ROLE app_console LOGIN PASSWORD %L', :'console_pw') WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_console' AND NOT rolcanlogin) \gexec
\else
SELECT 'CREATE ROLE app_console NOLOGIN BYPASSRLS' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_console') \gexec
\endif
GRANT app_system TO app_console;

SELECT format('GRANT CREATE, CONNECT ON DATABASE %I TO app_owner', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO app_user, app_pricing, app_system, app_console', current_database()) \gexec
GRANT CREATE, USAGE ON SCHEMA public TO app_owner;
GRANT USAGE ON SCHEMA public TO app_user, app_pricing, app_system, app_console;

-- ---------------------------------------------------------------- hardening (ADR 0050)
-- Nobody gets in by default: the PUBLIC pseudo-role (every login) loses the database and the schema, so only the roles named above can connect or create anything.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO app_user, app_pricing, app_system, app_console;

-- Limits per login, set on the role so they hold whatever the application does. A runaway query, a transaction left open, or a lock held too long
-- stops by itself instead of taking the database down. Generous on purpose: the numbers are for a mistake, not for normal work. The schema owner
-- (migrations) has no statement limit because a migration may legitimately run long, but it never waits long for a lock held by live traffic.
ALTER ROLE app_user    SET statement_timeout = '60s';
ALTER ROLE app_pricing SET statement_timeout = '15s';
ALTER ROLE app_system  SET statement_timeout = '120s';
ALTER ROLE app_console SET statement_timeout = '60s';
ALTER ROLE app_user    SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE app_pricing SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE app_system  SET idle_in_transaction_session_timeout = '120s';
ALTER ROLE app_console SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE app_user    SET lock_timeout = '15s';
ALTER ROLE app_pricing SET lock_timeout = '5s';
ALTER ROLE app_system  SET lock_timeout = '15s';
ALTER ROLE app_console SET lock_timeout = '15s';
ALTER ROLE app_owner   SET lock_timeout = '30s';
ALTER ROLE app_user    SET row_security = on;
ALTER ROLE app_pricing SET row_security = on;
-- A name in a query can only mean something in our own schemas (public and the schemas of ADR 0087, all owned by app_owner, where no
-- other login may create anything): no search_path trick can point it at an object someone else made. Same list as salesai/dbschemas.py.
ALTER ROLE app_user    SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra, pg_catalog;
ALTER ROLE app_pricing SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra, pg_catalog;
ALTER ROLE app_system  SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra, pg_catalog;
ALTER ROLE app_console SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra, pg_catalog;
ALTER ROLE app_owner   SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra, pg_catalog;
-- any other login on this database (the main one, a person in psql) finds the tables the same way
SELECT format('ALTER DATABASE %I SET search_path = public, core, auth, catalog, sales, chat, ai, billing, support, console, audit, infra, pg_catalog', current_database()) \gexec

-- Everything in our schemas belongs to the schema owner, so the migration job can change it. Tables made earlier by another login (for
-- example migrations once run with the database's main URL) are handed over here; without this the migration stops with
-- "permission denied for table schema_migrations". Objects that belong to an extension (pg_trgm) are left alone.
-- On a managed database the main login is not a superuser: it must be a member of app_owner to give it something.
SELECT format('GRANT app_owner TO %I', current_user) WHERE NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) \gexec
DO $own$
DECLARE r record;
BEGIN
  FOR r IN SELECT c.oid, n.nspname, c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = ANY(ARRAY['public', 'core', 'auth', 'catalog', 'sales', 'chat', 'ai', 'billing', 'support', 'console', 'audit', 'infra']) AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f') AND pg_get_userbyid(c.relowner) <> 'app_owner'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.classid = 'pg_class'::regclass AND d.deptype IN ('e', 'a', 'i'))
             AND NOT c.relispartition
  LOOP
    BEGIN
      EXECUTE format('ALTER %s %I.%I OWNER TO app_owner',
                     CASE r.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'S' THEN 'SEQUENCE' WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END, r.nspname, r.relname);
    EXCEPTION WHEN insufficient_privilege THEN
      RAISE WARNING 'could not hand % to app_owner: the login running this does not own it (ask whoever owns it, or run this as a superuser)', r.relname;
    END;
  END LOOP;
  FOR r IN SELECT p.oid::regprocedure AS sig, p.prokind FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = ANY(ARRAY['public', 'core', 'auth', 'catalog', 'sales', 'chat', 'ai', 'billing', 'support', 'console', 'audit', 'infra']) AND pg_get_userbyid(p.proowner) <> 'app_owner'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.classid = 'pg_proc'::regclass AND d.deptype = 'e')
  LOOP
    BEGIN
      EXECUTE format('ALTER %s %s OWNER TO app_owner', CASE r.prokind WHEN 'p' THEN 'PROCEDURE' WHEN 'a' THEN 'AGGREGATE' ELSE 'FUNCTION' END, r.sig);
    EXCEPTION WHEN insufficient_privilege THEN
      RAISE WARNING 'could not hand % to app_owner', r.sig;
    END;
  END LOOP;
  FOR r IN SELECT t.oid::regtype AS typ, t.typtype FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
           WHERE n.nspname = ANY(ARRAY['public', 'core', 'auth', 'catalog', 'sales', 'chat', 'ai', 'billing', 'support', 'console', 'audit', 'infra']) AND t.typtype IN ('e', 'd') AND pg_get_userbyid(t.typowner) <> 'app_owner'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = t.oid AND d.classid = 'pg_type'::regclass AND d.deptype = 'e')
  LOOP
    BEGIN
      EXECUTE format('ALTER %s %s OWNER TO app_owner', CASE r.typtype WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END, r.typ);
    EXCEPTION WHEN insufficient_privilege THEN
      RAISE WARNING 'could not hand % to app_owner', r.typ;
    END;
  END LOOP;
END
$own$;
