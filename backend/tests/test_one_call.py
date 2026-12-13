"""One model call per turn where it is safe (ADR 0076): the compose call plans and drafts; the same rules and pricing engine decide; the draft
is sent only when it fits that decision and passes every check, with each price put in from the engine. Anything else is written by the
writer from the same plan, so the worst case is the old two calls. AGENT_CALLS=two is the old path, unchanged."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from decimal import Decimal

from salesai.modules.agent.llm import local_nlu
from salesai.modules.agent.pipeline import _money
from tests.world import Recorder, add_product, configure_fast, install_llm, llm_json, settle


def _phone() -> str:
    return f"+9199{uuid.uuid4().int % 10**8:08d}"


@contextmanager
def one_call(world, script):
    rec = Recorder(world.rt.agent.llm, script=script)
    old_llm, old_calls = install_llm(world, rec), world.rt.agent.calls
    world.rt.agent.calls = "one"
    try:
        yield rec
    finally:
        world.rt.agent.llm, world.rt.agent.calls = old_llm, old_calls


def compose(req, **fields):
    """The stand-in's own plan for this input, with the fields a test wants (the draft's words, a price question ...)."""
    return {**local_nlu.plan(req.input), "language": "en", "script": "latin", "action": "reply", **fields}


def stages(rec) -> list[str]:
    return [r.stage for r in rec.requests]


async def _turn(world, shop):
    [t] = await world.q(shop, "SELECT decision FROM turns ORDER BY created_at DESC LIMIT 1")
    return t["decision"]


# ---------------------------------------------------------------- without a database

def test_prices_are_written_the_way_people_read_rupees():
    assert _money(Decimal("4500.00"), "INR") == "₹4,500"
    assert _money(Decimal("125000"), "INR") == "₹1,25,000"
    assert _money(Decimal("999"), "INR") == "₹999"
    assert _money(Decimal("4500.50"), "INR") == "₹4,500.50"
    assert _money(Decimal("1500"), "USD") == "1,500 USD"


# ---------------------------------------------------------------- through the real stack

async def test_a_greeting_is_answered_with_one_model_call(world):
    shop = await world.make_shop()
    await configure_fast(world, shop)
    phone = _phone()

    def script(req):
        return compose(req, intent="greeting", parts=["Hi! What are you looking for today?"]) if req.stage == "compose" else None
    with one_call(world, script) as rec:
        await world.customer_says(shop, phone, "hi")
        texts = await settle(world, shop, phone)
    assert texts == ["Hi! What are you looking for today?"]
    assert "planner" not in stages(rec) and "writer" not in stages(rec)     # one call: no planner, no writer
    assert (await _turn(world, shop))["checks"]["path"] == "compose"


async def test_a_price_placeholder_is_filled_with_the_engines_price(world):
    shop = await world.make_shop()
    await configure_fast(world, shop)
    vid = await add_product(world, shop, "Silk saree", "4500")
    phone = _phone()

    def script(req):
        if req.stage == "compose":
            return compose(req, intent="price_query", ask="price", product_refs=[{"variant_id": str(vid)}],
                           parts=[f"The silk saree is {{price:{vid}}}."])
        return None
    with one_call(world, script) as rec:
        await world.customer_says(shop, phone, "silk saree price?")
        texts = await settle(world, shop, phone)
    assert texts == ["The silk saree is ₹4,500."]
    assert "writer" not in stages(rec) and "planner" not in stages(rec)


async def test_a_number_the_engine_did_not_issue_sends_the_reply_to_the_writer(world):
    shop = await world.make_shop()
    await configure_fast(world, shop)
    vid = await add_product(world, shop, "Silk saree", "4500")
    phone = _phone()

    def script(req):
        if req.stage == "compose":
            return compose(req, intent="price_query", ask="price", product_refs=[{"variant_id": str(vid)}],
                           parts=["Only ₹3,999 for you today!"])            # an invented price
        return None
    with one_call(world, script) as rec:
        await world.customer_says(shop, phone, "silk saree price?")
        texts = await settle(world, shop, phone)
    assert "writer" in stages(rec) and "planner" not in stages(rec)       # the planner is never run again
    assert not any("3,999" in t or "3999" in t for t in texts)             # the invented number never reached the customer
    d = await _turn(world, shop)
    assert d["checks"]["path"] == "compose->writer" and d["checks"]["fallback_reason"].startswith("checks_failed")


async def test_a_bargain_is_always_written_by_the_writer(world):
    shop = await world.make_shop()
    await configure_fast(world, shop)
    vid = await add_product(world, shop, "Silk saree", "4500", floor="3900")
    phone = _phone()

    def script(req):
        if req.stage == "compose":
            return compose(req, intent="counter_offer", ask="counter", lead_stage="negotiating",
                           product_refs=[{"variant_id": str(vid), "counter_price": "3000"}], parts=[f"Best I can do is {{price:{vid}}}"])
        return None
    with one_call(world, script) as rec:
        await world.customer_says(shop, phone, "3000 final?")
        await settle(world, shop, phone)
    assert "writer" in stages(rec)
    reason = (await _turn(world, shop))["checks"]["fallback_reason"]
    assert reason.startswith(("price_decision_", "decided_by_code")), reason


async def test_a_placeholder_for_a_price_the_engine_did_not_issue_is_never_filled(world):
    shop = await world.make_shop()
    await configure_fast(world, shop)
    vid = await add_product(world, shop, "Silk saree", "4500")
    phone = _phone()

    def script(req):                    # a product question: the engine quoted nothing, so there is no price to put in
        if req.stage == "compose":
            return compose(req, intent="product_inquiry", product_refs=[{"variant_id": str(vid)}], parts=[f"Yes! It is {{price:{vid}}}."])
        return None
    with one_call(world, script) as rec:
        await world.customer_says(shop, phone, "do you have silk sarees?")
        texts = await settle(world, shop, phone)
    assert "writer" in stages(rec)
    assert not any("{price" in t for t in texts)
    assert (await _turn(world, shop))["checks"]["fallback_reason"] == "placeholder_not_issued"


async def test_the_floor_never_reaches_the_compose_call(world):
    """INV-1: the compose call gets the planner's floor-free input."""
    shop = await world.make_shop()
    await configure_fast(world, shop)
    vid = await add_product(world, shop, "Silk saree", "4500", floor="3777")
    phone = _phone()

    def script(req):
        if req.stage == "compose":
            return compose(req, intent="price_query", ask="price", product_refs=[{"variant_id": str(vid)}], parts=[f"It is {{price:{vid}}}."])
        return None
    with one_call(world, script) as rec:
        await world.customer_says(shop, phone, "price of the silk saree? i can pay 3700")
        await settle(world, shop, phone)
    assert "3777" not in llm_json(rec)


async def test_two_calls_mode_is_the_old_path(world):
    shop = await world.make_shop()
    await configure_fast(world, shop)
    phone = _phone()
    rec = Recorder(world.rt.agent.llm)
    old_llm, old_calls = install_llm(world, rec), world.rt.agent.calls
    world.rt.agent.calls = "two"
    try:
        await world.customer_says(shop, phone, "hello")
        await settle(world, shop, phone)
    finally:
        world.rt.agent.llm, world.rt.agent.calls = old_llm, old_calls
    assert stages(rec)[:2] == ["planner", "writer"] and "compose" not in stages(rec)
