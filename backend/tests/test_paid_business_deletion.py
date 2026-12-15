"""ADR 0086: deleting a business that makes money is not easy. Every console delete needs the exact name, a written reason and a fresh authenticator
code. A business that makes money (an active or past-due subscription, an invoice paid in the last 90 days, an open invoice) is never deleted at once:
the request waits for the OTHER admin's approval with their own fresh code; the asker can never approve it; alone, the one admin may confirm it after a
24-hour cooling-off. Requests expire after 72 hours; either admin can cancel. Every step is on the platform trail with the admin's username, and asking
and executing raise a High alert. The console's business list labels each business with its plan."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from salesai.api.routes.operator import plan_label
from tests.admin_helpers import admin_login, fresh_code, make_admin
from tests.test_api import V1
from tests.test_founder_sign_in import another_browser, bearer
from tests.test_two_admins import login_2, two_admins

REASON = "The owner closed the shop and asked us to remove it"


async def a_shop(world, *, paying: str | None = None):
    """A shop; `paying` makes it one that makes money: 'active' or 'past_due' (the subscription), 'paid' (an invoice paid 10 days ago), 'open' (an open invoice)."""
    shop = await world.make_shop(f"Paying Shop {uuid.uuid4().hex[:6]}")
    async with world.rt.db.system_tx() as c:
        if paying in ("active", "past_due"):
            await c.execute("""INSERT INTO subscriptions (business_id, plan, status) VALUES (%s,'growth',%s)
                               ON CONFLICT (business_id) DO UPDATE SET plan='growth', status=EXCLUDED.status""", (shop.business_id, paying))
        elif paying in ("paid", "open"):
            await c.execute(
                """INSERT INTO invoices (business_id, number, status, plan, period_start, period_end, lines, subtotal_paise, gst_paise, total_paise, due_at, paid_at)
                   VALUES (%s,%s,%s,'growth', now() - interval '40 days', now() - interval '10 days', '[]', 100000, 18000, 118000, now() - interval '5 days',
                           CASE WHEN %s = 'paid' THEN now() - interval '10 days' END)""",
                (shop.business_id, f"T-{uuid.uuid4().hex[:10]}", paying, paying))
    return shop


async def name_of(world, shop) -> str:
    async with world.rt.db.system_tx() as c:
        return (await (await c.execute("SELECT name FROM businesses WHERE id=%s", (shop.business_id,))).fetchone())["name"]


async def exists(world, shop) -> bool:
    """Still an open shop. A deleted shop is closed (ADR 0088): its row stays as a tombstone with its tax records."""
    async with world.rt.db.system_tx() as c:
        return await (await c.execute("SELECT 1 FROM businesses WHERE id=%s AND deleted_at IS NULL", (shop.business_id,))).fetchone() is not None


async def ask(client, world, shop, tokens, **over):
    body = {"confirm_name": await name_of(world, shop), "reason": REASON, "code": await fresh_code(world), **over}
    return await client.post(f"{V1}/operator/businesses/{shop.business_id}/deletion", headers=bearer(tokens), json=body)


async def trail(world, request_id: str) -> list[dict]:
    async with world.rt.db.system_tx() as c:
        return [dict(r) for r in await (await c.execute(
            "SELECT action, actor_label FROM platform_audit_log WHERE detail->>'request_id'=%s ORDER BY id", (request_id,))).fetchall()]


async def alerts(world, kind: str) -> list[dict]:
    async with world.rt.db.system_tx() as c:
        return [dict(r) for r in await (await c.execute("SELECT * FROM operator_alerts WHERE kind=%s ORDER BY id", (kind,))).fetchall()]


# ---------------------------------------------------------------- what "makes money" means

async def test_the_console_says_whether_a_business_makes_money_and_why(world, client):
    phone, secret = await make_admin(world)
    tokens = await admin_login(client, world.rt, phone, secret)
    for paying, why in ((None, []), ("active", ["subscription_active"]), ("past_due", ["subscription_past_due"]),
                        ("paid", ["paid_in_last_90_days"]), ("open", ["open_invoice"])):
        shop = await a_shop(world, paying=paying)
        facts = (await client.get(f"{V1}/operator/businesses/{shop.business_id}/deletion", headers=bearer(tokens))).json()
        assert facts["makes_money"] is bool(why) and facts["reasons"] == why, paying
        if paying == "paid":
            assert facts["received_90d_paise"] == 118000
        row = [t for t in (await client.get(f"{V1}/operator/businesses", headers=bearer(tokens))).json() if t["id"] == str(shop.business_id)][0]
        assert row["makes_money"] is bool(why)


def test_the_plan_label_says_trials_lapses_and_cancellations_plainly():
    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    assert plan_label("growth", "trialing", now + timedelta(days=4, hours=2), now) == "Trial · 5 days left"
    assert plan_label("growth", "trialing", now + timedelta(hours=3), now) == "Trial · 1 day left"
    assert plan_label("growth", "trialing", now - timedelta(minutes=1), now) == "Trial lapsed"
    assert plan_label("growth", "active", None, now) == "Growth"
    assert plan_label("starter", "past_due", None, now) == "Starter · payment overdue"
    assert plan_label("starter", "canceled", None, now) == "Cancelled (was Starter)"
    assert plan_label("pilot", "pilot", None, now) == "Pilot"
    assert plan_label("pilot", None, None, now) == "Pilot"


# ---------------------------------------------------------------- every delete: name, reason, fresh code

async def test_a_delete_needs_the_name_a_reason_and_a_fresh_code(world, client):
    phone, secret = await make_admin(world)
    tokens = await admin_login(client, world.rt, phone, secret)
    shop = await a_shop(world)
    assert (await ask(client, world, shop, tokens, confirm_name="wrong")).status_code == 422
    assert (await ask(client, world, shop, tokens, reason="because")).status_code == 422                 # fewer than 10 characters
    assert (await ask(client, world, shop, tokens, code="000000")).status_code == 401                    # a wrong code: nothing happens
    assert await exists(world, shop)
    r = await ask(client, world, shop, tokens)
    assert r.status_code == 200 and "business_keys" in r.json()["deleted"] and not await exists(world, shop)
    async with world.rt.db.system_tx() as c:
        a = await (await c.execute("SELECT actor_label, detail FROM platform_audit_log WHERE business_id=%s AND action='tenant.deleted'", (shop.business_id,))).fetchone()
    assert a["actor_label"] == "admin:founder" and a["detail"]["reason"] == REASON


async def test_the_old_delete_by_name_alone_is_gone(world, client):
    phone, secret = await make_admin(world)
    tokens = await admin_login(client, world.rt, phone, secret)
    shop = await a_shop(world)
    r = await client.delete(f"{V1}/operator/businesses/{shop.business_id}", headers=bearer(tokens), params={"confirm_name": await name_of(world, shop)})
    assert r.status_code in (404, 405) and await exists(world, shop)


# ---------------------------------------------------------------- a business that makes money: two people

async def test_a_paying_business_waits_for_the_other_admin(world, client, monkeypatch):
    phone, secret1, secret2 = await two_admins(world, monkeypatch)
    t1 = await admin_login(client, world.rt, phone, secret1)
    shop = await a_shop(world, paying="active")
    r = await ask(client, world, shop, t1)
    assert r.status_code == 202 and await exists(world, shop)
    req = r.json()["pending"]
    assert req["status"] == "pending" and req["asked_by_username"] == "founder" and req["mine"] is True
    assert (await ask(client, world, shop, t1)).status_code == 409                                     # one open request per business
    assert any(a["detail"]["request_id"] == req["id"] for a in await alerts(world, "paid_business_deletion_asked"))

    # the asker can never approve their own request while there is another admin
    own = await client.post(f"{V1}/operator/deletions/{req['id']}/approve", headers=bearer(t1), json={"code": await fresh_code(world, secret1)})
    assert own.status_code == 403 and await exists(world, shop)

    b2 = another_browser(client)
    t2 = await login_2(world, b2)
    listed = (await b2.get(f"{V1}/operator/deletions", headers=bearer(t2))).json()
    assert [x for x in listed if x["id"] == req["id"]][0]["mine"] is False
    bad = await b2.post(f"{V1}/operator/deletions/{req['id']}/approve", headers=bearer(t2), json={"code": "000000"})
    assert bad.status_code == 401 and await exists(world, shop)                                           # a fresh code of the approver, checked on the server
    ok = await b2.post(f"{V1}/operator/deletions/{req['id']}/approve", headers=bearer(t2), json={"code": await fresh_code(world, secret2)})
    assert ok.status_code == 200 and "business_keys" in ok.json()["deleted"] and not await exists(world, shop)
    steps = await trail(world, req["id"])
    assert [s["action"] for s in steps] == ["tenant.deletion_asked", "tenant.deletion_approved", "tenant.deleted"]
    assert [s["actor_label"] for s in steps] == ["admin:founder", "admin:cofounder", "admin:cofounder"]
    assert any(a["detail"]["request_id"] == req["id"] and a["severity"] == "high" for a in await alerts(world, "paid_business_deleted"))
    done = [x for x in (await b2.get(f"{V1}/operator/deletions", headers=bearer(t2))).json() if x["id"] == req["id"]][0]
    assert done["status"] == "executed" and done["decided_by_username"] == "cofounder" and done["business_name"]
    await b2.aclose()


async def test_the_other_admin_can_refuse_and_either_can_cancel(world, client, monkeypatch):
    phone, secret1, secret2 = await two_admins(world, monkeypatch)
    t1 = await admin_login(client, world.rt, phone, secret1)
    b2 = another_browser(client)
    t2 = await login_2(world, b2)
    shop = await a_shop(world, paying="paid")
    req = (await ask(client, world, shop, t1)).json()["pending"]
    assert (await client.post(f"{V1}/operator/deletions/{req['id']}/refuse", headers=bearer(t1), json={"code": await fresh_code(world, secret1)})).status_code == 403
    r = await b2.post(f"{V1}/operator/deletions/{req['id']}/refuse", headers=bearer(t2), json={"code": await fresh_code(world, secret2), "note": "They still pay"})
    assert r.status_code == 200 and r.json()["status"] == "refused" and await exists(world, shop)
    assert (await b2.post(f"{V1}/operator/deletions/{req['id']}/approve", headers=bearer(t2), json={"code": await fresh_code(world, secret2)})).status_code == 409

    again = (await ask(client, world, shop, t1)).json()["pending"]                                       # a new request after a refusal
    assert (await b2.post(f"{V1}/operator/deletions/{again['id']}/cancel", headers=bearer(t2))).json()["status"] == "cancelled"
    third = (await ask(client, world, shop, t1)).json()["pending"]
    assert (await client.post(f"{V1}/operator/deletions/{third['id']}/cancel", headers=bearer(t1))).json()["status"] == "cancelled"
    assert await exists(world, shop)
    assert [s["action"] for s in await trail(world, req["id"])] == ["tenant.deletion_asked", "tenant.deletion_refused"]
    assert [s["actor_label"] for s in await trail(world, again["id"])] == ["admin:founder", "admin:cofounder"]
    await b2.aclose()


async def test_a_request_expires_after_72_hours(world, client, monkeypatch):
    phone, secret1, secret2 = await two_admins(world, monkeypatch)
    t1 = await admin_login(client, world.rt, phone, secret1)
    shop = await a_shop(world, paying="open")
    req = (await ask(client, world, shop, t1)).json()["pending"]
    async with world.rt.db.console_tx() as c:
        await c.execute("UPDATE business_deletion_approvals SET asked_at = now() - interval '73 hours', expires_at = now() - interval '1 hour' WHERE id=%s", (req["id"],))
    listed = [x for x in (await client.get(f"{V1}/operator/deletions", headers=bearer(t1))).json() if x["id"] == req["id"]][0]
    assert listed["status"] == "expired"
    b2 = another_browser(client)
    t2 = await login_2(world, b2)
    assert (await b2.post(f"{V1}/operator/deletions/{req['id']}/approve", headers=bearer(t2), json={"code": await fresh_code(world, secret2)})).status_code == 409
    assert await exists(world, shop)
    assert [s["action"] for s in await trail(world, req["id"])] == ["tenant.deletion_asked", "tenant.deletion_expired"]
    await b2.aclose()


# ---------------------------------------------------------------- one admin alone: the same person, a day later, a new code

async def test_alone_the_admin_confirms_their_own_request_only_after_24_hours(world, client):
    phone, secret = await make_admin(world)
    tokens = await admin_login(client, world.rt, phone, secret)
    shop = await a_shop(world, paying="active")
    req = (await ask(client, world, shop, tokens)).json()["pending"]
    early = await client.post(f"{V1}/operator/deletions/{req['id']}/approve", headers=bearer(tokens), json={"code": await fresh_code(world)})
    assert early.status_code == 409 and early.json()["error"]["code"] == "cooling_off" and await exists(world, shop)
    async with world.rt.db.console_tx() as c:
        await c.execute("UPDATE business_deletion_approvals SET asked_at = now() - interval '25 hours' WHERE id=%s", (req["id"],))
    later = await client.post(f"{V1}/operator/deletions/{req['id']}/approve", headers=bearer(tokens), json={"code": await fresh_code(world)})
    assert later.status_code == 200 and not await exists(world, shop)
    assert [s["actor_label"] for s in await trail(world, req["id"])] == ["admin:founder"] * 3


async def test_the_database_itself_refuses_a_self_approval_inside_the_cooling_off(world, client):
    phone, secret = await make_admin(world)
    tokens = await admin_login(client, world.rt, phone, secret)
    shop = await a_shop(world, paying="active")
    req = (await ask(client, world, shop, tokens)).json()["pending"]
    with pytest.raises(psycopg.errors.CheckViolation):
        async with world.rt.db.console_tx() as c:
            await c.execute("UPDATE business_deletion_approvals SET status='approved', decided_by=asked_by, decided_at=now() WHERE id=%s", (req["id"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        async with world.rt.db.console_tx() as c:
            await c.execute("INSERT INTO business_deletion_approvals (business_id, business_name, reason, asked_by, asked_by_username, expires_at) "
                            "VALUES (NULL,'x','too short',%s,'founder', now() + interval '1 hour')", (uuid.uuid4(),))
    async with world.rt.db.console_tx() as c:
        await c.execute("UPDATE business_deletion_approvals SET status='cancelled', decided_at=now() WHERE id=%s", (req["id"],))


async def test_the_shop_role_cannot_see_deletion_requests(world):
    shop = await a_shop(world)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with world.rt.db.tenant(shop.business_id) as c:
            await c.execute("SELECT 1 FROM business_deletion_approvals")
