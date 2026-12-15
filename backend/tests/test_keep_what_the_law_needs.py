"""ADR 0088: nothing important is deleted by accident, a closed shop keeps its tax records, a customer can be erased, and the rolling
windows never go below the law's floors."""
from __future__ import annotations

import psycopg
import pytest
from psycopg.rows import dict_row
from pydantic import ValidationError

from salesai.config import Settings
from salesai.modules.tenants.lifecycle import close_tenant
from salesai.scheduler import Scheduler
from tests.test_api import PRODUCT, V1, hdr, login, owner

ANCIENT = "now() - interval '500 days'"


async def _super(pg_urls, sql: str, *args):
    async with await psycopg.AsyncConnection.connect(pg_urls["super"], autocommit=True, row_factory=dict_row) as c:
        cur = await c.execute(sql, args or None)
        return await cur.fetchall() if cur.description else cur.rowcount


async def _tenant(world, shop, sql: str, *args) -> None:
    async with world.rt.db.tenant(shop.business_id) as c:
        await c.execute(sql, args or None)


# ---------------------------------------------------------------- the floors

def test_a_window_below_its_legal_floor_stops_start_up(rt):
    base = rt.settings.model_dump()
    for name, bad in (("chat_retention_days", 100), ("sign_in_record_days", 30), ("invalid_webhook_retention_days", 3),
                      ("billing_retention_days", 1000), ("account_retention_days", 30)):
        with pytest.raises(ValidationError, match="legal minimum"):
            Settings(**{**base, name: bad})
    Settings(**{**base, "chat_retention_days": 0, "turn_retention_days": 0})          # 0 = keep while the shop is open: allowed
    with pytest.raises(ValidationError, match="AI_FULL_TEXT_DAYS"):
        Settings(**{**base, "ai_full_text_days": 500})


async def test_the_database_refuses_windows_below_the_floor_too(rt):
    async with rt.db.system_tx() as c:
        with pytest.raises(psycopg.errors.RaiseException, match="8 years"):
            await c.execute("SELECT purge_closed_shop(gen_random_uuid(), 100)")


# ---------------------------------------------------------------- soft delete

async def test_deleting_a_product_keeps_it_hidden_and_the_shop_cannot_hard_delete(world, client, pg_urls):
    shop, tok = await owner(world, client, "Soft Shop")
    pid = (await client.post(f"{V1}/products", headers=hdr(tok), json=PRODUCT)).json()["id"]
    assert (await client.delete(f"{V1}/products/{pid}", headers=hdr(tok))).status_code == 204
    assert await world.q(shop, "SELECT 1 FROM products WHERE id=%s", pid) == []                  # gone for the shop and the AI
    assert await world.q(shop, "SELECT 1 FROM catalog_public WHERE product_id=%s", pid) == []
    assert (await client.delete(f"{V1}/products/{pid}", headers=hdr(tok))).status_code == 404     # deleting twice finds nothing
    [p] = await _super(pg_urls, "SELECT deleted_at, deleted_by FROM catalog.products WHERE id=%s", pid)   # but the row is kept
    assert p["deleted_at"] is not None and p["deleted_by"] is not None
    assert all(v["deleted_at"] is not None for v in await _super(pg_urls, "SELECT deleted_at FROM catalog.product_variants WHERE product_id=%s", pid))
    for stmt in ("DELETE FROM products", "DELETE FROM business_users", "DELETE FROM offers", "DELETE FROM style_examples", "DELETE FROM media_images"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await _tenant(world, shop, stmt)
    with pytest.raises(psycopg.errors.RaiseException, match="not allowed"):
        await _tenant(world, shop, "SELECT soft_delete('customers', gen_random_uuid(), NULL)")


async def test_a_removed_member_loses_the_shop_and_can_be_added_again(world, client, pg_urls):
    shop, tok = await owner(world, client, "Team Shop")
    member = {"phone": "+919811100088", "name": "Staffer", "role": "staff"}
    mid = (await client.post(f"{V1}/team", headers=hdr(tok), json=member)).json()["id"]
    assert (await client.delete(f"{V1}/team/{mid}", headers=hdr(tok))).status_code == 204
    st = await login(client, member["phone"])
    assert (await client.get(f"{V1}/business", headers=hdr(st))).status_code in (401, 403, 404)     # no shop left for them
    assert len(await _super(pg_urls, "SELECT 1 FROM core.business_users WHERE id=%s AND deleted_at IS NOT NULL", mid)) == 1
    assert (await client.post(f"{V1}/team", headers=hdr(tok), json=member)).status_code == 201       # the old row never blocks a new one
    assert [m["phone"] for m in (await client.get(f"{V1}/team", headers=hdr(tok))).json()].count(member["phone"]) == 1


# ---------------------------------------------------------------- closing a shop

async def test_closing_a_shop_keeps_its_tax_records_and_removes_the_rest(world, client, rt, pg_urls, monkeypatch):
    shop, tok = await owner(world, client, "Closing Shop")
    await client.post(f"{V1}/products", headers=hdr(tok), json=PRODUCT)
    await world.customer_says(shop, "+919600000901", "hello")
    await world.drain(["inbound.events", "conversation.events"])
    await _tenant(world, shop, "INSERT INTO audit_log (business_id, actor_label, action, entity) VALUES (%s,'owner','x','business')", shop.business_id)

    counts = await close_tenant(rt.db, shop.business_id, rt.queue)
    assert counts["products"] >= 1 and counts["business_keys"] >= 0
    bid = shop.business_id
    [b] = await _super(pg_urls, "SELECT status, deleted_at, slug, ai_enabled FROM core.businesses WHERE id=%s", bid)
    assert b["status"] == "churned" and b["deleted_at"] is not None and b["slug"].startswith("closed-") and not b["ai_enabled"]
    assert await _super(pg_urls, "SELECT 1 FROM catalog.products WHERE business_id=%s", bid) == []
    assert await _super(pg_urls, "SELECT 1 FROM core.business_keys WHERE business_id=%s", bid) == []
    assert all(n["phone_number_id"].startswith("closed:") for n in await _super(pg_urls, "SELECT phone_number_id FROM core.whatsapp_numbers WHERE business_id=%s", bid))
    assert len(await _super(pg_urls, "SELECT 1 FROM chat.conversations WHERE business_id=%s", bid)) == 1    # chats leave on their window
    assert len(await _super(pg_urls, "SELECT 1 FROM audit.audit_log WHERE business_id=%s", bid)) >= 1
    rt.auth._revoked_cache.clear()                                    # sign-ins are remembered 5 seconds; the session rows are gone
    assert (await client.get(f"{V1}/business", headers=hdr(tok))).status_code in (401, 403, 404)
    assert not any((await close_tenant(rt.db, bid, rt.queue)).values())                               # closing twice changes nothing

    with pytest.raises(psycopg.errors.ForeignKeyViolation):                                             # the database itself keeps the records
        await _super(pg_urls, "DELETE FROM core.businesses WHERE id=%s", bid)
    rules = {r["t"]: r["d"] for r in await _super(pg_urls, """SELECT conrelid::regclass::text AS t, confdeltype AS d FROM pg_constraint
                                                               WHERE contype='f' AND conrelid::regclass::text IN ('invoices','payments','subscriptions','usage_notices','audit_log')
                                                                 AND confrelid::regclass::text IN ('businesses','invoices')""")}
    assert rules == dict.fromkeys(("invoices", "payments", "subscriptions", "usage_notices", "audit_log"), "r")

    # a closed shop's chats go on the erasure window even when the chat window keeps chats forever
    await _super(pg_urls, f"UPDATE chat.conversations SET created_at={ANCIENT}, last_inbound_at={ANCIENT}, last_outbound_at={ANCIENT} WHERE business_id=%s", bid)  # noqa: S608
    monkeypatch.setattr(rt.settings, "chat_retention_days", 0)
    await Scheduler(rt).tick_retention()
    assert await _super(pg_urls, "SELECT 1 FROM chat.conversations WHERE business_id=%s", bid) == []
    assert len(await _super(pg_urls, "SELECT 1 FROM core.businesses WHERE id=%s", bid)) == 1               # the tombstone stays

    # after the billing period, the tombstone and its records go
    await _super(pg_urls, "UPDATE core.businesses SET deleted_at = now() - interval '3000 days' WHERE id=%s", bid)
    out = await Scheduler(rt).tick_retention()
    assert out["closed_shops_purged"] >= 1
    assert await _super(pg_urls, "SELECT 1 FROM core.businesses WHERE id=%s", bid) == []


# ---------------------------------------------------------------- customer erasure

async def test_an_erased_customer_is_hidden_at_once_and_removed_after_the_legal_year(world, client, pg_urls):
    shop, tok = await owner(world, client, "Erase Shop")
    phone = "+919600000902"
    await world.customer_says(shop, phone, "hello")
    await world.drain(["inbound.events", "conversation.events"])
    [cust] = (await client.get(f"{V1}/customers", headers=hdr(tok))).json()["items"]
    assert (await client.post(f"{V1}/customers/{cust['id']}/erase", headers=hdr(tok))).status_code == 204
    assert (await client.get(f"{V1}/customers", headers=hdr(tok))).json()["items"] == []
    assert (await client.get(f"{V1}/conversations", headers=hdr(tok))).json()["items"] == []
    assert (await client.post(f"{V1}/customers/{cust['id']}/erase", headers=hdr(tok))).status_code == 404
    [row] = await _super(pg_urls, "SELECT wa_id, erased_wa_id, name, opted_out FROM chat.customers WHERE id=%s", cust["id"])
    assert row["wa_id"].startswith("erased:") and row["erased_wa_id"] == phone.lstrip("+") and row["opted_out"]

    await world.customer_says(shop, phone, "hello again")                       # the same number later is a new customer
    await world.drain(["inbound.events", "conversation.events"])
    [again] = (await client.get(f"{V1}/customers", headers=hdr(tok))).json()["items"]
    assert again["id"] != cust["id"] and again["phone"] == phone

    old = await _super(pg_urls, "SELECT id FROM chat.conversations WHERE customer_id=%s", cust["id"])
    await _super(pg_urls, f"""UPDATE chat.conversations SET created_at={ANCIENT}, last_inbound_at={ANCIENT}, last_outbound_at={ANCIENT},
                                  last_owner_reply_at=NULL WHERE customer_id=%s""", cust["id"])  # noqa: S608
    await _super(pg_urls, f"UPDATE chat.customers SET last_seen_at={ANCIENT} WHERE id=%s", cust["id"])  # noqa: S608
    await Scheduler(world.rt).tick_retention()
    assert await _super(pg_urls, "SELECT 1 FROM chat.customers WHERE id=%s", cust["id"]) == []
    assert await _super(pg_urls, "SELECT 1 FROM chat.messages WHERE conversation_id = ANY(%s)", [o["id"] for o in old]) == []
    assert len(await _super(pg_urls, "SELECT 1 FROM chat.customers WHERE id=%s", again["id"])) == 1


async def test_ai_full_text_is_blanked_before_the_record_goes(world, client, pg_urls):
    shop, _ = await owner(world, client, "Text Shop")
    await world.customer_says(shop, "+919600000903", "hello")
    await world.drain(["inbound.events", "conversation.events"])
    [conv] = await world.q(shop, "SELECT id FROM conversations")
    for age in ("40 days", "1 day"):
        await _tenant(world, shop, f"""INSERT INTO ai_steps (business_id, conversation_id, seq, kind, stage, ok, prompt, output, created_at)
                                     VALUES (%s,%s,1,'model','retention-test',true,'the prompt','{{"a":1}}', now() - interval '{age}')""",  # noqa: S608
                      shop.business_id, conv["id"])
    await Scheduler(world.rt).tick_retention()
    rows = await world.q(shop, "SELECT prompt, output, created_at > now() - interval '2 days' AS recent FROM ai_steps WHERE stage='retention-test'")
    assert {(r["recent"], r["prompt"] is None) for r in rows} == {(True, False), (False, True)}
