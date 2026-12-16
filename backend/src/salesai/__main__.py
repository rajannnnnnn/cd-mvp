"""Process entrypoint. One build artifact, several roles selected by configuration:
    python -m salesai [api|ingress|web|admin|worker|scheduler|migrate|all]
    python -m salesai admin-enroll [--admin 1|2] [--new-secret | --show | --check CODE]  (show an admin's authenticator as a QR code, or make a new secret for the settings; ADR 0085)
Every role exposes /healthz and /readyz; migrations are a separate one-off step."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import sys
from typing import TYPE_CHECKING, Any

import uvicorn
from fastapi import FastAPI

from salesai.config import get_settings
from salesai.obs import setup_logging

if TYPE_CHECKING:
    from salesai.runtime import Runtime

log = logging.getLogger("salesai")


def health_app(rt: Runtime, role: str) -> FastAPI:
    from salesai.api.routes import system
    app = FastAPI(title=f"salesai-{role}", docs_url=None, openapi_url=None)
    app.state.rt = rt
    app.include_router(system.system)
    return app


def _print_enrolment(secret: str, account: str, *, headline: str) -> None:
    import sys

    from salesai.modules.auth import totp
    from salesai.modules.auth.admin import ISSUER
    from salesai.qr import printable_qr
    uri = totp.provisioning_uri(secret, account, ISSUER)
    NL = chr(10)
    print(f"{NL}{headline}{NL}Scan this with an authenticator app (Google Authenticator, Authy, 1Password...):{NL}")  # noqa: T201
    print(printable_qr(uri, sys.stdout.encoding))  # noqa: T201
    print(f"Cannot scan? Type this key in instead (time-based, 6 digits):  {secret}{NL}{uri}{NL}")  # noqa: T201


def _admin_env(n: int, part: str) -> str:
    import os
    return os.environ.get(f"ADMIN_{n}_{part}", "").strip()


def _admin_account(n: int) -> str:
    """How the authenticator app names the entry: the admin's username and email, so two admins on one phone (or one app) are told apart."""
    user, email = _admin_env(n, "USERNAME"), _admin_env(n, "EMAIL")
    return f"{user} ({email})" if user and email else (user or email or _admin_env(n, "PHONE") or f"admin {n}")


def admin_new_secret(n: int = 1) -> None:
    """Make a fresh authenticator secret for admin `n` to put in the deployment's settings (ADR 0056, 0085). It is printed once and stored nowhere:
    whoever holds the `.env` holds it. Needs no database and no other setting."""
    from salesai.modules.auth import totp
    secret = totp.new_secret()
    _print_enrolment(secret, _admin_account(n), headline=f"A new authenticator secret for admin {n}. It is stored nowhere: put it in deploy/.env and restart the console.")
    NL = chr(10)
    print(f"Put this line in deploy/.env:{NL}ADMIN_{n}_TOTP_SECRET={secret}{NL}Keep a copy of the key in a password manager or print it and lock it away: with it, a lost phone is not a lost console.{NL}")  # noqa: T201


def admin_show(n: int = 1) -> int:
    """For the deployment (ADR 0080): show the QR code for admin `n`'s secret this console runs with, read from its own settings. Needs no database
    and changes nothing: no session ends, no trusted browser is forgotten."""
    secret = _admin_env(n, "TOTP_SECRET")
    if not secret:
        print(f"ADMIN_{n}_TOTP_SECRET is not set in this container")  # noqa: T201
        return 1
    who = _admin_env(n, "USERNAME") or f"admin {n}"
    _print_enrolment(secret, _admin_account(n), headline=f"Set up the console's second factor for admin {n} ({who}): the authenticator.")
    return 0


def admin_check(code: str, n: int = 1) -> int:
    """For the deployment: 0 when `code` is the authenticator's current code for admin `n`'s secret, else 1. Proves that admin's phone holds the
    right secret before the deployment is called done. Changes nothing (a sign-in still needs its own, later code)."""
    import time

    from salesai.modules.auth import totp
    secret = _admin_env(n, "TOTP_SECRET")
    return 0 if secret and totp.verify(secret, code.strip(), now=time.time()) is not None else 1


async def admin_unblock(network: str) -> int:
    """Run on the server (ADR 0091): lift the console sign-in block on one network, e.g. 203.0.113.0/24 (the security alert mail names it)."""
    from salesai.runtime import Runtime

    rt = await Runtime.create(get_settings())
    try:
        lifted = await rt.admin_auth.unblock_from_server(network)
    finally:
        await rt.close()
    print(f"The block on {network} is lifted." if lifted else f"{network} is not blocked.")  # noqa: T201
    return 0 if lifted else 1


async def admin_enroll(n: int = 1) -> None:
    """Run on the server (ADR 0056, 0085). Shows the QR code for admin `n`'s authenticator secret in the deployment's settings, to add to a phone, and
    starts that admin's sign-in state afresh: their console sessions end and their trusted browsers are forgotten (the other admin is untouched). The
    secret, the username, the number and the email are settings; this command changes none of them and stores nothing secret."""
    from salesai.modules.auth.admin import admin_by_slot, enroll_admin
    from salesai.runtime import Runtime

    s = get_settings()
    rt = await Runtime.create(s)
    try:
        secret = await enroll_admin(rt.db, s, n)
    finally:
        await rt.close()
    a = admin_by_slot(s, n)
    assert a is not None
    _print_enrolment(secret, f"{a.username} ({a.email})", headline=f"The authenticator for admin {n}: {a.username} ({a.phone}, {a.email}).")
    print(f"The next sign-in by {a.username} from any browser is a first one: it asks for a WhatsApp code and an email code too. Their console sessions were signed out.")  # noqa: T201


async def _startup_checks(s: Any, role: str) -> None:
    """A container checks what it depends on before it starts: the database (every login, every migration, every table), and, for its
    role, the model, S3, Meta or the simulator, the alert route. Real calls, nothing skipped. One fails: it says what and exits, and Docker
    starts it again later, so it comes up by itself once the problem is fixed. Never half-working (founder, 11 Dec 2026)."""
    if not s.startup_checks:
        return
    from salesai.doctor import render, verify
    text, code = render(await verify(s))
    print(text, flush=True)
    if code != 0:
        log.error("start-up checks failed for %s: not starting (see above)", role)
        raise SystemExit(1)


async def run(role: str) -> None:
    s = get_settings()
    setup_logging(s.log_level)
    from salesai.envcheck import advisories
    for note in advisories(s):
        log.warning("setting not set (optional): %s", note)
    if role == "migrate":
        from salesai.migrate import run_migrations
        done = run_migrations(s.migration_database_url)
        log.info("migrations applied: %s", done or "none (up to date)")
        await _startup_checks(s, role)
        return
    await _startup_checks(s, role)

    from salesai.api.app import create_app
    from salesai.runtime import Runtime
    from salesai.scheduler import Scheduler

    rt = await Runtime.create(s)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):      # Windows event loops cannot register signal handlers; Ctrl+C then ends the process directly
            loop.add_signal_handler(sig, stop.set)

    tasks: list[asyncio.Task[None]] = []
    servers: list[uvicorn.Server] = []

    def serve(app: FastAPI) -> None:
        server = uvicorn.Server(uvicorn.Config(app, host=s.http_host, port=s.http_port, log_config=None, access_log=False, proxy_headers=True))
        servers.append(server)
        tasks.append(asyncio.create_task(server.serve()))

    if role in ("api", "ingress", "web", "admin", "all"):
        serve(create_app(rt, role))
    elif role in ("worker", "scheduler"):
        serve(health_app(rt, role))
    if rt.waker is not None and role in ("worker", "scheduler", "all"):
        await rt.waker.start()                  # ADR 0074: hand-offs are event-driven from here on
    if role in ("worker", "all"):
        runner = rt.worker()
        tasks.append(asyncio.create_task(runner.run(stop)))
    if role in ("scheduler", "all"):
        tasks.append(asyncio.create_task(Scheduler(rt).run(stop)))
    from salesai.heartbeat import Heartbeat, unit_name
    tasks.append(asyncio.create_task(Heartbeat(rt.db, unit_name(role, s), role, s.heartbeat_every_s).run(stop)))   # ADR 0046
    from salesai.logsummary import startup_line
    log.info("%s", startup_line(s, role))
    await stop.wait()
    for sv in servers:
        sv.should_exit = True
    await asyncio.gather(*tasks, return_exceptions=True)
    await rt.close()


def _dispatch(args: list[str]) -> int:
    """Runs the command; returns the exit code. The role comes from the command (api, worker, migrate ...), so settings are checked for that role."""
    import os
    if args[:1] == ["admin-enroll"]:
        usage = ("Usage: python -m salesai admin-enroll [--admin 1|2] [--new-secret | --show | --check CODE | --unblock NETWORK]   (each admin's username, number, email and "
                 "authenticator secret are settings, ADMIN_1_* and ADMIN_2_*; nothing is typed)")
        rest, n = args[1:], 1
        if "--admin" in rest:
            i = rest.index("--admin")
            if i + 1 >= len(rest) or rest[i + 1] not in ("1", "2"):
                print(usage + " There are at most two admins: --admin 1 or --admin 2.")  # noqa: T201
                return 2
            n, rest = int(rest[i + 1]), rest[:i] + rest[i + 2:]
        if len(rest) == 2 and rest[0] == "--unblock":            # lift a console network block (ADR 0091): one admin, or nobody can reach the console
            os.environ["ROLE"] = "admin"
            return asyncio.run(admin_unblock(rest[1]))
        if rest == ["--new-secret"]:
            admin_new_secret(n)
            return 0
        if rest == ["--show"]:
            return admin_show(n)
        if len(rest) == 2 and rest[0] == "--check":
            return admin_check(rest[1], n)
        if rest:
            print(usage)  # noqa: T201
            return 2
        os.environ["ROLE"] = "admin"
        asyncio.run(admin_enroll(n))
        return 0
    if args[:1] == ["mail-preview"]:
        from pathlib import Path

        from salesai.mailpreview import build
        files = build(Path(args[1] if len(args) > 1 else "mail-preview"))
        print(f"Wrote {len(files)} files. Open {files[-1]} in a browser.")
        return 0
    if args[:1] == ["doctor"]:
        from salesai.doctor import render, run_checks
        extra = [a for a in args[1:] if not a.startswith("--")]
        if extra:
            os.environ["ROLE"] = extra[0]
        elif "ROLE" not in os.environ:
            print("Tip: tell the doctor which part to check, e.g.  python -m salesai doctor worker   (api, worker, ingress, admin, scheduler, migrate).\n")
        text, code = render(asyncio.run(run_checks(get_settings(), send_mail="--send-test-mail" in args, deploy="--deploy" in args)))   # --deploy: what a deployment needs, every check real and none skippable
        print(text)
        return code
    role = args[0] if args else os.environ.get("ROLE", "all")
    os.environ["ROLE"] = role
    if role == "migrate":
        from salesai.dbsetup import ensure          # every run, always: the database, then the logins, then (below) the tables (ADR 0072)
        ensure(os.environ.get("MIGRATION_DATABASE_URL", ""), os.environ.get("SETTINGS_FILE", ""))
    asyncio.run(run(role))
    return 0


def main() -> None:
    if sys.platform == "win32":     # psycopg's async mode cannot use Windows' default Proactor event loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    import os

    from salesai.envcheck import explain
    args = sys.argv[1:]
    try:
        code = _dispatch(args)
    except SystemExit:
        raise
    except KeyboardInterrupt:
        code = 130
    except Exception as e:  # noqa: BLE001 - one place that turns any start-up failure into a plain message and an exit code
        print(explain(e, os.environ.get("ROLE") or (args[0] if args else "")), file=sys.stderr)
        if os.environ.get("LOG_LEVEL", "").upper() == "DEBUG":
            import traceback
            traceback.print_exc()
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
