"""Sign-in to the console (ADR 0028; the sign-in flow is ADR 0047, now ADR 0091; session records are ADR 0048; the identity in the environment is
ADR 0056; two admins is ADR 0085). The product signs shop owners in with a WhatsApp code, which is right for them and not enough here:

  * There are one or two admins, and each is four deployment settings (`ADMIN_n_USERNAME`, `_PHONE`, `_EMAIL`, `_TOTP_SECRET`, n = 1 or 2), never a
    database fact. No API, screen or database value can add, change or replace an admin; the database refuses a third (migration 0057).
  * ADR 0091: the admin types their EMAIL. The codes this sign-in needs are decided then, once: the authenticator always; a WhatsApp and an email
    code when the risk levels ask (a new browser or network, the first sign-in, wrong codes). All are typed on one screen. Any email gets the same
    answer, and the admin's name shows only after the authenticator code is right, so the screen never tells which emails are admins.
  * Any wrong code makes that sign-in need all three; the right ones are kept. Three failed attempts within 15 minutes from one network block that
    network (only the OTHER admin can unblock it; with one admin it lifts after 24 hours or by a server command); five for one admin within an hour
    ask for all three codes and a growing wait (never a lock); ten networks failing within an hour ask everyone for all three. Every suspicious
    event is audited and mailed as a security alert (SECURITY_ALERT_EMAIL_*), never with a code.
  * Every session records where it came from, on what, and how it was proven. Each admin sees their own sessions and, read-only, the other admin's
    live ones; ending a session needs a fresh authenticator code.

Tokens are signed with `ADMIN_JWT_SECRET`, which the public application does not hold. There is no refresh: a session ends at its fixed lifetime and is
extended only by another fresh authenticator code. Enrolment is a command run on the server (it prints a QR code), never a web page."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import jwt

from salesai.alerts import raise_alert
from salesai.config import Settings
from salesai.db import Database, jsonb
from salesai.modules.auth import totp
from salesai.modules.auth.device import (  # noqa: F401
    ClientInfo,
    clean_geo,
    describe_device,
    network_of,
    where_label,
)
from salesai.modules.auth.service import AuthError, AuthService, Principal
from salesai.modules.mail import render as render_mail
from salesai.modules.tenants import platform_audit
from salesai.phone import wa_id

log = logging.getLogger("salesai.admin")
AUDIENCE = "chatdeal-admin"
TICKET_S = 600                                       # the whole one-screen sign-in, codes included
HOUR = timedelta(hours=1)
NET_FAILS = 3                                        # failed attempts from one network ...
NET_WINDOW = timedelta(minutes=15)                   # ... within this long block that network (ADR 0091)
ADMIN_FAILS_HOUR = 5                                 # failed attempts for one admin within an hour: all three codes and a growing wait
WIDE_NETWORKS = 10                                   # networks failing within an hour: all three codes for everyone
BLOCK_ONE_ADMIN = timedelta(hours=24)                # with one admin nobody else can unblock: the block lifts by itself
SENDS_PER_HOUR = 10                                  # codes one admin can be sent per hour (they can be asked for before the authenticator)
MAX_DEVICES = 5           # browsers that can be trusted at once, per admin
SEEN_EVERY_S = 60         # a session's "last used" is written at most this often
ISSUER = "ChatDeal Admin"
WRONG = "That code is wrong or has expired."
CHANNELS = ("whatsapp", "email")           # the out-of-band proofs: a code to the admin's WhatsApp, a code to the admin's email
NEEDS = {"routine": 0, "elevated": 1, "high": 2}     # how many different channels each risk level must prove (ADR 0056)
HIGH_REASONS = {"first_sign_in", "wrong_codes", "many_wrong_codes", "wide_attack"}      # any of these makes a login high-risk; so does a new browser together with a new network
RESEND_S = 30                                        # the wait before another code is sent on the same channel
EMAIL_CODE_MINUTES = 10
EMAIL_CODE_TRIES = 5
MAX_ADMINS = 2                                       # ADR 0085: never more; the settings, ensure_admins and the database all refuse a third
_DECOY_SECRET = "A" * 32                             # an unknown username still costs one code check, so its answer takes as long as a wrong code


@dataclass(frozen=True)
class AdminIdentity:
    """One console admin, exactly as the deployment's settings describe them (ADR 0085). Nothing here comes from the database."""
    slot: int                      # 1 or 2: which ADMIN_n_* settings
    username: str
    phone: str
    email: str
    secret: str = field(repr=False)

    @property
    def label(self) -> str:
        """The name on every audit line this admin causes."""
        return f"admin:{self.username}"


def configured_admins(settings: Settings) -> list[AdminIdentity]:
    """The admins the deployment names: admin 1, and admin 2 when all four of its settings are set. Never more than two."""
    out: list[AdminIdentity] = []
    for n in range(1, MAX_ADMINS + 1):
        vals = [str(getattr(settings, f"admin_{n}_{p}", "") or "") for p in ("username", "phone", "email", "totp_secret")]
        if all(vals):
            out.append(AdminIdentity(n, vals[0], vals[1], vals[2], vals[3]))
    return out


def admin_by_slot(settings: Settings, slot: int) -> AdminIdentity | None:
    return next((a for a in configured_admins(settings) if a.slot == slot), None)


def admin_by_username(settings: Settings, username: str | None) -> AdminIdentity | None:
    name = (username or "").strip().lower()
    return next((a for a in configured_admins(settings) if name and a.username == name), None)      # a username is not a secret


def admin_by_email(settings: Settings, email: str | None) -> AdminIdentity | None:
    e = (email or "").strip().lower()
    return next((a for a in configured_admins(settings) if e and a.email.strip().lower() == e), None)


_NAMES = {"authenticator": "authenticator code", "whatsapp": "WhatsApp code", "email": "email code"}


def _wrong_message(which: list[str]) -> str:
    """Which codes were wrong, so only those are typed again (the right ones are kept on the ticket)."""
    names = [_NAMES.get(w, w) for w in which]
    said = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"The {said} {'is' if len(names) == 1 else 'are'} wrong or expired. All three codes are now needed for this sign-in."


def _risk(reasons: list[str]) -> str:
    """How much proof this login must give (ADR 0056). Routine: the authenticator alone. Elevated: plus one code (WhatsApp or email). High: plus both."""
    if not reasons:
        return "routine"
    if HIGH_REASONS & set(reasons) or {"new_device", "new_network"} <= set(reasons):
        return "high"
    return "elevated"


def identity_fingerprint(admin: AdminIdentity) -> str:
    """A short hash of the four settings that are this admin. A session carries it, so it ends the moment any of them changes in the deployment."""
    raw = "|".join([str(admin.slot), admin.username, admin.phone, admin.email.lower(), admin.secret])
    return hashlib.sha256(b"chatdeal-admin-identity|" + raw.encode()).hexdigest()[:24]


def _device_hash(token: str) -> str:
    return hashlib.sha256(b"chatdeal-admin-device|" + token.encode()).hexdigest()


def _ctx(info: ClientInfo) -> dict[str, Any]:
    """What goes on the audit trail about where a request came from."""
    return {"ip": info.ip, "device": describe_device(info.user_agent), "where": where_label(info.ip, info.geo), "user_agent": (info.user_agent or "")[:300]}


def _admin_1_required(settings: Settings) -> list[AdminIdentity]:
    admins = configured_admins(settings)
    if not admins or admins[0].slot != 1:
        raise ValueError("ADMIN_1_USERNAME, ADMIN_1_PHONE, ADMIN_1_EMAIL and ADMIN_1_TOTP_SECRET are deployment settings: admin 1 is required (ADR 0085)")
    return admins


async def ensure_admins(db: Database, settings: Settings) -> dict[int, uuid.UUID]:
    """Make the database match the deployment's admins (idempotent): an account and a state row for each, both operators; every other operator is
    demoted and every other state row deleted. Demoting happens before promoting, so the database's two-operator limit (migration 0057) holds at every
    step. Nothing secret is written. A new or restored database needs nothing else. Returns {slot: account id}."""
    admins = _admin_1_required(settings)
    ids: dict[int, uuid.UUID] = {}
    async with db.console_tx() as c:
        await c.execute("SELECT pg_advisory_xact_lock(hashtext('chatdeal-console-admins'))")     # two console processes starting at once agree
        for a in admins:
            await c.execute("INSERT INTO accounts (phone, name) VALUES (%s,%s) ON CONFLICT (phone) DO NOTHING", (a.phone, a.username))
            acct = await (await c.execute("SELECT id, status FROM accounts WHERE phone=%s", (a.phone,))).fetchone()
            assert acct is not None
            if acct["status"] != "active":
                raise ValueError(f"admin {a.slot}'s account ({a.username}) is blocked; unblock it in the database first")
            ids[a.slot] = uuid.UUID(str(acct["id"]))
        keep = list(ids.values())
        await c.execute("UPDATE accounts SET platform_role = NULL WHERE platform_role = 'operator' AND NOT (id = ANY(%s))", (keep,))
        await c.execute("DELETE FROM admin_credentials WHERE NOT (account_id = ANY(%s))", (keep,))
        await c.execute("UPDATE accounts SET platform_role = 'operator' WHERE id = ANY(%s) AND platform_role IS DISTINCT FROM 'operator'", (keep,))
        for a in admins:
            await c.execute(
                """INSERT INTO admin_credentials (account_id, slot, username) VALUES (%s,%s,%s)
                   ON CONFLICT (account_id) DO UPDATE SET slot = EXCLUDED.slot, username = EXCLUDED.username""", (ids[a.slot], a.slot, a.username))
    return ids


async def enroll_admin(db: Database, settings: Settings, slot: int = 1) -> str:
    """Start one admin's sign-in state afresh: that admin's console sessions end, their trusted browsers are forgotten, counters and the lock are
    cleared, and their next sign-in is a first one. The other admin is untouched. Returns that admin's authenticator secret from the deployment's
    settings (to put in a new phone); nothing is stored."""
    admin = admin_by_slot(settings, slot)
    if admin is None:
        raise ValueError(f"ADMIN_{slot}_USERNAME, ADMIN_{slot}_PHONE, ADMIN_{slot}_EMAIL and ADMIN_{slot}_TOTP_SECRET must all be set to enrol admin {slot} (ADR 0085)")
    ids = await ensure_admins(db, settings)
    acct_id = ids[slot]
    async with db.console_tx() as c:
        await c.execute(
            """UPDATE admin_credentials SET enrolled_at = now(), last_used_step = 0, failed_attempts = 0, locked_until = NULL, failed_since_login = 0,
                   last_failed_at = NULL, last_login_at = NULL, last_login_ip = NULL, was_locked = false, trusted_devices = '[]', totp_secret_enc = NULL
               WHERE account_id = %s""", (acct_id,))
        await c.execute("UPDATE admin_sessions SET revoked_at = now(), ended_reason = 'enrolment' WHERE revoked_at IS NULL AND account_id = %s", (acct_id,))
        await platform_audit(c, actor_account_id=acct_id, actor_label=admin.label, action="admin.enrolled", business_id=None, detail={"admin": slot})
    return admin.secret


@dataclass
class AdminSession:
    access_token: str
    expires_in: int
    role: str = "operator"


@dataclass
class SignIn:
    """What a sign-in attempt came to: a session, or (when it looked risky) a ticket that needs more codes too."""
    session: AdminSession | None = None
    ticket: AdminSession | None = None
    reason: str | None = None          # why more proof is needed (shown to the admin only after the authenticator passed)
    device_token: str | None = None    # the trusted-browser token to keep in a cookie after a full sign-in
    risk: str | None = None            # elevated | high
    needs: int = 0                     # how many more different codes (WhatsApp, email) the ticket still needs
    channels: list[str] = field(default_factory=list)   # the channels still usable
    done: list[str] = field(default_factory=list)       # the channels already proven
    authenticator_ok: bool = False                     # the authenticator code was right (kept; not typed again)
    name: str | None = None                            # the admin's name: shown only once the authenticator code was right


class AdminAuth:
    def __init__(self, db: Database, settings: Settings, auth: AuthService, *, clock: Callable[[], float] = time.time,
                 deliver: Callable[[EmailMessage], str | None] | None = None):
        self.db, self.s, self.auth, self.clock = db, settings, auth, clock
        self.deliver = deliver               # sends the emailed sign-in code (the console is the one part that sends mail on its own request path)

    # ------------------------------------------------------------------ small helpers
    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.clock(), UTC)

    def _token(self, acct_id: uuid.UUID, sid: uuid.UUID, role: str, ttl: int, admin: AdminIdentity) -> str:
        now = int(self.clock())
        return jwt.encode({"sub": str(acct_id), "sid": str(sid), "role": role, "usr": admin.username, "aud": AUDIENCE, "typ": "admin", "iat": now, "exp": now + ttl},
                          self.s.admin_jwt_secret, algorithm="HS256")

    def admins(self) -> list[AdminIdentity]:
        return configured_admins(self.s)

    async def _account(self, admin: AdminIdentity) -> uuid.UUID | None:
        """The admin's account, as the deployment's settings name it. Their account and state row are created here if the database does not have
        them yet (a new or restored database). Nobody else exists."""
        s = self.s
        if not s.admin_jwt_secret or s.otp_accept_any:
            return None
        sql = """SELECT a.id FROM accounts a JOIN admin_credentials k ON k.account_id = a.id
                 WHERE a.phone=%s AND a.platform_role='operator' AND a.status='active' AND k.slot=%s AND k.username=%s"""
        args = (admin.phone, admin.slot, admin.username)
        async with self.db.console_tx() as c:
            row = await (await c.execute(sql, args)).fetchone()
        if row is None:
            await ensure_admins(self.db, s)
            async with self.db.console_tx() as c:
                row = await (await c.execute(sql, args)).fetchone()
        return uuid.UUID(str(row["id"])) if row else None

    def admin_of(self, principal: Principal) -> AdminIdentity:
        """The configured admin a session belongs to (authenticate already proved it); anything else is refused."""
        admin = admin_by_username(self.s, principal.username)
        if admin is None:
            raise AuthError("invalid_token", "Invalid credentials.")
        return admin

    async def _audit(self, action: str, account_id: uuid.UUID | None, detail: dict[str, Any] | None = None, who: AdminIdentity | None = None) -> None:
        async with self.db.console_tx() as c:
            await platform_audit(c, actor_account_id=account_id, actor_label=who.label if who else "admin", action=action, business_id=None, detail=detail)

    async def _alert(self, severity: str, kind: str, message: str, detail: dict[str, Any], dedup_key: str) -> None:
        try:
            async with self.db.console_tx() as c:
                await raise_alert(c, severity, kind, message, dedup_key=dedup_key, detail=detail)
        except Exception:  # noqa: BLE001 - a failing alert must never turn a refused sign-in into a crash
            log.exception("could not raise the console sign-in alert")

    # ------------------------------------------------------------------ the sign-in (ADR 0091): the email, then every code on one screen
    async def start(self, email: str, info: ClientInfo, device: str | None) -> SignIn:
        """The email. Decides, once, which codes this sign-in needs (the authenticator always; WhatsApp and email by the risk levels) and returns a
        ticket for them. Any email gets the same kind of answer, so this screen never tells which emails are admins."""
        await self._refuse_if_blocked(info)
        admin = admin_by_email(self.s, email)
        acct = await self._account(admin) if admin is not None else None
        if admin is None or acct is None:
            return self._decoy()
        reasons = await self._suspicion(acct, info.ip, device)
        risk = _risk(reasons)
        ticket, row = await self._ticket(admin, acct, info, risk, reasons)
        await self._audit("admin.sign_in_started", acct, {"reasons": reasons, "risk": risk, "needs": NEEDS[risk], **_ctx(info)}, admin)
        return self._progress(ticket, row, admin)

    def _decoy(self) -> SignIn:
        """The answer for an email that is no admin: a ticket that looks like a high-risk one (all three codes) and that no code will ever open."""
        now = int(self.clock())
        tok = jwt.encode({"sub": str(uuid.uuid4()), "sid": str(uuid.uuid4()), "role": "admin_ticket", "usr": "", "decoy": True, "aud": AUDIENCE, "typ": "admin",
                          "iat": now, "exp": now + TICKET_S}, self.s.admin_jwt_secret or "unset", algorithm="HS256")
        return SignIn(ticket=AdminSession(tok, TICKET_S, "admin_ticket"), risk="high", needs=NEEDS["high"], channels=list(CHANNELS), done=[])

    async def _suspicion(self, acct_id: uuid.UUID, ip: str | None, device: str | None) -> list[str]:
        """Why this sign-in needs more than the authenticator, most important first. Empty = routine."""
        now = self._now()
        async with self.db.console_tx() as c:
            k = await (await c.execute("SELECT * FROM admin_credentials WHERE account_id=%s", (acct_id,))).fetchone()
            mine = await self._count(c, "SELECT count(*) AS n FROM admin_sign_in_failures WHERE account_id=%s AND at > %s", (acct_id, now - HOUR))
            nets = await self._count(c, "SELECT count(DISTINCT network) AS n FROM admin_sign_in_failures WHERE at > %s", (now - HOUR,))
        assert k is not None
        reasons: list[str] = []
        if k["last_login_at"] is None:
            reasons.append("first_sign_in")
        elif not self._trusted(k["trusted_devices"], device):
            reasons.append("new_device")
        if k["failed_since_login"] > 0:
            reasons.append("wrong_codes")
        if mine >= ADMIN_FAILS_HOUR:
            reasons.append("many_wrong_codes")
        if nets >= WIDE_NETWORKS:
            reasons.append("wide_attack")
        if k["was_locked"]:
            reasons.append("locked")
        if k["last_login_ip"] is not None and network_of(ip) != network_of(k["last_login_ip"]):
            reasons.append("new_network")
        return reasons

    @staticmethod
    async def _count(c: Any, sql: str, args: tuple[Any, ...]) -> int:
        row = await (await c.execute(sql, args)).fetchone()
        return int((row or {}).get("n") or 0)

    def _progress(self, ticket: AdminSession, row: dict[str, Any], admin: AdminIdentity | None = None) -> SignIn:
        """Where a ticket stands: which codes are still needed, which are proven. The admin's name only once the authenticator code was right."""
        proofs = [p for p in (row["proofs"] or "").split(",") if p]
        done = [p for p in proofs if p in CHANNELS]
        left = max(int(row["needs"] or 0) - len(done), 0)
        secs = max(int((row["expires_at"] - self._now()).total_seconds()), 0)
        auth_ok = "authenticator" in proofs
        return SignIn(ticket=AdminSession(ticket.access_token, secs, "admin_ticket"), reason=None, risk=row["risk"], needs=left,
                      channels=[c for c in CHANNELS if c not in done] if left else [], done=done, authenticator_ok=auth_ok,
                      name=admin.username if (auth_ok and admin is not None) else None)

    def _trusted(self, devices: list[dict[str, str]], token: str | None) -> bool:
        if not token:
            return False
        h = _device_hash(token)
        oldest = self._now() - timedelta(days=self.s.admin_device_trust_days)
        return any(d["h"] == h and datetime.fromisoformat(d["at"]) > oldest for d in devices)

    async def _ticket(self, admin: AdminIdentity, acct_id: uuid.UUID, info: ClientInfo, risk: str, reasons: list[str]) -> tuple[AdminSession, dict[str, Any]]:
        sid = uuid.uuid4()
        async with self.db.console_tx() as c:
            row = await (await c.execute(
                """INSERT INTO admin_sessions (id, account_id, stage, ip, expires_at, risk, reasons, needs, proofs, identity, geo, city, region, language, user_agent, device_label)
                   VALUES (%s,%s,'ticket',%s,%s,%s,%s,%s,'',%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (sid, acct_id, info.ip, self._now() + timedelta(seconds=TICKET_S), risk, ",".join(reasons), NEEDS[risk], identity_fingerprint(admin), info.geo, info.city,
                 info.region, info.language, (info.user_agent or "")[:300], describe_device(info.user_agent)))).fetchone()
        assert row is not None
        return AdminSession(self._token(acct_id, sid, "admin_ticket", TICKET_S, admin), TICKET_S, "admin_ticket"), dict(row)

    async def _complete(self, admin: AdminIdentity, acct_id: uuid.UUID, info: ClientInfo, device: str | None, *, method: str, reason: str | None,
                        risk: str = "routine") -> SignIn:
        """A fully proven sign-in: start the session (recording where it came from and every proof used), reset the suspicion counters and trust this
        browser (a new token, or the same one renewed). A sign-in from a new network or browser raises a security alert."""
        now = self._now()
        oldest = now - timedelta(days=self.s.admin_device_trust_days)
        async with self.db.console_tx() as c:
            k = await (await c.execute("SELECT trusted_devices, last_login_ip FROM admin_credentials WHERE account_id=%s FOR UPDATE", (acct_id,))).fetchone()
            assert k is not None
            before = network_of(k["last_login_ip"])         # judged before this sign-in becomes the "last" one
            usual_network = None if before is None else before == network_of(info.ip)
            devices = [d for d in k["trusted_devices"] if datetime.fromisoformat(d["at"]) > oldest]
            known = next((d for d in devices if device and d["h"] == _device_hash(device)), None)
            if known is not None:
                known["at"] = now.isoformat()
                token = device
            else:
                token = secrets.token_urlsafe(32)
                devices.append({"h": _device_hash(token), "at": now.isoformat()})
                devices = sorted(devices, key=lambda d: d["at"])[-MAX_DEVICES:]
            assert token is not None
            await c.execute(
                """UPDATE admin_credentials SET failed_since_login = 0, was_locked = false, last_login_at = %s, last_login_ip = %s, trusted_devices = %s
                   WHERE account_id=%s""", (now, info.ip, jsonb(devices), acct_id))
        session, sid = await self._start_session(admin, acct_id, info, _device_hash(token)[:16], method, reason, usual_network, risk)
        ctx = _ctx(info)
        await self._audit("admin.signed_in", acct_id, {"new_browser": known is None, "method": method, "risk": risk, "reason": reason, "session": str(sid), **ctx}, admin)
        if risk != "routine" and reason != "first_sign_in":
            await self._alert("high", "admin_new_sign_in", f"Console sign-in by {admin.username} judged {risk} risk ({(reason or '').replace('_', ' ')}), proven by {method.replace('+', ' + ')}: {ctx['device']}, {ctx['where']}",
                              {"risk": risk, "reason": reason, "method": method, "session": str(sid), "admin": admin.username, **ctx}, str(sid))
        return SignIn(session=session, device_token=token)

    # ------------------------------------------------------------------ the ticket: codes to the admin's own WhatsApp and email, and the check
    def _claims(self, ticket: str) -> dict[str, Any]:
        bad = AuthError("invalid_token", "Invalid credentials.")
        try:
            claims: dict[str, Any] = jwt.decode(ticket, self.s.admin_jwt_secret or "unset", algorithms=["HS256"], audience=AUDIENCE,
                                                options={"require": ["exp", "sub", "sid", "aud"], "verify_exp": False})
        except (jwt.PyJWTError, ValueError, KeyError):
            raise bad from None
        if claims.get("typ") != "admin" or claims.get("role") != "admin_ticket":
            raise bad
        if claims["exp"] <= self.clock():
            raise AuthError("token_expired", "This sign-in took too long. Start again with your email.")
        return claims

    async def _open(self, ticket: str) -> tuple[dict[str, Any], AdminIdentity, uuid.UUID] | None:
        """The ticket's row and admin; None for the answer given to an email that is no admin."""
        if self._claims(ticket).get("decoy"):
            return None
        claims, row = await self._load(ticket, "ticket")
        admin = admin_by_username(self.s, str(claims.get("usr") or ""))
        acct = await self._account(admin) if admin is not None else None
        if admin is None or acct is None or str(acct) != claims["sub"] or row["identity"] != identity_fingerprint(admin):
            raise AuthError("invalid_token", "Invalid credentials.")
        return row, admin, acct

    async def ticket_status(self, ticket: str) -> SignIn:
        """Where a sign-in stands, so a page refresh in the middle of it loses nothing. Sends nothing."""
        t = await self._open(ticket)
        if t is None:
            secs = max(int(self._claims(ticket)["exp"] - self.clock()), 0)
            return SignIn(ticket=AdminSession(ticket, secs, "admin_ticket"), risk="high", needs=NEEDS["high"], channels=list(CHANNELS), done=[])
        row, admin, _ = t
        return self._progress(AdminSession(ticket, 0, "admin_ticket"), row, admin)

    async def send_code(self, ticket: str, channel: str, info: ClientInfo) -> int:
        """Send one code, on one channel, to the admin the ticket belongs to (their own number or email, never the other admin's). For an email that
        is no admin nothing is sent and the answer is the same. Limited per ticket and per admin. Returns the seconds to wait before asking again."""
        await self._refuse_if_blocked(info)
        if channel not in CHANNELS:
            raise AuthError("invalid_channel", "Choose WhatsApp or email.", 422)
        t = await self._open(ticket)
        if t is None:
            return RESEND_S
        row, admin, acct = t
        done = [p for p in (row["proofs"] or "").split(",") if p in CHANNELS]
        if channel in done or len(done) >= int(row["needs"] or 0):
            raise AuthError("already_done", "That check is already done.", 409)
        last = (row["sent"] or {}).get(channel)
        if last and (self._now() - datetime.fromisoformat(last)).total_seconds() < RESEND_S:
            raise AuthError("slow_down", "Wait a moment before asking for another code.", 429)
        async with self.db.console_tx() as c:          # codes can be asked for before the authenticator is checked: a cap per admin
            n = await self._count(c, "SELECT count(*) AS n FROM platform_audit_log WHERE action='admin.step_up_code_sent' AND actor_account_id=%s AND created_at > %s",
                                  (acct, self._now() - HOUR))
        if n >= SENDS_PER_HOUR:
            raise AuthError("slow_down", "Too many codes were asked for in the last hour. Try again later.", 429)
        if channel == "whatsapp":
            await self.auth.request_otp(admin.phone, info.ip)
        else:
            await self._send_email_code(admin, acct, row["id"], info)
        async with self.db.console_tx() as c:
            await c.execute("UPDATE admin_sessions SET sent = sent || jsonb_build_object(%s::text, %s::text) WHERE id=%s", (channel, self._now().isoformat(), row["id"]))
        await self._audit("admin.step_up_code_sent", acct, {"channel": channel, **_ctx(info)}, admin)
        return RESEND_S

    async def _send_email_code(self, admin: AdminIdentity, acct_id: uuid.UUID, ticket_id: uuid.UUID, info: ClientInfo) -> None:
        code = f"{secrets.randbelow(10**8):08d}"
        async with self.db.console_tx() as c:
            await c.execute("DELETE FROM admin_email_codes WHERE ticket_id=%s AND used_at IS NULL", (ticket_id,))
            await c.execute("INSERT INTO admin_email_codes (account_id, ticket_id, code_hash, expires_at) VALUES (%s,%s,%s,%s)",
                            (acct_id, ticket_id, self._email_hash(ticket_id, code), self._now() + timedelta(minutes=EMAIL_CODE_MINUTES)))
        where, device = where_label(info.ip, info.geo), describe_device(info.user_agent)
        if self.s.otp_channel == "simulator":          # development and tests: the code lands in the simulator's inbox like the WhatsApp one, nothing is sent
            async with self.db.console_tx() as c:
                await c.execute(
                    """INSERT INTO sim_messages (phone, business_phone, direction, kind, body, template_name) VALUES (%s,'platform','to_user','text',%s,'admin_login_code_email')""",
                    (wa_id(admin.phone), f"Your ChatDeal console sign-in code is {code} (by email to {admin.email}). It works once and expires in {EMAIL_CODE_MINUTES} minutes."))
            return
        if self.deliver is None:
            raise AuthError("email_failed", "We could not send the code. Try WhatsApp instead.", 502)
        mail = render_mail("login_code", {"code": code, "minutes": EMAIL_CODE_MINUTES, "where": where, "device": device}, self.s.owner_site_url)
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = " ".join(mail.subject.split())[:200], " ".join(self.s.admin_email_from.split()), admin.email
        msg.set_content(mail.text)
        msg.add_alternative(mail.html, subtype="html")
        try:
            await asyncio.wait_for(asyncio.to_thread(self.deliver, msg), timeout=12)
        except Exception as e:  # noqa: BLE001  a failed send must never let the sign-in through, and must say so
            log.warning("console sign-in code email failed: %s: %s", type(e).__name__, str(getattr(e, "response", {}).get("Error", {}).get("Message", ""))[:200])  # SES's reason; never the code
            async with self.db.console_tx() as c:
                await c.execute("DELETE FROM admin_email_codes WHERE ticket_id=%s AND used_at IS NULL", (ticket_id,))
            raise AuthError("email_failed", "We could not send the code. Try WhatsApp instead.", 502) from None

    def _email_hash(self, ticket_id: uuid.UUID, code: str) -> str:
        return hashlib.sha256(f"chatdeal-admin-email|{self.s.admin_jwt_secret}|{ticket_id}|{code}".encode()).hexdigest()

    async def _consume_email_code(self, ticket_id: uuid.UUID, code: str) -> bool:
        """Accept the emailed code once. A wrong try is counted and committed; the sixth try is refused whatever the code."""
        async with self.db.console_tx() as c:
            row = await (await c.execute(
                """SELECT id, code_hash, attempts FROM admin_email_codes WHERE ticket_id=%s AND used_at IS NULL AND expires_at > now()
                   ORDER BY id DESC LIMIT 1 FOR UPDATE""", (ticket_id,))).fetchone()
            if row is None or row["attempts"] >= EMAIL_CODE_TRIES:
                return False
            await c.execute("UPDATE admin_email_codes SET attempts = attempts + 1 WHERE id=%s", (row["id"],))
            ok = bool(code.isascii() and code.isdigit()) and hmac.compare_digest(row["code_hash"], self._email_hash(ticket_id, code))
            if ok:
                await c.execute("UPDATE admin_email_codes SET used_at = now() WHERE id=%s", (row["id"],))
            return ok

    async def finish(self, ticket: str, codes: dict[str, str], info: ClientInfo, device: str | None) -> SignIn:
        """Every code the admin typed, checked together. Right codes are kept on the ticket (never typed again); any wrong one makes this sign-in need
        all three and counts as ONE failed attempt (toward the network block and the per-admin wait). When everything needed is proven the session
        starts; otherwise the ticket's progress comes back."""
        await self._refuse_if_blocked(info)
        given = {k: (v or "").strip() for k, v in codes.items() if k in ("authenticator", *CHANNELS) and (v or "").strip()}
        if not given:
            raise AuthError("missing_code", "Enter the codes.", 422)
        t = await self._open(ticket)
        if t is None:                                   # an email that is no admin: the same work, the same answer as a wrong code, the same count
            totp.verify(_DECOY_SECRET, given.get("authenticator", "000000"), now=self.clock())
            await self._failed(None, None, "+".join(given), info)
            raise AuthError("invalid_code", _wrong_message(list(given)))
        row, admin, acct = t
        await self._refuse_if_slowed(acct)
        proofs = [p for p in (row["proofs"] or "").split(",") if p]
        wrong: list[str] = []
        if "authenticator" in given and "authenticator" not in proofs:
            if await self._authenticator_ok(admin, acct, given["authenticator"]):
                proofs.append("authenticator")
            else:
                wrong.append("authenticator")
        for ch in CHANNELS:
            if ch in given and ch not in proofs:
                ok = await self.auth.consume_code(admin.phone, given[ch]) if ch == "whatsapp" else await self._consume_email_code(row["id"], given[ch])
                if ok:
                    proofs.append(ch)
                else:
                    wrong.append(ch)
        sticky = bool(wrong)                            # any wrong code: this sign-in now needs all three
        async with self.db.console_tx() as c:
            fresh = await (await c.execute(
                """UPDATE admin_sessions SET proofs=%s, needs = CASE WHEN %s THEN %s ELSE needs END, risk = CASE WHEN %s THEN 'high' ELSE risk END,
                          reasons = CASE WHEN %s AND position('wrong_codes' in coalesce(reasons, '')) = 0 THEN concat_ws(',', nullif(reasons, ''), 'wrong_codes') ELSE reasons END
                   WHERE id=%s RETURNING *""", (",".join(proofs), sticky, NEEDS["high"], sticky, sticky, row["id"]))).fetchone()
        assert fresh is not None
        if wrong:
            await self._failed(admin, acct, "+".join(wrong), info)
            raise AuthError("invalid_code", _wrong_message(wrong))
        channels_done = [p for p in proofs if p in CHANNELS]
        if "authenticator" in proofs and len(channels_done) >= int(fresh["needs"] or 0):
            async with self.db.console_tx() as c:
                await c.execute("UPDATE admin_sessions SET revoked_at = now() WHERE id=%s", (row["id"],))        # a ticket is used once
            reason = (fresh["reasons"] or "").split(",")[0] or None
            return await self._complete(admin, acct, info, device, method="+".join(["authenticator", *channels_done]), reason=reason, risk=fresh["risk"] or "routine")
        return self._progress(AdminSession(ticket, 0, "admin_ticket"), dict(fresh), admin)

    async def _authenticator_ok(self, admin: AdminIdentity, acct_id: uuid.UUID, code: str) -> bool:
        """Accept this admin's authenticator code once (a used 30-second step is remembered)."""
        async with self.db.console_tx() as c:
            k = await (await c.execute("SELECT last_used_step FROM admin_credentials WHERE account_id=%s FOR UPDATE", (acct_id,))).fetchone()
            if k is None:
                return False
            step = totp.verify(admin.secret, code.strip(), now=self.clock(), after_step=int(k["last_used_step"]))
            if step is None:
                return False
            await c.execute("UPDATE admin_credentials SET last_used_step=%s WHERE account_id=%s", (step, acct_id))
        return True

    # ------------------------------------------------------------------ the guards: network block, per-admin wait, wide attack (ADR 0091)
    async def _failed(self, admin: AdminIdentity | None, acct: uuid.UUID | None, step: str, info: ClientInfo) -> None:
        """One failed attempt, committed before the caller raises. Counts toward the network's block (3 in 15 minutes), the admin's wait (5 in an
        hour) and the wide-attack alert (10 networks in an hour). Every failed attempt is audited and mailed as a security alert."""
        net = network_of(info.ip) or "unknown"
        now = self._now()
        blocked = False
        async with self.db.console_tx() as c:
            await c.execute("INSERT INTO admin_sign_in_failures (network, account_id, step, at) VALUES (%s,%s,%s,%s)", (net, acct, step, now))
            if acct is not None:
                await c.execute("UPDATE admin_credentials SET failed_since_login = failed_since_login + 1, last_failed_at = %s WHERE account_id=%s", (now, acct))
            n_net = await self._count(c, "SELECT count(*) AS n FROM admin_sign_in_failures WHERE network=%s AND at > %s", (net, now - NET_WINDOW))
            n_admin = 0 if acct is None else await self._count(c, "SELECT count(*) AS n FROM admin_sign_in_failures WHERE account_id=%s AND at > %s", (acct, now - HOUR))
            n_wide = await self._count(c, "SELECT count(DISTINCT network) AS n FROM admin_sign_in_failures WHERE at > %s", (now - HOUR,))
            one_admin = len(self.admins()) < MAX_ADMINS
            if n_net >= NET_FAILS and net != "unknown":
                row = await (await c.execute(
                    """INSERT INTO admin_blocked_networks (network, admin_slot, reason, blocked_at, expires_at) VALUES (%s,%s,%s,%s,%s)
                       ON CONFLICT (network) WHERE unblocked_at IS NULL DO NOTHING RETURNING id""",
                    (net, admin.slot if admin else None, f"{n_net} failed sign-in attempts within 15 minutes", now, now + BLOCK_ONE_ADMIN if one_admin else None))).fetchone()
                blocked = row is not None
        ctx = {**_ctx(info), "network": net}
        who = admin.username if admin else "an email that is no admin"
        await self._audit("admin.sign_in_failed", acct, {"step": step, **({} if admin else {"admin": "none"}), **ctx}, admin)
        await self._alert("high", "admin_wrong_code", f"Wrong console sign-in code ({step.replace('+', ', ')}) for {who}, from {ctx['where']} ({net}), {ctx['device']}",
                          {"step": step, "admin": admin.username if admin else None, **ctx}, f"wrong:{uuid.uuid4()}")
        if blocked:
            lift = (f"it lifts by itself in 24 hours, or on the server: python -m salesai admin-enroll --unblock {net}" if one_admin
                    else "only the other admin can unblock it, in the console (Security)")
            await self._audit("admin.network_blocked", acct, {"failures": n_net, **ctx}, admin)
            await self._alert("critical", "admin_network_blocked", f"Console sign-in BLOCKED for network {net} ({ctx['where']}) after {n_net} failed attempts in 15 minutes (last for {who}); {lift}",
                              {"admin": admin.username if admin else None, **ctx}, f"block:{net}:{now.isoformat()}")
        if admin is not None and n_admin == ADMIN_FAILS_HOUR:
            await self._alert("critical", "admin_many_wrong_codes", f"{n_admin} failed console sign-ins for {admin.username} within an hour: each sign-in for them now needs all three codes, with a growing wait",
                              {"admin": admin.username, "failures": n_admin, **ctx}, f"many:{admin.username}:{now:%Y%m%d%H}")
        if n_wide >= WIDE_NETWORKS:
            await self._alert("critical", "console_wide_attack", f"Failed console sign-ins from {n_wide} networks within an hour: every console sign-in needs all three codes for the next hour",
                              {"networks": n_wide, **ctx}, f"wide:{now:%Y%m%d%H}")

    async def _refuse_if_blocked(self, info: ClientInfo) -> None:
        net = network_of(info.ip) or "unknown"
        now = self._now()
        async with self.db.console_tx() as c:
            row = await (await c.execute("SELECT * FROM admin_blocked_networks WHERE network=%s AND unblocked_at IS NULL", (net,))).fetchone()
            if row is None:
                return
            expired = row["expires_at"] is not None and row["expires_at"] <= now
            if expired:
                await c.execute("UPDATE admin_blocked_networks SET unblocked_at=%s, unblocked_by='expired' WHERE id=%s", (now, row["id"]))
        if expired:
            await self._audit("admin.network_unblocked", None, {"network": net, "by": "expired"})
            await self._alert("high", "admin_network_unblocked", f"The console sign-in block on network {net} ran out after 24 hours", {"network": net, "by": "expired"},
                              f"unblock:{net}:{now.isoformat()}")
            return
        lift = "It lifts by itself 24 hours after it began." if row["expires_at"] is not None else "The other admin can unblock it in the console."
        raise AuthError("network_blocked", f"Console sign-in from this network is blocked after repeated wrong codes. {lift}", 403)

    async def _refuse_if_slowed(self, acct_id: uuid.UUID) -> None:
        """Five or more failed attempts for this admin within an hour: each next try waits longer (15 s, 30 s, 60 s, ... up to 10 minutes). Never a lock."""
        now = self._now()
        async with self.db.console_tx() as c:
            r = await (await c.execute("SELECT count(*) AS n, max(at) AS last FROM admin_sign_in_failures WHERE account_id=%s AND at > %s",
                                       (acct_id, now - HOUR))).fetchone()
        n = int((r or {}).get("n") or 0)
        if n < ADMIN_FAILS_HOUR or r is None or r["last"] is None:
            return
        wait = min(15 * 2 ** (n - ADMIN_FAILS_HOUR), 600)
        left = int((r["last"] + timedelta(seconds=wait) - now).total_seconds())
        if left > 0:
            raise AuthError("slow_down", f"Too many wrong codes. Wait {left} seconds, then try again.", 429)

    async def blocked_networks(self) -> list[dict[str, Any]]:
        """Blocked networks: the active ones first, then the most recent lifted ones."""
        async with self.db.console_tx() as c:
            rows = await (await c.execute("SELECT * FROM admin_blocked_networks ORDER BY (unblocked_at IS NULL) DESC, blocked_at DESC LIMIT 60")).fetchall()
        slots = {a.slot: a.username for a in self.admins()}
        now = self._now()
        return [{"id": r["id"], "network": r["network"], "reason": r["reason"], "blocked_at": r["blocked_at"], "expires_at": r["expires_at"],
                 "active": r["unblocked_at"] is None and (r["expires_at"] is None or r["expires_at"] > now), "for_admin": slots.get(r["admin_slot"]),
                 "unblocked_at": r["unblocked_at"], "unblocked_by": r["unblocked_by"]} for r in rows]

    async def unblock(self, principal: Principal, block_id: int, code: str, info: ClientInfo) -> None:
        """Lift a network block, with a fresh authenticator code. Only the OTHER admin can: never the admin whose sign-in was being tried there, and
        never from the blocked network itself. With one admin the console cannot lift it (24 hours, or the server command)."""
        admin = await self.check_code(principal, code, info)
        async with self.db.console_tx() as c:
            row = await (await c.execute("SELECT * FROM admin_blocked_networks WHERE id=%s AND unblocked_at IS NULL", (block_id,))).fetchone()
        if row is None:
            raise AuthError("not_found", "That network is not blocked.", 404)
        if len(self.admins()) < MAX_ADMINS:
            raise AuthError("other_admin_only", "With one admin, a block lifts by itself after 24 hours, or on the server: python -m salesai admin-enroll --unblock "
                            + row["network"], 403)
        if row["admin_slot"] == admin.slot:
            raise AuthError("other_admin_only", "This network was blocked while your own sign-in was being tried there: the other admin must unblock it.", 403)
        if (network_of(info.ip) or "unknown") == row["network"]:
            raise AuthError("other_admin_only", "A network cannot be unblocked from inside itself.", 403)
        await self._lift(dict(row), admin.label, admin, principal.account_id, info)

    async def _lift(self, row: dict[str, Any], by: str, admin: AdminIdentity | None, acct: uuid.UUID | None, info: ClientInfo | None) -> None:
        now = self._now()
        async with self.db.console_tx() as c:
            await c.execute("UPDATE admin_blocked_networks SET unblocked_at=%s, unblocked_by=%s WHERE id=%s AND unblocked_at IS NULL", (now, by, row["id"]))
            await c.execute("DELETE FROM admin_sign_in_failures WHERE network=%s", (row["network"],))     # a fresh start: the old failures do not block it again
        await self._audit("admin.network_unblocked", acct, {"network": row["network"], "by": by, **(_ctx(info) if info else {})}, admin)
        await self._alert("high", "admin_network_unblocked", f"Console sign-in block on network {row['network']} lifted by {by}", {"network": row["network"], "by": by},
                          f"unblock:{row['network']}:{now.isoformat()}")

    async def unblock_from_server(self, network: str) -> bool:
        """The server command (one admin, or no admin can reach the console): lift the active block on `network`. Returns whether one was lifted."""
        async with self.db.console_tx() as c:
            row = await (await c.execute("SELECT * FROM admin_blocked_networks WHERE network=%s AND unblocked_at IS NULL", (network.strip(),))).fetchone()
        if row is None:
            return False
        await self._lift(dict(row), "server command", None, None, None)
        return True

    # ------------------------------------------------------------------ the authenticator code for protected actions
    async def _check_authenticator(self, admin: AdminIdentity, acct_id: uuid.UUID, code: str, info: ClientInfo) -> None:
        """Accept this admin's code (once) or raise. A wrong code is committed as a failed attempt before raising, so it counts toward the same
        guards as a sign-in (network block, per-admin wait)."""
        await self._refuse_if_slowed(acct_id)
        if not await self._authenticator_ok(admin, acct_id, code):
            await self._failed(admin, acct_id, "authenticator", info)
            raise AuthError("invalid_code", WRONG)

    async def check_code(self, principal: Principal, code: str, info: ClientInfo) -> AdminIdentity:
        """A fresh authenticator code from the signed-in admin, for an action that must be as protected as a sign-in (ending sessions, deleting a
        business, approving another admin's request). Wrong codes count toward the same lock. Returns who proved it."""
        admin = self.admin_of(principal)
        await self._check_authenticator(admin, principal.account_id, code, info)
        return admin

    async def _start_session(self, admin: AdminIdentity, acct_id: uuid.UUID, info: ClientInfo, device_id: str | None, method: str, reason: str | None,
                             usual_network: bool | None = None, risk: str = "routine") -> tuple[AdminSession, uuid.UUID]:
        ttl = self.s.admin_session_minutes * 60
        sid = uuid.uuid4()
        now = self._now()
        async with self.db.console_tx() as c:
            await c.execute(
                """INSERT INTO admin_sessions (id, account_id, stage, ip, expires_at, user_agent, device_label, device_id, geo, network, method, step_up_reason, last_seen_at,
                                               usual_network, identity, risk, proofs, reasons, city, region, language)
                   VALUES (%s,%s,'session',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (sid, acct_id, info.ip, now + timedelta(seconds=ttl), (info.user_agent or "")[:300], describe_device(info.user_agent), device_id, info.geo,
                 network_of(info.ip), method, reason, now, usual_network, identity_fingerprint(admin), risk, method, reason, info.city, info.region, info.language))
        return AdminSession(self._token(acct_id, sid, "operator", ttl, admin), ttl), sid

    # ------------------------------------------------------------------ using, extending and ending a session
    async def _load(self, token: str, stage: str) -> tuple[dict[str, Any], dict[str, Any]]:
        bad = AuthError("invalid_token", "Invalid credentials.")
        if not self.s.admin_jwt_secret:
            raise bad
        try:
            claims = jwt.decode(token, self.s.admin_jwt_secret, algorithms=["HS256"], audience=AUDIENCE,
                                options={"require": ["exp", "sub", "sid", "aud"], "verify_exp": False})
            sid = uuid.UUID(claims["sid"])
        except (jwt.PyJWTError, ValueError, KeyError):
            raise bad from None
        if claims.get("typ") != "admin" or claims.get("role") != ("operator" if stage == "session" else "admin_ticket"):
            raise bad
        if claims["exp"] <= self.clock():
            raise AuthError("token_expired", "Your session expired.")
        async with self.db.console_tx() as c:
            row = await (await c.execute("SELECT * FROM admin_sessions WHERE id=%s", (sid,))).fetchone()
        if row is None or row["stage"] != stage or row["revoked_at"] is not None or row["expires_at"] <= self._now():
            raise AuthError("session_revoked", "This session was signed out.")
        return claims, row

    async def authenticate(self, token: str) -> Principal:
        """A console request: the session must be live, its account one of the configured admins (number, slot and name as the settings say, still an
        operator, still active) and its identity fingerprint that admin's current settings. Losing any of them ends the session at once."""
        claims, row = await self._load(token, "session")
        admin = admin_by_username(self.s, str(claims.get("usr") or ""))
        async with self.db.console_tx() as c:
            acct = await (await c.execute(
                """SELECT a.phone, k.slot, k.username FROM accounts a JOIN admin_credentials k ON k.account_id = a.id
                   WHERE a.id=%s AND a.platform_role='operator' AND a.status='active'""", (uuid.UUID(claims["sub"]),))).fetchone()
            seen = row.get("last_seen_at")
            if acct is not None and (seen is None or (self._now() - seen).total_seconds() >= SEEN_EVERY_S):     # "last used", at most once a minute
                await c.execute("UPDATE admin_sessions SET last_seen_at = %s WHERE id=%s", (self._now(), row["id"]))
        if (admin is None or acct is None or acct["phone"] != admin.phone or acct["slot"] != admin.slot or acct["username"] != admin.username
                or row.get("identity") != identity_fingerprint(admin)):
            raise AuthError("invalid_token", "Invalid credentials.")
        return Principal(uuid.UUID(claims["sub"]), row["id"], None, "operator", acct["phone"], username=admin.username)

    async def extend(self, principal: Principal, code: str, info: ClientInfo) -> AdminSession:
        admin = await self.check_code(principal, code, info)
        async with self.db.console_tx() as c:
            old = await (await c.execute("SELECT * FROM admin_sessions WHERE id=%s", (principal.session_id,))).fetchone()
            await c.execute("UPDATE admin_sessions SET revoked_at = now(), ended_reason = 'extended' WHERE id=%s", (principal.session_id,))
        assert old is not None
        session, _ = await self._start_session(admin, principal.account_id, ClientInfo(old["ip"], old["user_agent"], old["geo"], old["city"], old["region"], old["language"]),
                                                old["device_id"], "extended", old["step_up_reason"], old["usual_network"], old["risk"] or "routine")
        await self._audit("admin.session_extended", principal.account_id, _ctx(info), admin)
        return session

    async def logout(self, principal: Principal) -> None:
        """End this session (only this one): signing yourself out cannot hurt, so it needs no code."""
        async with self.db.console_tx() as c:
            await c.execute("UPDATE admin_sessions SET revoked_at = now(), ended_reason = 'signed_out' WHERE id=%s AND revoked_at IS NULL", (principal.session_id,))
        await self._audit("admin.signed_out", principal.account_id, {"session": str(principal.session_id)}, admin_by_username(self.s, principal.username))

    async def expires_at(self, principal: Principal) -> datetime:
        async with self.db.console_tx() as c:
            row = await (await c.execute("SELECT expires_at FROM admin_sessions WHERE id=%s", (principal.session_id,))).fetchone()
        assert row is not None
        expires: datetime = row["expires_at"]
        return expires

    # ------------------------------------------------------------------ the security screen: see sessions and attempts, end your own (ADR 0048, 0085)
    async def list_sessions(self, principal: Principal, limit: int = 50) -> list[dict[str, Any]]:
        """Your own sessions (all of them, newest first), and the other admin's sessions that are live right now, read-only: each admin can see that
        the other is signed in, from where, but can end only their own."""
        now = self._now()
        async with self.db.console_tx() as c:
            rows = await (await c.execute(
                """SELECT s.*, k.username FROM admin_sessions s LEFT JOIN admin_credentials k ON k.account_id = s.account_id
                   WHERE s.stage='session' AND (s.account_id=%s OR (k.account_id IS NOT NULL AND s.revoked_at IS NULL AND s.expires_at > %s))
                   ORDER BY s.created_at DESC LIMIT %s""", (principal.account_id, now, limit))).fetchall()
        out = []
        for r in rows:
            ended = r["revoked_at"] or (r["expires_at"] if r["expires_at"] <= now else None)
            status = "active" if ended is None else ("expired" if r["revoked_at"] is None else "ended")
            reason = r["ended_reason"] or ("expired" if status == "expired" else None)
            end = ended or now
            out.append({
                "id": r["id"], "status": status, "is_current": r["id"] == principal.session_id, "mine": r["account_id"] == principal.account_id,
                "username": r["username"], "device": r["device_label"] or "Unknown device",
                "user_agent": r["user_agent"], "browser_id": r["device_id"], "ip": r["ip"], "network": r["network"], "country": r["geo"],
                "where": where_label(r["ip"], r["geo"]), "usual_network": bool(r["usual_network"]),
                "method": r["method"], "risk": r["risk"], "proofs": r["proofs"], "city": r["city"], "region": r["region"], "language": r["language"], "step_up_reason": r["step_up_reason"], "started_at": r["created_at"], "last_seen_at": r["last_seen_at"],
                "ended_at": ended, "ended_reason": reason, "expires_at": r["expires_at"], "duration_s": max(int((end - r["created_at"]).total_seconds()), 0)})
        return out

    async def list_events(self, limit: int = 100) -> list[dict[str, Any]]:
        """Console sign-in activity from the audit trail, newest first: successes, refused attempts, locks, second-layer requests, session endings, and
        which admin each one was about (`who`; None for an attempt whose username matched nobody)."""
        async with self.db.console_tx() as c:
            rows = await (await c.execute(
                "SELECT id, action, actor_label, detail, created_at FROM platform_audit_log WHERE action LIKE 'admin.%%' ORDER BY id DESC LIMIT %s", (limit,))).fetchall()
        return [{"id": r["id"], "action": r["action"], "at": r["created_at"], "who": _who(r["actor_label"]), "detail": r["detail"] or {}} for r in rows]

    async def list_activity(self, limit: int = 100) -> list[dict[str, Any]]:
        """What the admins did in the console, newest first (ADR 0085): every audit line a console admin caused outside the sign-in itself (shop
        changes, impersonation, break-glass reads, exports, deletions and their approvals), with who did it and the shop's name when it still exists."""
        async with self.db.console_tx() as c:
            rows = await (await c.execute(
                """SELECT l.id, l.action, l.actor_label, l.business_id, b.name AS business_name, l.detail, l.created_at
                   FROM platform_audit_log l LEFT JOIN businesses b ON b.id = l.business_id
                   WHERE l.actor_label LIKE 'admin:%%' AND l.action NOT LIKE 'admin.%%' ORDER BY l.id DESC LIMIT %s""", (limit,))).fetchall()
        return [{"id": r["id"], "action": r["action"], "at": r["created_at"], "who": _who(r["actor_label"]), "business_id": r["business_id"],
                 "business_name": r["business_name"] or (r["detail"] or {}).get("business_name"), "detail": r["detail"] or {}} for r in rows]

    async def revoke_session(self, principal: Principal, session_id: uuid.UUID, code: str, info: ClientInfo, *, forget_browser: bool = True) -> None:
        """End one of your own sessions. Needs a fresh authenticator code, so a stolen token alone cannot end an admin's sessions or tidy up its own
        traces. The other admin's sessions are shown but cannot be ended from here (they are theirs)."""
        admin = await self.check_code(principal, code, info)
        async with self.db.console_tx() as c:
            row = await (await c.execute("SELECT * FROM admin_sessions WHERE id=%s AND account_id=%s AND stage='session'", (session_id, principal.account_id))).fetchone()
            if row is None:
                raise AuthError("not_found", "No such session.", 404)
            await c.execute("UPDATE admin_sessions SET revoked_at = now(), ended_reason = 'revoked' WHERE id=%s AND revoked_at IS NULL", (session_id,))
            forgotten = 0
            if forget_browser and row["device_id"]:
                forgotten = await self._forget(c, principal.account_id, keep=None, only=row["device_id"])
        await self._audit("admin.session_revoked", principal.account_id, {"session": str(session_id), "device": row["device_label"], "ip": row["ip"], "forgot_browser": forgotten > 0,
                                                                         "by": _ctx(info)}, admin)

    async def revoke_others(self, principal: Principal, code: str, info: ClientInfo, *, everywhere: bool = False) -> int:
        """End every other session of yours (or, with `everywhere`, every one including this) and forget their browsers. Needs a fresh authenticator code."""
        admin = await self.check_code(principal, code, info)
        async with self.db.console_tx() as c:
            mine = await (await c.execute("SELECT device_id FROM admin_sessions WHERE id=%s", (principal.session_id,))).fetchone()
            where = "account_id=%s AND stage='session' AND revoked_at IS NULL AND expires_at > now()" + ("" if everywhere else " AND id <> %s")
            args: tuple[Any, ...] = (principal.account_id,) if everywhere else (principal.account_id, principal.session_id)
            cur = await c.execute(f"UPDATE admin_sessions SET revoked_at = now(), ended_reason = 'revoked_all' WHERE {where}", args)    # noqa: S608
            ended = cur.rowcount
            await self._forget(c, principal.account_id, keep=None if everywhere else (mine["device_id"] if mine else None))
        await self._audit("admin.sessions_revoked_all" if everywhere else "admin.sessions_revoked_others", principal.account_id, {"ended": ended, "by": _ctx(info)}, admin)
        return int(ended)

    async def _forget(self, c: Any, acct_id: uuid.UUID, *, keep: str | None, only: str | None = None) -> int:
        """Stop trusting browsers: one (`only`), or all but `keep`. Their cookies then need the extra code again."""
        k = await (await c.execute("SELECT trusted_devices FROM admin_credentials WHERE account_id=%s FOR UPDATE", (acct_id,))).fetchone()
        if k is None:
            return 0
        before = k["trusted_devices"]
        after = [d for d in before if (d["h"][:16] != only if only else d["h"][:16] == keep)]
        await c.execute("UPDATE admin_credentials SET trusted_devices=%s WHERE account_id=%s", (jsonb(after), acct_id))
        return len(before) - len(after)


def _who(actor_label: str | None) -> str | None:
    """The admin's username from an audit line's actor label (`admin:<username>`); None for anything else."""
    label = actor_label or ""
    return label.removeprefix("admin:") if label.startswith("admin:") else None
