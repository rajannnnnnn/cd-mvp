"""Number-centric authentication. The WhatsApp number IS the identity.

  * one-time codes delivered to the number through the messaging channel (WhatsApp authentication template;
    the simulator in development) — the code is stored only as an HMAC, expires in minutes, has an attempt
    limit and is single-use
  * per-number and per-IP rate limits; the response never reveals whether a number is registered
  * short-lived access JWT + rotating refresh token; presenting a refresh token twice (theft) revokes the
    whole token family
  * sessions are server-side rows: a device can be revoked and the access token stops working immediately
Tenant context is derived from the session's business, never from anything the client sends (HLD Security)."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from salesai import crypto
from salesai.config import Settings
from salesai.db import Conn, Database, required
from salesai.events.outbox import emit
from salesai.gateway_wait import wait_for_gateway
from salesai.phone import normalize_phone

log = logging.getLogger("salesai.auth")


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 401):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass
class Principal:
    account_id: uuid.UUID
    session_id: uuid.UUID
    business_id: uuid.UUID | None
    role: str                      # owner | staff (shop app) | operator (admin app only)
    phone: str
    impersonated_by: uuid.UUID | None = None
    username: str | None = None    # the console admin's name (admin app only, ADR 0085); None in the shop app

    @property
    def actor(self) -> str:
        """How this person is named on an audit line: `admin:<username>` for a console admin (ADR 0085), else the role."""
        return f"admin:{self.username}" if self.username else self.role

    @property
    def bid(self) -> uuid.UUID:
        """The business of a tenant-scoped session. Tenant routes sit behind the owner/staff dependency, which
        guarantees it; anything else is refused rather than silently continuing without a tenant."""
        if self.business_id is None:
            raise AuthError("forbidden", "This action needs a business account.", 403)
        return self.business_id


@dataclass
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    business_id: uuid.UUID | None
    role: str


async def _wait_a_moment() -> None:
    await asyncio.sleep(0.1)


class AuthService:
    def __init__(self, db: Database, settings: Settings, *, pump: Callable[[], Awaitable[None]] = _wait_a_moment):
        # The web component never sends a WhatsApp message (ADR 0025): it asks the gateway and waits for the answer.
        # `pump` is what happens between looks at the answer: in production the gateway is another process and we simply
        # wait; tests run the real send queue inline there, as World.drain does everywhere.
        self.db, self.s, self.pump = db, settings, pump
        self._revoked_cache: dict[uuid.UUID, tuple[float, bool]] = {}

    # ------------------------------------------------------------------ one-time codes
    def _hash(self, phone: str, code: str) -> str:
        return crypto.hmac_hex(self.s.otp_secret, phone, code)

    async def request_otp(self, raw_phone: str, ip: str | None) -> dict[str, Any]:
        try:
            phone = normalize_phone(raw_phone)
        except ValueError as e:
            raise AuthError("invalid_phone", "Enter a valid mobile number with country code.", 422) from e
        async with self.db.system_tx() as c:
            n_phone = (await (await c.execute(
                "SELECT count(*) AS n FROM otp_challenges WHERE phone=%s AND created_at > now() - interval '1 hour'", (phone,))).fetchone())["n"]
            n_ip = (await (await c.execute(
                "SELECT count(*) AS n FROM otp_challenges WHERE ip=%s AND created_at > now() - interval '1 hour'", (ip,))).fetchone())["n"] if ip else 0
            if n_phone >= self.s.otp_per_phone_per_hour or n_ip >= self.s.otp_per_ip_per_hour:
                raise AuthError("rate_limited", "Too many code requests. Please try again later.", 429)
            recent = await (await c.execute(
                "SELECT created_at FROM otp_challenges WHERE phone=%s ORDER BY created_at DESC LIMIT 1", (phone,))).fetchone()
            if recent and (datetime.now(UTC) - recent["created_at"]).total_seconds() < self.s.otp_min_interval_s:
                raise AuthError("too_soon", "Please wait a few seconds before requesting another code.", 429)
            acct = await (await c.execute("SELECT id, language, status FROM accounts WHERE phone=%s", (phone,))).fetchone()
            code = crypto.numeric_code(6)
            await c.execute(
                "INSERT INTO otp_challenges (phone, code_hash, expires_at, ip) VALUES (%s,%s, now() + make_interval(secs => %s), %s)",
                (phone, self._hash(phone, code), self.s.otp_ttl_s, ip))
        # Sign-up is open: any valid mobile number gets a code (a number's existence is not a secret). Blocked accounts get none.
        if acct is None or acct["status"] == "active":
            ok, error = await self._deliver(phone, code, acct["language"] if acct else "en")
            if not ok:
                log.error("otp delivery failed: %s", error)
                if not self.s.otp_accept_any:
                    raise AuthError("delivery_failed", "We couldn't send the code to WhatsApp. Please try again.", 502)
        return {"status": "sent", "expires_in": self.s.otp_ttl_s}

    async def _deliver(self, phone: str, code: str, language: str) -> tuple[bool, str | None]:
        """Ask the gateway to send the code and wait (briefly) for its answer, so a failure still reaches the person who is
        waiting for the code. If the gateway does not answer in time the request is marked failed, so that a gateway coming
        back later never sends a code nobody is waiting for."""
        async with self.db.system_tx() as c:
            row = await (await c.execute(
                "INSERT INTO otp_deliveries (phone, language, code, expires_at) VALUES (%s,%s,%s, now() + make_interval(secs => %s)) RETURNING id",
                (phone, language, code, self.s.otp_ttl_s))).fetchone()
            delivery_id = required(row, "otp delivery")["id"]
            await emit(c, "platform.otp_requested", {"delivery_id": delivery_id}, business_id=None)
        async def look() -> tuple[bool, str | None] | None:
            status, error = await self._delivery_state(delivery_id)
            return None if status == "pending" else (status == "sent", error)

        async def give_up() -> tuple[bool, str | None] | None:
            async with self.db.system_tx() as c:
                gave_up = await (await c.execute(
                    "UPDATE otp_deliveries SET status='failed', error='the gateway did not answer in time', code=NULL "
                    "WHERE id=%s AND status='pending' RETURNING 1", (delivery_id,))).fetchone()
            return (False, "the gateway did not answer in time") if gave_up else None

        return await wait_for_gateway(look, give_up, self.pump, self.s.otp_delivery_wait_s)

    async def _delivery_state(self, delivery_id: uuid.UUID) -> tuple[str, str | None]:
        async with self.db.system_tx() as c:
            r = required(await (await c.execute("SELECT status, error FROM otp_deliveries WHERE id=%s", (delivery_id,))).fetchone(), "otp delivery")
        return r["status"], r["error"]

    async def _check_challenge(self, c: Conn, phone: str, code: str) -> tuple[dict[str, Any], bool]:
        """The newest open challenge for the number and whether `code` is wrong for it. Raises when there is none or it is locked."""
        ch = await (await c.execute(
            """SELECT id, code_hash, attempts FROM otp_challenges
               WHERE phone=%s AND consumed_at IS NULL AND expires_at > now() ORDER BY created_at DESC LIMIT 1 FOR UPDATE""", (phone,))).fetchone()
        if ch is None:
            raise AuthError("invalid_code", "That code is wrong or has expired.")
        if ch["attempts"] >= self.s.otp_max_attempts:
            raise AuthError("locked", "Too many wrong attempts. Request a new code.", 429)
        return ch, not crypto.constant_time_equal(ch["code_hash"], self._hash(phone, code.strip()))

    async def consume_code(self, raw_phone: str, code: str) -> bool:
        """Check a one-time code and use it up, and do nothing else: no account is created and no session issued. The admin
        sign-in's first step. It never honours OTP_ACCEPT_ANY: the demo setting cannot apply to the founder's console."""
        try:
            phone = normalize_phone(raw_phone)
        except ValueError:
            return False
        async with self.db.system_tx() as c:
            try:
                ch, wrong = await self._check_challenge(c, phone, code)
            except AuthError:
                return False
            await c.execute("UPDATE otp_challenges SET attempts = attempts + 1 WHERE id=%s" if wrong else
                            "UPDATE otp_challenges SET consumed_at = now() WHERE id=%s", (ch["id"],))
        return not wrong

    async def verify_otp(self, raw_phone: str, code: str, ip: str | None, device: str | None, source: str | None = None) -> TokenPair | dict[str, Any]:
        """Exchange a code for a session. A number that has no account yet is signed up on the spot; one with no business gets a
        `setup` session that can only run onboarding. OTP_ACCEPT_ANY (never in production) skips the code check for demos."""
        try:
            phone = normalize_phone(raw_phone)
        except ValueError as e:
            raise AuthError("invalid_phone", "Enter a valid mobile number with country code.", 422) from e
        if not code.strip():
            raise AuthError("invalid_code", "Enter the code.")
        wrong = False
        acct: dict[str, Any] | None = None
        memberships: list[dict[str, Any]] = []
        async with self.db.system_tx() as c:
            ch = None
            if not self.s.otp_accept_any:
                ch, wrong = await self._check_challenge(c, phone, code)
            if wrong:        # count the failure and COMMIT it before raising (a raise inside the tx would roll it back)
                assert ch is not None
                await c.execute("UPDATE otp_challenges SET attempts = attempts + 1 WHERE id=%s", (ch["id"],))
            else:
                if ch is not None:
                    await c.execute("UPDATE otp_challenges SET consumed_at = now() WHERE id=%s", (ch["id"],))
                acct = await (await c.execute("SELECT * FROM accounts WHERE phone=%s", (phone,))).fetchone()
                if acct is None:
                    acct = await (await c.execute(
                        "INSERT INTO accounts (phone, signup_source) VALUES (%s,%s) RETURNING *", (phone, (source or "")[:80] or None))).fetchone()
                if acct is not None and acct["status"] != "active":
                    acct = None
                if acct is not None:
                    await c.execute("UPDATE accounts SET last_login_at = now() WHERE id=%s", (acct["id"],))
                    memberships = await (await c.execute(
                        """SELECT bu.business_id, bu.role, b.name FROM business_users bu JOIN businesses b ON b.id = bu.business_id
                           WHERE bu.account_id=%s AND bu.deleted_at IS NULL AND b.status <> 'churned' ORDER BY b.name""", (acct["id"],))).fetchall()
        if wrong or acct is None:
            raise AuthError("invalid_code", "That code is wrong or has expired.")
        # A platform operator gets no operator session here: the founder's console has its own sign-in with a second factor
        # (ADR 0028), and nothing the public application issues can open it. An operator's own shop, if any, still works.
        if not memberships:
            return await self._issue(acct, None, "setup", device, ip)       # new here: the only thing they can do is set up a business
        if len(memberships) == 1:
            return await self._issue(acct, memberships[0]["business_id"], memberships[0]["role"], device, ip)
        # several businesses on one number: a short-lived, business-less ticket lets the user choose
        ticket = await self._issue(acct, None, "pending", device, ip, ttl=600)
        return {"choose_business": True, "businesses": [{"id": str(m["business_id"]), "name": m["name"], "role": m["role"]} for m in memberships],
                "ticket": ticket.access_token}

    # ------------------------------------------------------------------ tokens / sessions
    def _access(self, acct_id: uuid.UUID, sid: uuid.UUID, bid: uuid.UUID | None, role: str, ttl: int, imp: uuid.UUID | None = None) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {"sub": str(acct_id), "sid": str(sid), "bid": str(bid) if bid else None, "role": role,
                                  "iat": now, "exp": now + ttl, "typ": "access"}
        if imp:
            claims["imp"] = str(imp)
        return jwt.encode(claims, self.s.jwt_secret, algorithm="HS256")

    async def _issue(self, acct: dict[str, Any], bid: uuid.UUID | None, role: str, device: str | None, ip: str | None,
                     *, family: uuid.UUID | None = None, ttl: int | None = None, imp: uuid.UUID | None = None) -> TokenPair:
        refresh = crypto.random_token(32)
        sid, fam = uuid.uuid4(), family or uuid.uuid4()
        ttl = ttl or self.s.access_token_ttl_s
        async with self.db.system_tx() as c:
            await c.execute(
                """INSERT INTO auth_sessions (id, account_id, business_id, family_id, refresh_hash, device_label, ip, expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s, now() + make_interval(secs => %s))""",
                (sid, acct["id"], bid, fam, crypto.sha256_hex(refresh), (device or "")[:120] or None, ip, self.s.refresh_token_ttl_s))
        return TokenPair(self._access(acct["id"], sid, bid, role, ttl, imp), refresh, ttl, bid, role)

    async def refresh(self, refresh_token: str, ip: str | None) -> TokenPair:
        h = crypto.sha256_hex(refresh_token)
        failure: AuthError | None = None
        new: TokenPair | None = None
        async with self.db.system_tx() as c:
            s = await (await c.execute("SELECT * FROM auth_sessions WHERE refresh_hash=%s FOR UPDATE", (h,))).fetchone()
            if s is None:
                failure = AuthError("invalid_refresh", "Please sign in again.")
            elif s["revoked_at"] is not None:
                # a rotated/revoked token was presented again: assume theft, kill the whole family (committed below)
                if s["replaced_by"] is not None:
                    await c.execute("UPDATE auth_sessions SET revoked_at = COALESCE(revoked_at, now()) WHERE family_id=%s", (s["family_id"],))
                    log.warning("refresh token reuse detected; family revoked")
                failure = AuthError("invalid_refresh", "Please sign in again.")
            elif s["expires_at"] <= datetime.now(UTC):
                failure = AuthError("invalid_refresh", "Your session expired. Please sign in again.")
            else:
                acct = await (await c.execute("SELECT * FROM accounts WHERE id=%s AND status='active'", (s["account_id"],))).fetchone()
                role = await self._role(c, acct, s["business_id"]) if acct else None
                if acct is None or role is None:
                    failure = AuthError("invalid_refresh", "Your access has changed. Please sign in again.")
                else:
                    new = await self._rotate(c, s, acct, role, ip)
        self._revoked_cache.clear()
        if failure is not None or new is None:
            raise failure or AuthError("invalid_refresh", "Please sign in again.")
        return new

    async def _role(self, c: Conn, acct: dict[str, Any], bid: uuid.UUID | None) -> str | None:
        if bid is None:
            return "setup"
        r = await (await c.execute("SELECT role FROM business_users WHERE account_id=%s AND business_id=%s AND deleted_at IS NULL", (acct["id"], bid))).fetchone()
        return r["role"] if r else None

    async def _rotate(self, c: Conn, s: dict[str, Any], acct: dict[str, Any], role: str, ip: str | None) -> TokenPair:
        refresh = crypto.random_token(32)
        sid = uuid.uuid4()
        await c.execute(
            """INSERT INTO auth_sessions (id, account_id, business_id, family_id, refresh_hash, device_label, ip, expires_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (sid, acct["id"], s["business_id"], s["family_id"], crypto.sha256_hex(refresh), s["device_label"], ip, s["expires_at"]))
        await c.execute("UPDATE auth_sessions SET revoked_at = now(), replaced_by = %s WHERE id=%s", (sid, s["id"]))
        return TokenPair(self._access(acct["id"], sid, s["business_id"], role, self.s.access_token_ttl_s), refresh, self.s.access_token_ttl_s, s["business_id"], role)

    async def select_business(self, ticket: str, business_id: uuid.UUID, ip: str | None) -> TokenPair:
        p = await self.authenticate(ticket, allow_pending=True)
        if p.role != "pending":
            raise AuthError("forbidden", "Invalid ticket.", 403)
        async with self.db.system_tx() as c:
            acct = required(await (await c.execute("SELECT * FROM accounts WHERE id=%s", (p.account_id,))).fetchone(), "acct")
            role = await self._role(c, acct, business_id)
            if role is None:
                raise AuthError("forbidden", "You don't have access to that business.", 403)
            await c.execute("UPDATE auth_sessions SET revoked_at = now() WHERE id=%s", (p.session_id,))
        return await self._issue(acct, business_id, role, "browser", ip)

    async def switch_business(self, principal: Principal, business_id: uuid.UUID, ip: str | None) -> TokenPair:
        async with self.db.system_tx() as c:
            acct = required(await (await c.execute("SELECT * FROM accounts WHERE id=%s", (principal.account_id,))).fetchone(), "acct")
            role = await self._role(c, acct, business_id)
            if role is None:
                raise AuthError("forbidden", "You don't have access to that business.", 403)
        return await self._issue(acct, business_id, role, "browser", ip)

    async def impersonate(self, operator: Principal, business_id: uuid.UUID, ip: str | None) -> TokenPair:
        """Operator support access: a short-lived owner-role token for one business, audited."""
        async with self.db.system_tx() as c:
            acct = required(await (await c.execute("SELECT * FROM accounts WHERE id=%s", (operator.account_id,))).fetchone(), "acct")
            ok = await (await c.execute("SELECT 1 FROM businesses WHERE id=%s", (business_id,))).fetchone()
        if not ok:
            raise AuthError("not_found", "Business not found.", 404)
        pair = await self._issue(acct, business_id, "owner", "operator-impersonation", ip, ttl=1800, imp=operator.account_id)
        async with self.db.tenant(business_id) as c:
            await c.execute("INSERT INTO audit_log (business_id, actor_account_id, actor_label, action, entity) VALUES (%s,%s,'operator','operator.impersonation','business')",
                            (business_id, operator.account_id))
        return pair

    async def authenticate(self, token: str, *, allow_pending: bool = False) -> Principal:
        try:
            claims = jwt.decode(token, self.s.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub", "sid"]})
        except jwt.ExpiredSignatureError as e:
            raise AuthError("token_expired", "Your session expired.") from e
        except jwt.PyJWTError as e:
            raise AuthError("invalid_token", "Invalid credentials.") from e
        if claims.get("typ") != "access":
            raise AuthError("invalid_token", "Invalid credentials.")
        sid = uuid.UUID(claims["sid"])
        if await self._is_revoked(sid):
            raise AuthError("session_revoked", "This session was signed out.")
        role = claims["role"]
        if role == "pending" and not allow_pending:
            raise AuthError("forbidden", "Choose a business first.", 403)
        acct = await self._account_phone(uuid.UUID(claims["sub"]))
        return Principal(uuid.UUID(claims["sub"]), sid, uuid.UUID(claims["bid"]) if claims.get("bid") else None, role, acct,
                         uuid.UUID(claims["imp"]) if claims.get("imp") else None)

    async def _is_revoked(self, sid: uuid.UUID) -> bool:
        now = time.monotonic()
        hit = self._revoked_cache.get(sid)
        if hit and now - hit[0] < 5:
            return hit[1]
        async with self.db.system_tx() as c:
            r = await (await c.execute("SELECT revoked_at, expires_at FROM auth_sessions WHERE id=%s", (sid,))).fetchone()
        revoked = r is None or r["revoked_at"] is not None or r["expires_at"] <= datetime.now(UTC)
        # a rotated session id is revoked by design; only the access token's own session id is checked here, and
        # an access token outlives its refresh rotation by at most its short TTL.
        self._revoked_cache[sid] = (now, revoked)
        return revoked

    async def _account_phone(self, account_id: uuid.UUID) -> str:
        async with self.db.system_tx() as c:
            r = await (await c.execute("SELECT phone, status FROM accounts WHERE id=%s", (account_id,))).fetchone()
        if r is None or r["status"] != "active":
            raise AuthError("invalid_token", "Invalid credentials.")
        return r["phone"]

    async def logout(self, principal: Principal) -> None:
        async with self.db.system_tx() as c:
            await c.execute("UPDATE auth_sessions SET revoked_at = now() WHERE family_id = (SELECT family_id FROM auth_sessions WHERE id=%s)", (principal.session_id,))
        self._revoked_cache.pop(principal.session_id, None)

    async def sessions(self, principal: Principal) -> list[dict[str, Any]]:
        """The shop owner sees every device signed in to the shop, with whose number it is; everyone else sees their own."""
        owner_view = principal.role == "owner" and principal.business_id is not None
        cond, args = ("s.business_id=%s", (principal.business_id,)) if owner_view else ("s.account_id=%s", (principal.account_id,))
        async with self.db.system_tx() as c:
            rows = await (await c.execute(
                f"""SELECT DISTINCT ON (s.family_id) s.id, s.family_id, s.device_label, s.ip, s.created_at, s.last_used_at, a.phone,
                           COALESCE(bu.name, a.name) AS name
                    FROM auth_sessions s JOIN accounts a ON a.id = s.account_id
                    LEFT JOIN business_users bu ON bu.account_id = s.account_id AND bu.business_id = s.business_id AND bu.deleted_at IS NULL
                    WHERE {cond} AND s.revoked_at IS NULL AND s.expires_at > now() ORDER BY s.family_id, s.created_at DESC""", args)).fetchall()  # noqa: S608 (cond is one of two fixed strings)
        rows = sorted(rows, key=lambda x: x["created_at"], reverse=True)
        cur = None
        async with self.db.system_tx() as c:
            r = await (await c.execute("SELECT family_id FROM auth_sessions WHERE id=%s", (principal.session_id,))).fetchone()
            cur = r["family_id"] if r else None
        return [{"id": str(x["family_id"]), "device": x["device_label"], "ip": x["ip"], "signed_in_at": x["created_at"], "current": x["family_id"] == cur,
                 "phone": x["phone"], "name": x["name"]} for x in rows]

    async def revoke_family(self, principal: Principal, family_id: uuid.UUID) -> bool:
        async with self.db.system_tx() as c:
            if principal.role == "owner" and principal.business_id is not None:       # the owner signs out any device of the shop
                r = await c.execute("UPDATE auth_sessions SET revoked_at = now() WHERE family_id=%s AND business_id=%s AND revoked_at IS NULL", (family_id, principal.business_id))
            else:
                r = await c.execute("UPDATE auth_sessions SET revoked_at = now() WHERE family_id=%s AND account_id=%s AND revoked_at IS NULL", (family_id, principal.account_id))
        self._revoked_cache.clear()
        return r.rowcount > 0


def expiry(seconds: int) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)
