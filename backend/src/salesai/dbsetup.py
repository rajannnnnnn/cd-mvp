"""The database from ONE URL (ADR 0072): the migration job is given the server's main login in MIGRATION_DATABASE_URL and, on every run,
in order: the database exists, the five limited logins exist (a password already saved is kept), everything in our schemas belongs to
the schema owner (ADR 0087); then the migrations run AS the schema owner. Nothing is ever dropped. The other parts' database URLs are written into
the one settings file (mounted at SETTINGS_FILE), so the person fills in one URL and nothing else.

Always: a URL whose login is one of ours (app_owner, from an older installation) is refused with a clear message, never used half-way."""
from __future__ import annotations

import logging
import os
import re
import secrets
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from salesai.dbschemas import SCHEMAS, SEARCH_PATH

log = logging.getLogger("salesai.dbsetup")

# role -> the setting each part reads. The schema owner's own login is kept under its own name: MIGRATION_DATABASE_URL stays the
# person's main URL, so every run can make sure of the database and the logins again.
ROLES = {"owner": "SCHEMA_OWNER_DATABASE_URL", "user": "DATABASE_URL", "pricing": "PRICING_DATABASE_URL",
         "system": "SYSTEM_DATABASE_URL", "console": "CONSOLE_DATABASE_URL"}
BYPASS = {"system", "console"}           # the platform's own jobs and the founder console work across businesses (ADR 0050)
TIMEOUTS = {"user": ("60s", "60s", "15s"), "pricing": ("15s", "30s", "5s"), "system": ("120s", "120s", "15s"), "console": ("60s", "60s", "15s")}
DEFAULT_DBS = {"postgres", "defaultdb", "template1", ""}
DEFAULT_NAME = "chatdeal"

OURS = "ARRAY[" + ", ".join(f"'{n}'" for n in ("public", *SCHEMAS)) + "]"   # public plus the schemas of ADR 0087
HANDOVER = """
DO $own$
DECLARE r record;
BEGIN
  FOR r IN SELECT n.nspname, c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = ANY(OURS_LIST) AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f') AND pg_get_userbyid(c.relowner) <> 'app_owner'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.classid = 'pg_class'::regclass AND d.deptype IN ('e', 'a', 'i'))
             AND NOT c.relispartition
  LOOP
    BEGIN
      EXECUTE format('ALTER %s %I.%I OWNER TO app_owner',
                     CASE r.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'S' THEN 'SEQUENCE' WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END, r.nspname, r.relname);
    EXCEPTION WHEN insufficient_privilege THEN RAISE WARNING 'could not hand % to app_owner (its owner is another login)', r.relname;
    END;
  END LOOP;
  FOR r IN SELECT p.oid::regprocedure AS sig, p.prokind FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = ANY(OURS_LIST) AND pg_get_userbyid(p.proowner) <> 'app_owner'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.classid = 'pg_proc'::regclass AND d.deptype = 'e')
  LOOP
    BEGIN
      EXECUTE format('ALTER %s %s OWNER TO app_owner', CASE r.prokind WHEN 'p' THEN 'PROCEDURE' WHEN 'a' THEN 'AGGREGATE' ELSE 'FUNCTION' END, r.sig);
    EXCEPTION WHEN insufficient_privilege THEN RAISE WARNING 'could not hand % to app_owner', r.sig;
    END;
  END LOOP;
  FOR r IN SELECT t.oid::regtype AS typ, t.typtype FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
           WHERE n.nspname = ANY(OURS_LIST) AND t.typtype IN ('e', 'd') AND pg_get_userbyid(t.typowner) <> 'app_owner'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = t.oid AND d.classid = 'pg_type'::regclass AND d.deptype = 'e')
  LOOP
    BEGIN
      EXECUTE format('ALTER %s %s OWNER TO app_owner', CASE r.typtype WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END, r.typ);
    EXCEPTION WHEN insufficient_privilege THEN RAISE WARNING 'could not hand % to app_owner', r.typ;
    END;
  END LOOP;
END
$own$;
""".replace("OURS_LIST", OURS)


def is_main_login(url: str) -> bool:
    """True when the URL is the server's main login (to set everything up from), False when it is already one of our own logins."""
    return not (urlsplit(url).username or "").startswith("app_")


def _with(url: str, *, user: str | None = None, password: str | None = None, dbname: str | None = None) -> str:
    p = urlsplit(url)
    u = user if user is not None else (p.username or "")
    pw = password if password is not None else (p.password or "")
    host = p.hostname or "localhost"
    netloc = f"{quote(u, safe='')}:{quote(pw, safe='')}@{host}" + (f":{p.port}" if p.port else "")
    path = "/" + (dbname if dbname is not None else p.path.lstrip("/"))
    return urlunsplit((p.scheme, netloc, path, p.query, ""))


def read_settings(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                v = re.sub(r"\s+#.*$", "", v.strip())          # a note after the value is not part of it
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":   # KEY="" is an empty value
                    v = v[1:-1]
                out[k.strip()] = "" if v.startswith("#") else v
    return out


def write_settings(path: Path, values: dict[str, str]) -> None:
    """Sets these keys in the settings file, keeps every other line as it is (no byte-order mark: docker compose reads the file)."""
    raw = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines, seen = raw.splitlines(), set()
    for i, line in enumerate(lines):
        k = line.split("=", 1)[0].strip()
        if "=" in line and k in values:
            lines[i] = f"{k}={values[k]}"
            seen.add(k)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    path.write_text(nl.join(lines) + nl, encoding="utf-8", newline="")


def ensure(main_url: str, settings_file: str = "") -> dict[str, str]:
    """Makes sure of the database, the logins and the ownership; returns each setting's URL. Safe to run any number of times."""
    if not main_url:
        raise RuntimeError("MIGRATION_DATABASE_URL is empty: put the database server's main URL there (deploy/.env), nothing else is needed.")
    if not is_main_login(main_url):
        raise RuntimeError(f"MIGRATION_DATABASE_URL logs in as {urlsplit(main_url).username}, one of the logins this job makes itself. Put the "
                           "database server's MAIN login there (postgres, or the owner login your provider gives); the other URLs are filled in from it.")
    p = urlsplit(main_url)
    admin_db = p.path.lstrip("/")
    settings = Path(settings_file) if settings_file else None
    saved = read_settings(settings) if settings else {}

    with psycopg.connect(_with(main_url, dbname=admin_db or "postgres"), autocommit=True) as c:
        def has(name: str) -> bool:
            return c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is not None
        db = admin_db
        if admin_db in DEFAULT_DBS:
            # ChatDeal's own database when the URL names none (or only the server's default one). An older installation's
            # "salesai" database is kept and used as it is: its data never moves and never starts over empty.
            db = "salesai" if has("salesai") and not has(DEFAULT_NAME) else DEFAULT_NAME
        if not has(db):
            log.info("database %s: creating it", db)
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))

    pw: dict[str, str] = {}
    for role, key in ROLES.items():
        old = urlsplit(saved.get(key, "") or os.environ.get(key, ""))
        pw[role] = old.password if old.username == f"app_{role}" and old.password else secrets.token_hex(16)

    with psycopg.connect(_with(main_url, dbname=db), autocommit=True) as c:
        me = c.execute("SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()
        assert me is not None
        for role in ROLES:
            name = sql.Identifier(f"app_{role}")
            extra = sql.SQL(" BYPASSRLS") if role in BYPASS else sql.SQL("")
            exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (f"app_{role}",)).fetchone()
            try:
                if exists:
                    c.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(name, sql.Literal(pw[role])))
                else:
                    log.info("login app_%s: creating it", role)
                    c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}{}").format(name, sql.Literal(pw[role]), extra))
            except psycopg.errors.InsufficientPrivilege as e:
                why = ("it may not give BYPASSRLS (only a login that has it may)" if role in BYPASS and not exists else
                       "it did not make that login and may not change it")
                raise RuntimeError(f"the login in MIGRATION_DATABASE_URL ({me[0]}) cannot set up app_{role}: {why}. Use the server's main "
                                   f"login (postgres, or the owner login your provider gives) in MIGRATION_DATABASE_URL.") from e
        if not me[1]:
            c.execute(sql.SQL("GRANT app_owner TO {}").format(sql.Identifier(me[0])))      # to hand it what the main login made
        c.execute("GRANT app_system TO app_console")
        d = sql.Identifier(db)
        c.execute(sql.SQL("GRANT CREATE, CONNECT ON DATABASE {} TO app_owner").format(d))
        c.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO app_user, app_pricing, app_system, app_console").format(d))
        c.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(d))
        c.execute("GRANT CREATE, USAGE ON SCHEMA public TO app_owner")
        c.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        c.execute("GRANT USAGE ON SCHEMA public TO app_user, app_pricing, app_system, app_console")
        for schema in SCHEMAS:    # made by migration 0059 (ADR 0087); on a database that has them already, make sure of who may use them
            if c.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,)).fetchone():
                c.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO app_user, app_pricing, app_system, app_console").format(sql.Identifier(schema)))
                c.execute(sql.SQL("REVOKE CREATE ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(schema)))
        for role, (stmt, idle, lock) in TIMEOUTS.items():
            n = sql.Identifier(f"app_{role}")
            c.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(n, sql.Literal(stmt)))
            c.execute(sql.SQL("ALTER ROLE {} SET idle_in_transaction_session_timeout = {}").format(n, sql.Literal(idle)))
            c.execute(sql.SQL("ALTER ROLE {} SET lock_timeout = {}").format(n, sql.Literal(lock)))
        c.execute("ALTER ROLE app_owner SET lock_timeout = '30s'")
        for role in ("user", "pricing"):
            c.execute(sql.SQL("ALTER ROLE {} SET row_security = on").format(sql.Identifier(f"app_{role}")))
        for role in ROLES:
            c.execute(sql.SQL("ALTER ROLE {} SET search_path = " + SEARCH_PATH).format(sql.Identifier(f"app_{role}")))
        try:      # any other login on this database (the main one, a person in psql) finds the tables the same way
            c.execute(sql.SQL("ALTER DATABASE {} SET search_path = " + SEARCH_PATH).format(d))
        except psycopg.errors.InsufficientPrivilege:
            log.warning("could not set the search path on database %s (the main login does not own it); the app's own logins have it", db)
        c.execute(HANDOVER)

    urls = {key: _with(main_url, user=f"app_{role}", password=pw[role], dbname=db) for role, key in ROLES.items()}
    if settings is not None:
        changed = {k: v for k, v in urls.items() if saved.get(k) != v}
        if changed:
            try:
                write_settings(settings, changed)
                log.info("saved the database logins in the settings file: %s", ", ".join(sorted(changed)))
            except OSError as e:
                log.warning("could not save the database logins in the settings file (%s): run the one command", e)
    os.environ.update(urls)
    os.environ["MIGRATION_DATABASE_URL"] = urls["SCHEMA_OWNER_DATABASE_URL"]     # the tables are made by the schema owner
    return urls
