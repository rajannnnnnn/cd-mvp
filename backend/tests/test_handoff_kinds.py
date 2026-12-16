"""ADR 0089: a hand-over is either FULL (the customer asked for a person or complained: the AI says it once and steps back) or a PING (the
business is told, the AI keeps helping). The owner sees one item per chat, with its categories, the conversation around the moment it was
raised, and how many messages came after; the same kind of need in the same chat never pings twice."""
from __future__ import annotations

from tests.test_api import PRODUCT, V1, hdr, owner
from tests.world import settle


async def test_a_request_for_a_person_is_a_full_hand_over_shown_once_with_its_conversation(world, client):
    shop, tok = await owner(world, client)
    await client.post(f"{V1}/products", headers=hdr(tok), json=PRODUCT)
    phone = "+919811100021"
    await world.customer_says(shop, phone, "hi, do you have silk sarees?")
    await settle(world, shop, phone, want=1)
    await world.customer_says(shop, phone, "I want to talk to the owner please")
    await settle(world, shop, phone, want=2)                                      # the one hand-over message still goes out
    conv = await world.conv(shop, phone)
    assert conv["ai_paused_until"] is not None and conv["ai_paused_reason"] == "handoff"   # the AI stepped back

    await world.customer_says(shop, phone, "can I speak to a human")             # the same need again: no second item, no second ping
    await world.customer_says(shop, phone, "hello??")
    await world.drain()
    hs = (await client.get(f"{V1}/handoffs", headers=hdr(tok))).json()
    assert len(hs) == 1
    h = hs[0]
    assert h["kind"] == "full" and h["category"] == "reply" and h["reasons"] == ["customer_asked_human"]
    assert [e["who"] for e in h["excerpt"]][-2:] == ["customer", "ai"]           # the moment it was raised: the ask and the AI's one reply
    assert "talk to the owner" in h["excerpt"][-2]["text"] and len(h["excerpt"]) <= 4
    assert h["more_after"] == 2                                                   # the two messages since then: "+2 more"
    assert len(await world.q(shop, "SELECT 1 FROM handoffs WHERE status='open'")) == 1

    assert (await client.post(f"{V1}/handoffs/{h['id']}/resolve", headers=hdr(tok))).status_code == 204
    assert (await client.get(f"{V1}/handoffs", headers=hdr(tok))).json() == []
    assert (await world.conv(shop, phone))["ai_paused_until"] is None              # handled: the AI is back


async def test_a_question_the_ai_cannot_answer_is_a_ping_and_the_ai_keeps_helping(world, client):
    shop, tok = await owner(world, client)
    await client.post(f"{V1}/products", headers=hdr(tok), json=PRODUCT)
    phone = "+919811100022"
    await world.customer_says(shop, phone, "do you offer gift wrapping?")
    await settle(world, shop, phone, want=1)
    assert (await world.conv(shop, phone))["ai_paused_until"] is None
    [h] = (await client.get(f"{V1}/handoffs", headers=hdr(tok))).json()
    assert h["kind"] == "ping" and h["category"] == "question" and h["more_after"] == 0
    assert h["excerpt"][0]["who"] == "customer" and "gift wrapping" in h["excerpt"][0]["text"]
