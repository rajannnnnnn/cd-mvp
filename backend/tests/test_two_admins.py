"""ADR 0085: the console has one or two admins, never more, and every one of them is four settings in the environment (ADMIN_n_USERNAME, _PHONE, _EMAIL,
_TOTP_SECRET). Sign-in is a username and an authenticator code; a wrong username looks exactly like a wrong code; the extra codes go to the admin who is
signing in; each admin has their own lock, sessions and trusted browsers; every console action is recorded under the admin's username; the database
refuses a third operator or a third state row on its own."""
from __future__ import annotations

import os
import time
import uuid
from unittest import mock

import psycopg
import pytest

from salesai.__main__ import _dispatch
from salesai.modules.auth import totp
from salesai.modules.auth.admin import configured_admins, enroll_admin, identity_fingerprint
from tests.admin_helpers import (
    A1,
    admin_login,
    code_for,
    forget_codes,
    fresh_code,
    make_admin,
    sign_in,
)
from tests.test_admin_auth import _settings
from tests.test_api import V1
from tests.test_founder_sign_in import another_browser, bearer

ADMIN2 = {"admin_2_username": "cofounder", "admin_2_phone": "+919999900002", "admin_2_email": "cofounder@chatdeal.example",
          "admin_2_totp_secret": "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"}
SECOND = dict(ADMIN2)


async def two_admins(world, monkeypatch) -> tuple[str, str, str]:
    """Admin 1 ("founder") and admin 2 ("cofounder"), both enrolled. Returns (admin 1's phone, admin 1's secret, admin 2's secret)."""
    for k, v in ADMIN2.items():
        monkeypatch.setattr(world.rt.settings, k, v)
    phone, secret = await make_admin(world)
    await forget_codes(world, ADMIN2["admin_2_phone"])
    await enroll_admin(world.rt.db, world.rt.settings, 2)
    return phone, secret, ADMIN2["admin_2_totp_secret"]


async def login_2(world, client) -> dict:
    return await admin_login(client, world.rt, ADMIN2["admin_2_phone"], ADMIN2["admin_2_totp_secret"], username="cofounder")


async def last_audit(world, action: str) -> dict:
    async with world.rt.db.system_tx() as c:
        return dict(await (await c.execute("SELECT * FROM platform_audit_log WHERE action=%s ORDER BY id DESC LIMIT 1", (action,))).fetchone())


# ---------------------------------------------------------------- the settings: one or two admins, four settings each, never a third

def test_admin_1_is_required_and_admin_2_is_all_four_settings_or_none():
    assert [a.username for a in configured_admins(_settings())] == ["founder"]
    with pytest.raises(ValueError, match="ADMIN_1_USERNAME"):
        _settings(admin_1_username="")
    with pytest.raises(ValueError, match="ADMIN_2_PHONE"):
        _settings(admin_2_username="cofounder", admin_2_email="cofounder@chatdeal.example", admin_2_totp_secret=SECOND["admin_2_totp_secret"])
    s = _settings(**SECOND)
    assert [(a.slot, a.username) for a in configured_admins(s)] == [(1, "founder"), (2, "cofounder")]


def test_the_two_admins_must_be_two_different_people():
    for part, value in (("username", "founder"), ("phone", "+919999900000"), ("email", "founder@chatdeal.example"),
                        ("totp_secret", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")):
        with pytest.raises(ValueError, match=f"ADMIN_2_{part.upper()}"):
            _settings(**{**SECOND, f"admin_2_{part}": value})


def test_usernames_phones_emails_and_secrets_are_checked():
    assert _settings(admin_1_username="  Founder.One ").admin_1_username == "founder.one"
    for bad in ("ab", "x" * 33, "no spaces", "émile", "a/b"):
        with pytest.raises(ValueError, match="ADMIN_1_USERNAME"):
            _settings(admin_1_username=bad)
    with pytest.raises(ValueError, match="ADMIN_2_PHONE"):
        _settings(**{**SECOND, "admin_2_phone": "not a number"})
    with pytest.raises(ValueError, match="ADMIN_2_EMAIL"):
        _settings(**{**SECOND, "admin_2_email": "nope"})
    with pytest.raises(ValueError, match="ADMIN_2_TOTP_SECRET"):
        _settings(**{**SECOND, "admin_2_totp_secret": "short"})


def test_a_third_admin_stops_start_up_whether_given_directly_or_in_the_environment():
    with pytest.raises(ValueError, match="ADMIN_3_PHONE"):
        _settings(admin_3_phone="+919999900003")
    from salesai.config import Settings
    for name in ("ADMIN_3_USERNAME", "ADMIN_9_EMAIL", "ADMIN_0_PHONE", "ADMIN_12_TOTP_SECRET"):
        with mock.patch.dict(os.environ, {name: "x"}, clear=True), pytest.raises(ValueError, match=name):
            Settings(_env_file=None, role="api")


def test_the_public_part_starts_without_any_admin():
    s = _settings(role="api", admin_1_username="", admin_1_phone="", admin_1_email="", admin_1_totp_secret="", admin_email_from="", master_key="",
                  admin_jwt_secret="", simulator_enabled=False)
    assert configured_admins(s) == []


def test_admin_enroll_takes_admin_1_or_2_and_nothing_else(monkeypatch, capsys):
    secret = totp.new_secret()
    monkeypatch.setenv("ADMIN_2_TOTP_SECRET", secret)
    monkeypatch.setenv("ADMIN_2_USERNAME", "cofounder")
    monkeypatch.setenv("ADMIN_2_EMAIL", "cofounder@chatdeal.example")
    assert _dispatch(["admin-enroll", "--show", "--admin", "2"]) == 0
    out = capsys.readouterr().out
    assert secret in out and "cofounder" in out and "admin 2" in out
    good = totp.code_at(secret, int(time.time() // 30))
    assert _dispatch(["admin-enroll", "--check", good, "--admin", "2"]) == 0
    assert _dispatch(["admin-enroll", "--admin", "3", "--show"]) == 2
    assert _dispatch(["admin-enroll", "--admin"]) == 2
    _dispatch(["admin-enroll", "--admin", "2", "--new-secret"])
    assert "ADMIN_2_TOTP_SECRET=" in capsys.readouterr().out


# ---------------------------------------------------------------- the database refuses a third

async def test_the_database_refuses_a_third_operator_and_a_third_state_row(world, monkeypatch):
    await two_admins(world, monkeypatch)
    async with world.rt.db.system_tx() as c:      # enrolment makes the operator account at first sign-in: fill up to the two allowed here
        n = (await (await c.execute("SELECT count(*) AS n FROM accounts WHERE platform_role='operator'")).fetchone())["n"]
        for _ in range(2 - n):
            await c.execute("INSERT INTO accounts (phone, name, platform_role) VALUES (%s,'Admin','operator')", (f"+9192{uuid.uuid4().int % 10**8:08d}",))
    third = f"+9193{uuid.uuid4().int % 10**8:08d}"
    with pytest.raises(psycopg.errors.CheckViolation, match="at most two console admins"):
        async with world.rt.db.system_tx() as c:
            await c.execute("INSERT INTO accounts (phone, name, platform_role) VALUES (%s,'Third','operator')", (third,))
    async with world.rt.db.system_tx() as c:
        acct = await (await c.execute("INSERT INTO accounts (phone, name) VALUES (%s,'Third') RETURNING id", (third,))).fetchone()
    with pytest.raises(psycopg.errors.CheckViolation):
        async with world.rt.db.system_tx() as c:
            await c.execute("UPDATE accounts SET platform_role='operator' WHERE id=%s", (acct["id"],))
    for slot in (1, 2, 3):
        with pytest.raises((psycopg.errors.UniqueViolation, psycopg.errors.CheckViolation)):
            async with world.rt.db.console_tx() as c:
                await c.execute("INSERT INTO admin_credentials (account_id, slot, username) VALUES (%s,%s,'third')", (acct["id"], slot))
    async with world.rt.db.console_tx() as c:
        assert (await (await c.execute("SELECT count(*) AS n FROM admin_credentials")).fetchone())["n"] == 2
        await c.execute("DELETE FROM accounts WHERE id=%s", (acct["id"],))


async def test_removing_admin_2_from_the_settings_demotes_them_and_ends_their_session(world, client, monkeypatch):
    await two_admins(world, monkeypatch)
    b2 = another_browser(client)
    tokens = await login_2(world, b2)
    assert (await b2.get(f"{V1}/operator/businesses", headers=bearer(tokens))).status_code == 200
    for k in ADMIN2:
        monkeypatch.setattr(world.rt.settings, k, "")
    assert (await b2.get(f"{V1}/operator/businesses", headers=bearer(tokens))).status_code == 401
    await make_admin(world)
    async with world.rt.db.console_tx() as c:
        ops = {r["phone"] for r in await (await c.execute("SELECT phone FROM accounts WHERE platform_role='operator'")).fetchall()}
    assert ops == {world.rt.settings.admin_1_phone}
    await b2.aclose()


# ---------------------------------------------------------------- signing in: username + code, codes to the right person

async def test_each_admin_signs_in_with_their_own_username_and_secret(world, client, monkeypatch):
    phone, secret1, secret2 = await two_admins(world, monkeypatch)
    t1 = await admin_login(client, world.rt, phone, secret1)
    b2 = another_browser(client)
    t2 = await login_2(world, b2)
    me1 = (await client.get(f"{A1}/auth/me", headers=bearer(t1))).json()
    me2 = (await b2.get(f"{A1}/auth/me", headers=bearer(t2))).json()
    assert (me1["username"], me1["other_admin"]) == ("founder", "cofounder") and (me2["username"], me2["other_admin"]) == ("cofounder", "founder")
    assert me2["phone"] == ADMIN2["admin_2_phone"] and me2["email"] == ADMIN2["admin_2_email"]
    # one admin's secret never opens the other's account
    assert (await sign_in(b2, world.rt, secret1, steps_ahead=1, username="cofounder")).status_code == 401
    await b2.aclose()


async def test_the_extra_codes_go_to_the_admin_signing_in(world, client, monkeypatch):
    await two_admins(world, monkeypatch)
    b2 = another_browser(client)
    r = (await sign_in(b2, world.rt, ADMIN2["admin_2_totp_secret"], username="cofounder")).json()
    assert r["step_up"] == "codes"
    assert (await b2.post(f"{A1}/auth/step-up/send", json={"ticket": r["ticket"], "channel": "whatsapp"})).status_code == 202
    assert (await b2.post(f"{A1}/auth/step-up/send", json={"ticket": r["ticket"], "channel": "email"})).status_code == 202
    to_2 = (await b2.get(f"{V1}/sim/inbox", params={"phone": ADMIN2["admin_2_phone"]})).json()
    assert {m["template_name"] for m in to_2} >= {"otp_login", "admin_login_code_email"}
    assert any(ADMIN2["admin_2_email"] in m["body"] for m in to_2 if m["template_name"] == "admin_login_code_email")
    await b2.aclose()


async def test_an_unknown_username_looks_exactly_like_a_wrong_code_and_locks_nobody(world, client, monkeypatch):
    phone, secret1, _ = await two_admins(world, monkeypatch)
    wrong_user = await client.post(f"{A1}/auth/sign-in", json={"username": "root", "code": code_for(world.rt, secret1)})
    wrong_code = await client.post(f"{A1}/auth/sign-in", json={"username": "founder", "code": "000000"})
    assert wrong_user.status_code == wrong_code.status_code == 401 and wrong_user.json() == wrong_code.json()
    a = await last_audit(world, "admin.sign_in_failed")
    assert a["detail"]["step"] == "authenticator"
    async with world.rt.db.system_tx() as c:
        tried = await (await c.execute(
            "SELECT detail FROM platform_audit_log WHERE action='admin.sign_in_failed' AND detail->>'username_tried'='root' ORDER BY id DESC LIMIT 1")).fetchone()
    assert tried is not None                                                         # the attempt is on the trail, with the name that was tried
    for _ in range(6):
        await client.post(f"{A1}/auth/sign-in", json={"username": "nobody", "code": "000000"})
    assert (await sign_in(client, world.rt, secret1, steps_ahead=1)).status_code == 200        # nobody was locked by them


async def test_wrong_codes_lock_only_the_admin_they_were_typed_for(world, client, monkeypatch):
    phone, secret1, secret2 = await two_admins(world, monkeypatch)
    for _ in range(5):
        await client.post(f"{A1}/auth/sign-in", json={"username": "cofounder", "code": "000000"})
    b2 = another_browser(client)
    assert (await sign_in(b2, world.rt, secret2, username="cofounder")).status_code == 429          # admin 2 is locked
    assert (await sign_in(client, world.rt, secret1)).status_code == 200                              # admin 1 is not
    assert (await last_audit(world, "admin.locked"))["actor_label"] == "admin:cofounder"
    await b2.aclose()


async def test_a_session_ends_when_any_of_that_admins_settings_change(world, client, monkeypatch):
    await two_admins(world, monkeypatch)
    b2 = another_browser(client)
    t2 = await login_2(world, b2)
    for name, value in (("admin_2_email", "someone.else@chatdeal.example"), ("admin_2_username", "renamed"), ("admin_2_totp_secret", totp.new_secret())):
        assert (await b2.get(f"{V1}/operator/businesses", headers=bearer(t2))).status_code == 200
        before = identity_fingerprint(configured_admins(world.rt.settings)[1])
        monkeypatch.setattr(world.rt.settings, name, value)
        assert identity_fingerprint(configured_admins(world.rt.settings)[1]) != before
        assert (await b2.get(f"{V1}/operator/businesses", headers=bearer(t2))).status_code == 401
        monkeypatch.setattr(world.rt.settings, name, ADMIN2[name])
    await b2.aclose()


async def test_enrolling_one_admin_leaves_the_other_signed_in(world, client, monkeypatch):
    phone, secret1, _ = await two_admins(world, monkeypatch)
    t1 = await admin_login(client, world.rt, phone, secret1)
    await enroll_admin(world.rt.db, world.rt.settings, 2)
    assert (await client.get(f"{V1}/operator/businesses", headers=bearer(t1))).status_code == 200
    assert (await last_audit(world, "admin.enrolled"))["actor_label"] == "admin:cofounder"


# ---------------------------------------------------------------- who did what

async def test_every_console_action_names_the_admin_who_did_it(world, client, monkeypatch):
    await two_admins(world, monkeypatch)
    shop = await world.make_shop(f"Audit Shop {uuid.uuid4().hex[:6]}")
    b2 = another_browser(client)
    t2 = await login_2(world, b2)
    assert (await b2.patch(f"{V1}/operator/businesses/{shop.business_id}", headers=bearer(t2), json={"ai_enabled": False})).status_code == 204
    assert (await b2.post(f"{V1}/operator/businesses/{shop.business_id}/break-glass", headers=bearer(t2),
                          json={"reason": "Checking a reported wrong price", "minutes": 5})).status_code == 201
    async with world.rt.db.system_tx() as c:
        rows = await (await c.execute("SELECT action, actor_label FROM platform_audit_log WHERE business_id=%s", (shop.business_id,))).fetchall()
    labels = {r["action"]: r["actor_label"] for r in rows}
    assert labels["operator.updated"] == labels["break_glass.opened"] == "admin:cofounder"
    activity = (await b2.get(f"{A1}/auth/activity", headers=bearer(t2))).json()
    mine = [a for a in activity if a["business_id"] == str(shop.business_id)]
    assert mine and all(a["who"] == "cofounder" for a in mine)
    events = (await b2.get(f"{A1}/auth/events", headers=bearer(t2))).json()
    assert any(e["action"] == "admin.signed_in" and e["who"] == "cofounder" for e in events)
    await b2.aclose()


async def test_each_admin_sees_the_others_live_sessions_but_can_end_only_their_own(world, client, monkeypatch):
    phone, secret1, _ = await two_admins(world, monkeypatch)
    t1 = await admin_login(client, world.rt, phone, secret1)
    b2 = another_browser(client)
    t2 = await login_2(world, b2)
    seen = (await client.get(f"{A1}/auth/sessions", headers=bearer(t1))).json()
    theirs = [s for s in seen if not s["mine"]]
    assert theirs and all(s["username"] == "cofounder" and s["status"] == "active" for s in theirs)
    assert all(s["username"] == "founder" for s in seen if s["mine"])
    r = await client.post(f"{A1}/auth/sessions/{theirs[0]['id']}/revoke", headers=bearer(t1), json={"code": await fresh_code(world, secret1)})
    assert r.status_code == 404                                                         # not yours to end
    assert (await b2.get(f"{V1}/operator/businesses", headers=bearer(t2))).status_code == 200
    await b2.aclose()
