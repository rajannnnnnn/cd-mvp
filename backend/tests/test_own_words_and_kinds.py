"""The business's own words, and products versus services.

- "Everything else customers should know" (ADR 0067) is stored as typed and given to the writer when a question is not in the fixed
  fields. When the text answers it, nothing is logged; when it does not, the question becomes an unanswered question for the business
  and the chat is handed over, exactly as for a business with no such text.
- Every item is a product or a service (ADR 0067): a service has no stock and may say how long it takes; a product has no duration.
  The rules hold in the API models and in the database (migrations 0047, 0049)."""
from __future__ import annotations

import json
from decimal import Decimal as D

import psycopg
import pytest
from pydantic import ValidationError

from salesai.modules.agent.llm.local import LocalRulesProvider
from salesai.modules.catalog import PolicyIn, ProductIn, VariantIn, repo
from tests.world import Recorder, configure_fast, install_llm, settle

PROFILE = {"address": "12 MG Road, Pune 411001", "hours": "Mon-Sat 10am-8pm",
           "about": "Sharma Sarees, silk sarees since 1982.", "details": "We gift wrap every order for free."}


def _writer(not_there: bool):
    def script(req):
        if req.stage != "writer":
            return None
        return {"parts": ["Let me check that with the shop and get back to you." if not_there else "Yes, every order is gift wrapped free."],
                "not_in_own_words": not_there}
    return script


async def _ask(world, phone: str, not_there: bool):
    shop = await world.make_shop(profile=PROFILE)
    await configure_fast(world, shop)
    rec = Recorder(LocalRulesProvider(), _writer(not_there))
    old = install_llm(world, rec)
    try:
        await world.customer_says(shop, phone, "do you offer gift wrapping?")
        texts = await settle(world, shop, phone)
    finally:
        world.rt.agent.llm = old
    return shop, rec, texts


async def test_the_business_own_words_reach_the_writer_and_an_answer_there_logs_nothing(world):
    shop, rec, texts = await _ask(world, "+919700000201", not_there=False)
    writer = [r for r in rec.requests if r.stage == "writer"]
    assert writer and "We gift wrap every order for free." in json.dumps(writer[0].input, ensure_ascii=False)
    assert texts == ["Yes, every order is gift wrapped free."]
    assert await world.q(shop, "SELECT 1 FROM knowledge_gaps") == []
    assert await world.q(shop, "SELECT 1 FROM handoffs") == []


async def test_a_question_the_own_words_do_not_answer_is_saved_for_the_business_and_handed_over(world):
    shop, _, texts = await _ask(world, "+919700000202", not_there=True)
    assert texts
    gaps = await world.q(shop, "SELECT question FROM knowledge_gaps")
    assert gaps and "gift" in gaps[0]["question"].lower()
    [h] = await world.q(shop, "SELECT reason FROM handoffs")
    assert h["reason"] == "unknown_answer"


# ---------------------------------------------------------------- products and services

def _price() -> PolicyIn:
    return PolicyIn(disclosure="fixed", list_price=D("1500"))


def test_a_service_has_no_stock_and_a_product_has_no_duration():
    with pytest.raises(ValidationError):
        ProductIn(name="Bridal makeup", kind="service", variants=[VariantIn(name="Standard", stock_qty=3, policy=_price())])
    with pytest.raises(ValidationError):
        ProductIn(name="Silk saree", kind="product", variants=[VariantIn(name="Red", duration_min=60, policy=_price())])
    s = ProductIn(name="Bridal makeup", kind="service", variants=[VariantIn(name="Standard", availability="limited", duration_min=90,
                                                                              policy=_price())])
    assert s.variants[0].availability == "in_stock" and s.variants[0].duration_min == 90


def test_a_price_is_never_required():
    p = ProductIn(name="Bridal makeup", kind="service", variants=[VariantIn(name="Standard", policy=PolicyIn(disclosure="on_request"))])
    assert p.variants[0].policy.disclosure == "on_request"


async def test_the_database_keeps_the_kind_rules_and_a_kind_switch_clears_the_other_fields(world):
    shop = await world.make_shop()
    async with world.rt.db.tenant(shop.business_id) as c:
        pid = await repo.create_product(c, shop.business_id, ProductIn(
            name="Bridal makeup", kind="service", variants=[VariantIn(name="Standard", duration_min=90, policy=_price())]))
        p = await repo.get_product(c, pid)
    assert p.kind == "service" and p.variants[0].duration_min == 90 and p.variants[0].stock_qty is None
    with pytest.raises(psycopg.errors.CheckViolation):
        async with world.rt.db.tenant(shop.business_id) as c:
            await c.execute("UPDATE product_variants SET stock_qty=5 WHERE product_id=%s", (pid,))
    async with world.rt.db.tenant(shop.business_id) as c:
        await c.execute("UPDATE products SET kind='product' WHERE id=%s", (pid,))
        p = await repo.get_product(c, pid)
    assert p.kind == "product" and p.variants[0].duration_min is None
