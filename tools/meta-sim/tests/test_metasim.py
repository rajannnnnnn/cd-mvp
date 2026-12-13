"""The stand-in for Meta and the phones, tested on its own: it imports nothing from the product, and the product imports nothing from it."""
from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from metasim import app as appmod

PLATFORM = {"Authorization": "Bearer SIMTOKEN-platform"}
SHOP = {"Authorization": "Bearer SIMTOKEN-business-1"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """A clean simulator for each test, with the product's webhook endpoint replaced by a recorder that answers 200."""
    sim = appmod.sim
    sim.msgs.clear(); sim.wire.clear(); sim.last_customer_msg.clear(); sim.media.clear(); sim.settings.fail_next.clear(); sim.typing_until.clear()
    sim.phones.clear(); sim.phones.update({"919800001001": appmod._phone_doc({}), "919800001002": appmod._phone_doc({})})
    sim.settings.phone_offline = False; sim.settings.read_receipts = True
    sim.settings.sent_ms = sim.settings.delivered_ms = sim.settings.read_ms = [1, 2]
    sent: list[dict] = []

    async def send_webhook(payload, label):
        sent.append(payload)
        sim.log_wire("webhook_out", label=label, attempt=1, status=200, ms=7, error=None, body=payload)
        return 200, 7
    monkeypatch.setattr(sim, "send_webhook", send_webhook)
    return sent


def call(method: str, url: str, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=appmod.app), base_url="http://sim.test") as c:
            return await c.request(method, url, **kw)
    return asyncio.run(go())


def test_the_browser_script_and_the_popup_are_served_for_the_products_sign_up_button():
    js = call("GET", "/sdk.js")
    assert js.status_code == 200 and "login:function" in js.text and "sim_code" in js.text and "window.FB" in js.text
    page = call("GET", "/sim/app/signup").text
    assert "Connect your WhatsApp number" in page and "Mobile number" in page
    assert "Facebook" not in page and "portfolio" not in page.lower()                                                      # a mobile number and a code, nothing else is asked
    assert "Sharma Sarees" not in page and "97000 00002" not in page and 'value="' not in page.split("<script>")[0]            # nothing is filled in for the person


def test_signing_up_creates_the_shops_number_and_the_code_buys_its_token():
    r = call("POST", "/sim/api/signup/create", json={"name": "Priya Silks", "display": "+91 97000 00055", "coexistence": True}).json()
    assert r["code"] == "sim-code-" + r["phone_number_id"] and r["coexistence"] is True
    tok = call("GET", "/v21.0/oauth/access_token", params={"client_id": "x", "client_secret": "y", "code": r["code"]}).json()["access_token"]
    info = call("GET", f"/v21.0/{r['phone_number_id']}", headers={"Authorization": f"Bearer {tok}"}, params={"fields": "display_phone_number,verified_name,quality_rating"}).json()
    assert info["display_phone_number"] == "+91 97000 00055" and info["verified_name"] == "Priya Silks"
    again = call("POST", "/sim/api/signup/create", json={"name": "Priya Silks", "display": "+919700000055"}).json()
    assert again["phone_number_id"] == r["phone_number_id"]                    # the same number is the same account, not a second one


def test_a_login_code_arrives_on_the_phone_as_the_template_says_and_is_marked_in_the_audit():
    body = {"messaging_product": "whatsapp", "to": "919800001001", "type": "template",
            "template": {"name": "otp_login", "language": {"code": "en"}, "components": [{"type": "body", "parameters": [{"type": "text", "text": "483921"}]}]}}
    assert call("POST", "/v21.0/sim-platform/messages", json=body, headers=PLATFORM).status_code == 200
    phone = call("GET", "/sim/api/phone/919800001001").json()
    plat = next(c for c in phone["chats"] if c["kind"] == "platform")
    assert "483921" in plat["last"]["text"] and "login code" in plat["last"]["text"]
    audit = call("GET", "/sim/api/audit", params={"phone": "919800001001"}).json()
    assert audit["summary"]["otp_codes_delivered"] == 1 and audit["rows"][0]["otp"] is True and audit["rows"][0]["template"] == "otp_login"


def test_a_template_meta_does_not_know_is_refused_like_meta_refuses_it():
    body = {"messaging_product": "whatsapp", "to": "919800001001", "type": "template", "template": {"name": "no_such_template", "language": {"code": "en"}}}
    r = call("POST", "/v21.0/sim-platform/messages", json=body, headers=PLATFORM)
    assert r.status_code == 404 and r.json()["error"]["code"] == 132001


def test_free_text_needs_the_customer_to_have_written_in_the_last_day(fresh):
    text = {"messaging_product": "whatsapp", "to": "919800001002", "type": "text", "text": {"body": "hello"}}
    assert call("POST", "/v21.0/sim-pn-1/messages", json=text, headers=SHOP).json()["error"]["code"] == 131047
    call("POST", "/sim/api/customer/send", json={"pnid": "sim-pn-1", "customer": "919800001002", "text": "hi"})
    assert call("POST", "/v21.0/sim-pn-1/messages", json=text, headers=SHOP).status_code == 200
    assert fresh and fresh[0]["entry"][0]["changes"][0]["value"]["messages"][0]["text"]["body"] == "hi"


def test_a_voice_note_can_be_downloaded_by_the_product_with_the_shops_token():
    data = base64.b64encode(b"OggS-fake-audio").decode()
    call("POST", "/sim/api/customer/send", json={"pnid": "sim-pn-1", "customer": "919800001003", "kind": "audio", "media_b64": data})
    media_id = next(iter(appmod.sim.media))
    meta = call("GET", f"/v21.0/{media_id}", headers=SHOP).json()
    assert meta["id"] == media_id and meta["url"].endswith(f"/sim/media/{media_id}")
    assert call("GET", f"/sim/media/{media_id}", headers=SHOP).content == b"OggS-fake-audio"
    assert call("GET", f"/sim/media/{media_id}").status_code == 404                     # no token, no file


def test_the_phone_lists_a_chat_with_every_number_newest_first_including_ones_not_yet_used():
    call("POST", "/sim/api/customer/send", json={"pnid": "sim-pn-1", "customer": "919800001004", "text": "price of red saree?"})
    chats = call("GET", "/sim/api/phone/919800001004").json()["chats"]
    assert chats[0]["pnid"] == "sim-pn-1" and chats[0]["last"]["text"] == "price of red saree?"
    assert {c["pnid"] for c in chats} >= {"sim-pn-1", "sim-platform"}                  # the platform sender is a contact too, with no messages yet
    assert next(c for c in chats if c["pnid"] == "sim-platform")["messages"] == 0


def test_the_audit_lists_each_message_with_its_ticks_the_products_answer_time_and_exports_csv():
    async def scenario():                                              # one event loop, as in a running server, so the ticks can advance in the background
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=appmod.app), base_url="http://sim.test") as c:
            await c.post("/sim/api/customer/send", json={"pnid": "sim-pn-1", "customer": "919800001005", "text": "hi"})
            reply = {"messaging_product": "whatsapp", "to": "919800001005", "type": "text", "text": {"body": "Namaste! How can I help?"}}
            await c.post("/v21.0/sim-pn-1/messages", json=reply, headers=SHOP)
            await asyncio.sleep(0.3)
            return (await c.get("/sim/api/audit", params={"phone": "919800001005"})).json(), await c.get("/sim/api/audit.csv", params={"phone": "919800001005"})
    a, csv = asyncio.run(scenario())
    assert [r["direction"] for r in a["rows"]] == ["phone -> business", "business -> phone (API)"]
    first, second = a["rows"]
    assert first["product_ack_ms"] == 7 and first["webhooks_to_product"][0]["status"] == 200
    assert second["status"] in ("sent", "delivered", "read") and second["sent_at"] is not None
    assert a["summary"]["from_phone"] == 1 and a["summary"]["to_phone"] == 1 and a["summary"]["webhook_failures"] == 0 and a["summary"]["avg_first_reply_s"] is not None
    assert csv.headers["content-type"].startswith("text/csv") and "Namaste! How can I help?" in csv.text and csv.text.splitlines()[0].startswith("time,phone,business")


def test_an_audit_can_be_limited_to_one_business_number():
    call("POST", "/sim/api/customer/send", json={"pnid": "sim-pn-1", "customer": "919800001006", "text": "hello shop"})
    assert call("GET", "/sim/api/audit", params={"phone": "919800001006", "pnid": "sim-platform"}).json()["rows"] == []
    assert len(call("GET", "/sim/api/audit", params={"phone": "919800001006", "pnid": "sim-pn-1"}).json()["rows"]) == 1


# ---------------------------------------------------------------- real phones: any number is a phone, phones chat with each other, each keeps its own contacts

def session():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=appmod.app), base_url="http://sim.test")


async def settle() -> None:
    await asyncio.sleep(0.1)                                    # the delivery ticks run as background tasks inside this one event loop


def test_a_phone_can_be_closed_and_opened_again():
    async def go():
        async with session() as c:
            made = (await c.post("/sim/api/phones", json={"number": "+91 98000 05001"})).json()
            await c.post("/sim/api/phones/919800005001/send", json={"to": "919800001001", "text": "hello"})
            closed = (await c.patch("/sim/api/phones/919800005001", json={"open": False})).json()
            gone = await c.delete("/sim/api/phones/919800005001")
            again = (await c.post("/sim/api/phones", json={"number": "919800005001"})).json()
            return made, closed, gone.status_code, again, (await c.get("/sim/api/state")).json()
    made, closed, gone, again, state = asyncio.run(go())
    assert made["wa"] == "919800005001" and made["open"] is True and closed["open"] is False and again["open"] is True
    assert gone == 200 and again["wa"] == "919800005001"                                # destroying it was possible, and the same number can have a new phone
    assert any(m["text"] == "hello" for m in state["messages"])                    # what it said stays


def test_the_one_reserved_number_is_the_sender_of_sign_in_codes_and_is_not_a_phone():
    async def go():
        async with session() as c:
            state = (await c.get("/sim/api/state")).json()
            return state["reserved"], await c.post("/sim/api/phones", json={"number": state["reserved"]}), await c.post("/sim/api/businesses", json={"display": "+919700000077", "kind": "platform"})
    reserved, refused, second = asyncio.run(go())
    assert reserved == "919700000000" and refused.status_code == 409 and "reserved" in str(second.json())


def test_phones_chat_with_each_other_and_the_ticks_follow_the_other_phone_opening_the_chat(fresh):
    async def go():
        async with session() as c:
            sent = (await c.post("/sim/api/phones/919800001001/send", json={"to": "919800001002", "text": "are you free?"})).json()
            await settle()
            mid = next(m for m in (await c.get("/sim/api/state")).json()["messages"] if m["id"] == sent["id"])
            await c.post("/sim/api/phones/919800001002/open", json={"partner": "919800001001"})
            end = next(m for m in (await c.get("/sim/api/state")).json()["messages"] if m["id"] == sent["id"])
            return mid, end
    mid, end = asyncio.run(go())
    assert (mid["from"], mid["to"], mid["status"]) == ("919800001001", "919800001002", "delivered")      # delivered to the phone, not yet read
    assert end["status"] == "read" and "read" in end["marks"]
    assert fresh == []                                                                                   # nothing about a chat between two phones reaches the product


def test_contacts_belong_to_one_phone_and_nothing_is_saved_universally():
    async def go():
        async with session() as c:
            await c.patch("/sim/api/phones/919800001001", json={"contacts": {"919800001002": "Ravi"}, "profile": "Asha"})
            return (await c.get("/sim/api/state")).json()["phones"]
    phones = asyncio.run(go())
    assert phones["919800001001"]["contacts"] == {"919800001002": "Ravi"} and phones["919800001001"]["profile"] == "Asha"
    assert phones["919800001002"]["contacts"] == {} and phones["919800001002"]["profile"] == ""         # the other phone knows nothing of it


def test_only_numbers_that_exist_in_the_sandbox_can_be_messaged():
    async def go():
        async with session() as c:
            nobody = await c.post("/sim/api/phones/919800001001/send", json={"to": "919811122233", "text": "hi"})
            shop = await c.post("/sim/api/phones/919800001001/send", json={"to": "919700000001", "text": "do you have sarees?"})
            return nobody, shop
    nobody, shop = asyncio.run(go())
    assert nobody.status_code == 404 and nobody.json()["error"] == "not_on_whatsapp"
    assert shop.status_code == 200                                                                      # a shop's number exists: the product hears it as a customer message


def test_a_blocked_number_cannot_be_messaged_and_what_it_sends_is_never_delivered():
    async def go():
        async with session() as c:
            await c.patch("/sim/api/phones/919800001001", json={"blocked": ["919800001002"]})
            refused = await c.post("/sim/api/phones/919800001001/send", json={"to": "919800001002", "text": "hi"})
            sent = (await c.post("/sim/api/phones/919800001002/send", json={"to": "919800001001", "text": "can you hear me?"})).json()
            await settle()
            return refused, next(m for m in (await c.get("/sim/api/state")).json()["messages"] if m["id"] == sent["id"])
    refused, m = asyncio.run(go())
    assert refused.status_code == 409 and refused.json()["error"] == "blocked"
    assert m["status"] == "sent"                                                                        # one tick for ever: it was never delivered


def test_a_message_to_a_number_without_a_phone_fails_even_for_a_sign_in_code_and_makes_no_phone(fresh):
    tpl = {"type": "template", "template": {"name": "otp_login", "language": {"code": "en"}, "components": [{"type": "body", "parameters": [{"type": "text", "text": "123456"}]}]}}

    async def go():
        async with session() as c:
            nobody = await c.post("/v26.0/sim-pn-1/messages", headers=SHOP, json={"messaging_product": "whatsapp", "to": "919800077701", **tpl})
            code = await c.post("/v26.0/sim-platform/messages", headers=PLATFORM, json={"messaging_product": "whatsapp", "to": "919800077702", **tpl})
            await settle()
            return nobody.json(), code.json(), (await c.get("/sim/api/state")).json()
    nobody, code, state = asyncio.run(go())
    failed = next(m for m in state["messages"] if m["id"] == nobody["messages"][0]["id"])
    assert failed["status"] == "failed" and "131026" in failed["error"] and "919800077701" not in state["phones"]      # undeliverable, and no phone appeared
    assert "919800077702" not in state["phones"]                                                                       # phones are made only by the create button, never by a message
    code_msg = next(m for m in state["messages"] if m["id"] == code["messages"][0]["id"])
    assert code_msg["status"] == "failed"                                                                              # no phone has that number, so even a sign-in code is undeliverable


def test_a_customer_message_carries_the_phones_own_profile_name_to_the_product(fresh):
    async def go():
        async with session() as c:
            await c.patch("/sim/api/phones/919800001001", json={"profile": "Asha"})
            await c.post("/sim/api/phones/919800001001/send", json={"to": "919700000001", "text": "hello shop"})
    asyncio.run(go())
    msg = next(p for p in fresh if "messages" in p["entry"][0]["changes"][0]["value"])
    assert msg["entry"][0]["changes"][0]["value"]["contacts"][0]["profile"]["name"] == "Asha"


def test_a_shops_own_phone_sends_as_the_business_app_and_the_product_hears_an_echo(fresh):
    async def go():
        async with session() as c:
            await c.post("/sim/api/phones", json={"number": "+919700000001"})                           # the shop's number, opened as a phone
            return await c.post("/sim/api/phones/919700000001/send", json={"to": "919800001001", "text": "your order is ready"})
    assert asyncio.run(go()).status_code == 200
    echoes = [p for p in fresh if p["entry"][0]["changes"][0]["field"] == "smb_message_echoes"]
    assert len(echoes) == 1 and echoes[0]["entry"][0]["changes"][0]["value"]["message_echoes"][0]["text"]["body"] == "your order is ready"


def test_a_message_between_phones_is_typed_for_the_other_side_to_see():
    async def go():
        async with session() as c:
            await c.post("/sim/api/phones/919800001001/typing", json={"to": "919800001002"})
            return (await c.get("/sim/api/state")).json()["typing"]
    assert "919800001001|919800001002" in asyncio.run(go())


def test_the_reserved_number_cannot_be_a_phone_in_any_way_and_an_old_state_that_had_one_drops_it(tmp_path):
    async def go():
        async with session() as c:
            res = (await c.get("/sim/api/state")).json()["reserved"]
            return res, [
                (await c.post("/sim/api/phones", json={"number": res})).status_code,
                (await c.patch(f"/sim/api/phones/{res}", json={"open": True})).status_code,
                (await c.post(f"/sim/api/phones/{res}/send", json={"to": "919800001001", "text": "hi"})).status_code,
                (await c.post("/sim/api/customer/send", json={"pnid": "sim-pn-1", "customer": res, "text": "hi"})).json().get("error"),
                (await c.post("/sim/api/customers", json={"wa_id": res})).json().get("error")], (await c.get("/sim/api/state")).json()["phones"]
    res, answers, phones = asyncio.run(go())
    assert answers == [409, 409, 409, "reserved", "reserved"] and res not in phones
    s = appmod.Sim(); s.biz = dict(appmod.sim.biz); s.state_file = tmp_path / "s.json"
    s.phones = {res: appmod._phone_doc({}), "919800001001": appmod._phone_doc({})}
    s.save_state(); loaded = appmod.Sim(); loaded.state_file = s.state_file
    assert loaded.load_state() and res not in loaded.phones and "919800001001" in loaded.phones


def test_no_more_than_ten_numbers_can_have_a_phone_and_a_first_start_has_no_sample_phones():
    async def go():
        async with session() as c:
            codes = [(await c.post("/sim/api/phones", json={"number": f"91980009{i:04d}"})).status_code for i in range(12)]
            back = (await c.post("/sim/api/phones", json={"number": "919800090000"})).status_code      # a number that already has a phone opens again
            return codes, back, len(appmod.sim.phones)
    codes, back, n = asyncio.run(go())
    assert codes[:8] == [200] * 8 and codes[8:] == [409] * 4 and back == 200 and n == appmod.MAX_PHONES == 10
    first = appmod.Sim(); appmod._default_state(first)
    assert first.phones == {} and {b.kind for b in first.biz.values()} == {"business", "platform"}


def test_a_phone_is_always_an_indian_mobile_however_the_number_was_typed():
    async def go():
        async with session() as c:
            ok = [(await c.post("/sim/api/phones", json={"number": n})).json().get("wa") for n in ("98000 55001", "+91 98000 55002", "098000 55003", "919800055004")]
            bad = [(await c.post("/sim/api/phones", json={"number": n})).status_code for n in ("12345", "5800055005", "+1 415 555 0100", "98000550")]
            return ok, bad
    ok, bad = asyncio.run(go())
    assert ok == ["919800055001", "919800055002", "919800055003", "919800055004"] and bad == [400, 400, 400, 400]


def _status_of(state, mid):
    return next(m["status"] for m in state["messages"] if m["id"] == mid)


def test_an_offline_phone_gets_nothing_until_it_is_back_and_what_it_wrote_waits_with_a_clock():
    async def go():
        async with session() as c:
            async def st():
                return (await c.get("/sim/api/state")).json()
            await c.patch("/sim/api/phones/919800001002", json={"offline": True})
            a = (await c.post("/sim/api/phones/919800001001/send", json={"to": "919800001002", "text": "ping"})).json()
            await settle()
            first = _status_of(await st(), a["id"])
            await c.patch("/sim/api/phones/919800001001", json={"offline": True})
            b = (await c.post("/sim/api/phones/919800001001/send", json={"to": "919800001002", "text": "queued"})).json()
            await settle()
            second = _status_of(await st(), b["id"])
            await c.patch("/sim/api/phones/919800001002", json={"offline": False})
            await c.patch("/sim/api/phones/919800001001", json={"offline": False})
            await settle()
            await settle()
            s = await st()
            return first, second, _status_of(s, a["id"]), _status_of(s, b["id"])
    assert asyncio.run(go()) == ("sent", "accepted", "delivered", "delivered")       # one tick while the other is offline, a clock while the sender is, both delivered once back


def test_a_phone_with_read_receipts_off_never_sends_blue_ticks():
    async def go():
        async with session() as c:
            await c.patch("/sim/api/phones/919800001002", json={"read_receipts": False})
            a = (await c.post("/sim/api/phones/919800001001/send", json={"to": "919800001002", "text": "seen?"})).json()
            await settle()
            await c.post("/sim/api/phones/919800001002/open", json={"partner": "919800001001"})
            off = _status_of((await c.get("/sim/api/state")).json(), a["id"])
            await c.patch("/sim/api/phones/919800001002", json={"read_receipts": True})
            await c.post("/sim/api/phones/919800001002/open", json={"partner": "919800001001"})
            return off, _status_of((await c.get("/sim/api/state")).json(), a["id"])
    assert asyncio.run(go()) == ("delivered", "read")


def test_a_deleted_phone_is_no_longer_on_whatsapp_and_the_reserved_number_cannot_be_deleted():
    async def go():
        async with session() as c:
            res = (await c.get("/sim/api/state")).json()["reserved"]
            gone = await c.delete("/sim/api/phones/919800001002")
            again = await c.delete("/sim/api/phones/919800001002")
            sent = await c.post("/sim/api/phones/919800001001/send", json={"to": "919800001002", "text": "hi"})
            return gone.status_code, again.status_code, sent.status_code, (await c.delete(f"/sim/api/phones/{res}")).status_code, (await c.get("/sim/api/state")).json()["phones"]
    gone, again, sent, reserved, phones = asyncio.run(go())
    assert (gone, again, sent, reserved) == (200, 404, 404, 409) and "919800001002" not in phones


def test_only_a_brand_new_phone_starts_up_and_it_is_started_once():
    async def go():
        async with session() as c:
            new = (await c.post("/sim/api/phones", json={"number": "98000 66001"})).json()
            await c.patch("/sim/api/phones/919800066001", json={"booted": True})
            again = (await c.post("/sim/api/phones", json={"number": "98000 66001"})).json()
            return new["booted"], again["booted"], (await c.get("/sim/api/state")).json()["phones"]["919800001001"]["booted"]
    assert asyncio.run(go()) == (False, True, True)                  # new: not yet started; once started it stays; phones that already existed never start up again


def test_a_phone_without_network_sends_no_read_receipt_until_it_is_back():
    async def go():
        async with session() as c:
            a = (await c.post("/sim/api/phones/919800001001/send", json={"to": "919800001002", "text": "hello"})).json()
            await settle()
            await c.patch("/sim/api/phones/919800001002", json={"offline": True})
            await c.post("/sim/api/phones/919800001002/open", json={"partner": "919800001001"})
            offline = _status_of((await c.get("/sim/api/state")).json(), a["id"])
            await c.patch("/sim/api/phones/919800001002", json={"offline": False})
            await c.post("/sim/api/phones/919800001002/open", json={"partner": "919800001001"})
            return offline, _status_of((await c.get("/sim/api/state")).json(), a["id"])
    assert asyncio.run(go()) == ("delivered", "read")


def test_the_platform_token_can_be_checked_with_me_like_the_graph_api():
    ok = call("GET", "/v21.0/me", params={"access_token": "SIMTOKEN-platform"})
    assert ok.status_code == 200 and ok.json()["id"] == "sim-platform"
    bad = call("GET", "/v21.0/me", params={"access_token": "nonsense"})
    assert bad.status_code == 401 or bad.status_code == 400


def _phone_with(number):
    call("POST", "/sim/api/phones", json={"number": number})


def test_a_code_is_sent_to_the_phone_with_that_number_and_only_the_right_code_connects_it():
    _phone_with("98000 77001")
    async def go():
        async with session() as c:
            events = []
            q = asyncio.Queue()
            appmod.sim.subscribers.append(q)
            try:
                nophone = await c.post("/sim/api/signup/code", json={"number": "98000 77099"})
                brand_new = await c.post("/sim/api/signup/verify", json={"number": "98000 77099", "code": nophone.json()["demo_code"]})
                bad = await c.post("/sim/api/signup/code", json={"number": "12345"})
                sent = await c.post("/sim/api/signup/code", json={"number": "98000 77001", "method": "sms"})
                while not q.empty():
                    events.append(json.loads(q.get_nowait()))
            finally:
                appmod.sim.subscribers.remove(q)
            code = appmod.sim.signup_codes["919800077001"]["code"]
            wrong = await c.post("/sim/api/signup/verify", json={"number": "98000 77001", "code": "000000" if code != "000000" else "111111"})
            unverified = await c.post("/sim/api/signup/create", json={"via_popup": True, "number": "98000 77001", "name": "Asha Sarees", "display": "+919800077001"})
            right = await c.post("/sim/api/signup/verify", json={"number": "98000 77001", "code": code})
            made = await c.post("/sim/api/signup/create", json={"via_popup": True, "number": "98000 77001", "name": "Asha Sarees", "display": "+919800077001", "coexistence": True})
            again = await c.post("/sim/api/signup/code", json={"number": "98000 77001"})
            return nophone, bad, sent, events, code, wrong, unverified, right, made, again, brand_new
    nophone, bad, sent, events, code, wrong, unverified, right, made, again, brand_new = asyncio.run(go())
    assert nophone.status_code == 200 and len(nophone.json()["demo_code"]) == 6 and brand_new.status_code == 200 and bad.status_code == 400      # a brand-new number gets its code on the page and can be connected
    sms = next(e for e in events if e["type"] == "sms")["data"]
    assert sent.status_code == 200 and "code" not in sent.json() and sms["to"] == "919800077001" and f"{code[:3]}-{code[3:]}" in sms["text"]      # it travels to the phone, not back to the page
    assert wrong.status_code == 400 and wrong.json() == {"error": "wrong_code", "left": 4}
    assert unverified.status_code == 403 and unverified.json()["error"] == "not_verified"                  # no verified code, no number
    assert right.status_code == 200 and made.status_code == 200 and made.json()["coexistence"] is True
    assert again.status_code == 409 and again.json()["error"] == "already_connected"                         # a connected number cannot be added twice


def test_five_wrong_codes_lock_the_code_and_a_new_code_is_needed():
    _phone_with("98000 77002")
    async def go():
        async with session() as c:
            await c.post("/sim/api/signup/code", json={"number": "98000 77002"})
            code = appmod.sim.signup_codes["919800077002"]["code"]
            wrong = "000000" if code != "000000" else "111111"
            res = [(await c.post("/sim/api/signup/verify", json={"number": "98000 77002", "code": wrong})).status_code for _ in range(5)]
            locked = await c.post("/sim/api/signup/verify", json={"number": "98000 77002", "code": code})
            await c.post("/sim/api/signup/code", json={"number": "98000 77002"})
            fresh = appmod.sim.signup_codes["919800077002"]["code"]
            ok = await c.post("/sim/api/signup/verify", json={"number": "98000 77002", "code": fresh})
            return res, locked.status_code, ok.status_code
    assert asyncio.run(go()) == ([400] * 5, 429, 200)


def test_a_shops_own_phone_and_another_shops_number_can_talk_like_any_two_phones(fresh):
    async def go():
        async with session() as c:
            made = await c.post("/sim/api/signup/create", json={"name": "Second Shop", "display": "+919700000088", "coexistence": True})
            await c.post("/sim/api/phones", json={"number": "+919700000001"})                           # the first shop's number, opened as a phone
            sent = await c.post("/sim/api/phones/919700000001/send", json={"to": "919700000088", "text": "hello from the first shop"})
            await settle()
            return made.json(), sent, (await c.get("/sim/api/state")).json()
    made, sent, state = asyncio.run(go())
    assert sent.status_code == 200 and "error" not in sent.json()
    assert any(m["from"] == "919700000001" and m["to"] == "919700000088" and m["text"] == "hello from the first shop" for m in state["messages"])
    fields = [p["entry"][0]["changes"][0]["field"] for p in fresh]
    assert "smb_message_echoes" in fields and "messages" in fields                                           # the sender's product hears an echo, the receiver's product a customer message
