"""ADR 0084: the business email is proven by a code sent to it (sender authenticator@) before it is kept; it receives every mail about the
business (invoices with their PDF, plan usage, support, account) and nothing about chats; invoices are PDFs kept in S3, one file per state;
the owner app shows pictures from its own address; the S3 start-up check finds a file the database says is stored."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from salesai.media import MediaStore, valid_signature
from salesai.modules.billing.invoice_pdf import render_invoice_pdf
from salesai.modules.mail import CATALOG, render
from tests.test_api import V1, hdr, login
from tests.test_billing import new_shop
from tests.test_client_mail import SITE, Sent, dispatcher, outbox, pay_an_invoice, shop_with_email
from tests.test_conversation_flow import shop_with_catalog
from tests.test_usage_warnings import _conversations, _on_plan


@pytest.fixture(autouse=True)
async def clean(world):
    async with world.rt.db.system_tx() as c:
        await c.execute("DELETE FROM mail_outbox")
        await c.execute("DELETE FROM email_verifications")


async def _shop(world, client):
    owner = await new_shop(world, client, "Email Shop")
    bid = (await client.get(f"{V1}/business", headers=hdr(owner))).json()["id"]
    return owner, bid


async def _code_in_outbox(world, bid) -> str:
    rows = [r for r in await outbox(world, bid) if r["template"] == "email_code"]
    assert rows, "no code mail queued"
    return str(rows[-1]["data"]["code"])


# ---------------------------------------------------------------- the business email: a code proves it
async def test_a_new_address_is_kept_only_after_the_emailed_code_comes_back(world, client):
    owner, bid = await _shop(world, client)
    r = await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "Me@Shop.example"})
    assert r.status_code == 200, r.text
    assert r.json() == {"email": "Me@Shop.example", "minutes": 10}
    assert (await client.get(f"{V1}/business", headers=hdr(owner))).json()["billing_email"] is None      # nothing kept yet

    code = await _code_in_outbox(world, bid)
    assert len(code) == 6 and code.isdigit()
    async with world.rt.db.system_tx() as c:
        (v,) = await (await c.execute("SELECT * FROM email_verifications WHERE business_id=%s", (bid,))).fetchall()
    assert code not in v["code_hash"] and len(v["code_hash"]) == 64                                        # stored as an HMAC only

    wrong = await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "Me@Shop.example", "code": "000000" if code != "000000" else "111111"})
    assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "wrong_code"
    other = await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "someone@else.example", "code": code})
    assert other.status_code == 422                                                                        # the code proves that address only

    ok = await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "me@shop.example", "code": code})
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"billing_email": "Me@Shop.example"}
    assert (await client.get(f"{V1}/business", headers=hdr(owner))).json()["billing_email"] == "Me@Shop.example"
    again = await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "Me@Shop.example", "code": code})
    assert again.status_code == 422                                                                        # a code works once
    assert all("code" not in r["data"] for r in await outbox(world, bid))                                  # no plain code left behind


async def test_the_code_mail_goes_to_the_address_being_proven_from_the_codes_sender(world, client):
    owner, bid = await shop_with_email(world, client, email="old@shop.example")
    await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "new@shop.example"})
    sent = Sent()
    assert await dispatcher(world, sent).dispatch(purposes=("codes",)) == 1
    (msg,) = sent.msgs
    assert msg["To"] == "new@shop.example" and msg["From"] == "codes@chatdeal.example"        # never the old address
    (row,) = await outbox(world, bid)
    assert row["status"] == "sent" and "code" not in row["data"]                                # the sent code is not kept in plain text
    import re
    assert re.search(r"\b\d{6}\b", msg.get_body(("plain",)).get_content())                       # the code is in the mail itself


async def test_only_codes_go_out_on_the_fast_pass(world, client):
    owner, bid = await shop_with_email(world, client)
    await pay_an_invoice(client, owner)                                           # a billing mail waits for the half-minute round
    await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "new@shop.example"})
    sent = Sent()
    assert await dispatcher(world, sent).dispatch(purposes=("codes",)) == 1
    assert [m["To"] for m in sent.msgs] == ["new@shop.example"]
    assert {r["template"]: r["status"] for r in await outbox(world, bid)}["payment_confirmed"] == "pending"


async def test_too_many_codes_are_refused_and_wrong_codes_run_out(world, client):
    owner, bid = await _shop(world, client)
    for _ in range(5):
        assert (await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "a@shop.example"})).status_code == 200
    r = await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "a@shop.example"})
    assert r.status_code == 429
    code = await _code_in_outbox(world, bid)
    bad = "123456" if code != "123456" else "654321"
    for _ in range(5):
        assert (await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "a@shop.example", "code": bad})).status_code == 422
    late = await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "a@shop.example", "code": code})
    assert late.status_code == 422                                                # five wrong tries end that code, even the right one


async def test_only_the_newest_code_works_and_a_bad_address_is_refused(world, client):
    owner, bid = await _shop(world, client)
    assert (await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "not an email"})).status_code == 422
    await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "a@shop.example"})
    first = await _code_in_outbox(world, bid)
    await client.post(f"{V1}/business/email/code", headers=hdr(owner), json={"email": "a@shop.example"})
    second = await _code_in_outbox(world, bid)
    if first != second:
        assert (await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "a@shop.example", "code": first})).status_code == 422
    assert (await client.post(f"{V1}/business/email/verify", headers=hdr(owner), json={"email": "a@shop.example", "code": second})).status_code == 200


async def test_staff_cannot_set_the_business_email(world, client):
    owner, _ = await _shop(world, client)
    r = await client.post(f"{V1}/team", headers=hdr(owner), json={"phone": "+919800011122", "name": "Staff", "role": "staff"})
    assert r.status_code == 201, r.text
    staff = await login(client, "+919800011122")
    assert (await client.post(f"{V1}/business/email/code", headers=hdr(staff), json={"email": "x@shop.example"})).status_code == 403
    assert (await client.post(f"{V1}/business/email/verify", headers=hdr(staff), json={"email": "x@shop.example", "code": "123456"})).status_code == 403


async def test_the_business_email_gets_business_mail_but_no_chat_mail_exists():
    for t in CATALOG.values():
        assert t.purpose in ("billing", "support", "account", "updates", "codes", "access", "founder")
        assert "chat" not in t.name and "handoff" not in t.name and "deal" not in t.name                 # never chats, hand-overs or pings by email
    m = render("email_code", CATALOG["email_code"].sample, SITE)
    assert "482917" in m.subject and "482917" in m.text


async def test_plan_usage_warnings_also_go_to_the_business_email_once_per_threshold(world):
    shop, _ = await shop_with_catalog(world)
    async with world.rt.db.tenant(shop.business_id) as c:
        await c.execute("UPDATE businesses SET billing_email='owner@shop.example' WHERE id=%s", (shop.business_id,))
    await _on_plan(world, shop, "starter")                    # 500 a month
    await _conversations(world, shop, 400, tag="m")
    await world.rt.billing.run_cycle()
    await world.rt.billing.run_cycle()
    rows = [r for r in await outbox(world, shop.business_id) if r["template"] == "usage_warning"]
    assert len(rows) == 1 and rows[0]["data"]["used"] == 400 and rows[0]["data"]["cap"] == 500 and rows[0]["purpose"] == "billing"
    m = render("usage_warning", {**rows[0]["data"], "shop": "S", "name": "R"}, SITE)
    assert "400" in m.subject and "charge" not in m.subject.lower()


# ---------------------------------------------------------------- invoice PDFs kept in S3
class Store:
    keeps_documents = True

    def __init__(self, fail: bool = False):
        self.files: dict[str, bytes] = {}
        self.fail = fail

    def document_key(self, business_id, name: str) -> str:
        return f"invoices/{business_id}/{name}"

    async def put_document(self, key: str, data: bytes, content_type: str) -> None:
        assert content_type == "application/pdf"
        if self.fail:
            raise ConnectionError("S3 is down")
        self.files[key] = data

    async def get_document(self, key: str) -> bytes:
        return self.files[key]


@pytest.fixture
def store(world):
    before = world.rt.billing.documents
    s = Store()
    world.rt.billing.documents = s
    yield s
    world.rt.billing.documents = before


def test_the_pdf_is_a_real_pdf_and_survives_any_name():
    now = datetime(2026, 12, 13, tzinfo=UTC)
    inv = {"number": "INV-1", "status": "open", "issued_at": now, "due_at": now, "paid_at": None, "period_start": now, "period_end": now,
           "lines": [{"description": "Growth plan – monthly " + "long words " * 30, "quantity": 1, "unit_paise": 249900, "amount_paise": 249900}],
           "subtotal_paise": 249900, "gst_paise": 44982, "total_paise": 294882}
    pdf = render_invoice_pdf(inv, {"name": "शर्मा Mobiles ₹ “quoted”", "profile": {"address": "MG Road"}}, {"name": "Co", "address": "Addr", "gstin": "G"})
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF") and len(pdf) > 1000


async def test_an_invoice_downloads_as_a_pdf_stored_once_per_state(world, client, store):
    owner = await new_shop(world, client, "PDF Shop")
    bid = (await client.get(f"{V1}/business", headers=hdr(owner))).json()["id"]
    inv = (await client.post(f"{V1}/billing/subscribe", headers=hdr(owner), json={"plan": "growth", "interval": "month"})).json()["invoice"]
    r = await client.get(f"{V1}/billing/invoices/{inv['id']}/pdf", headers=hdr(owner))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF-")
    assert f'filename="{inv["number"]}-open.pdf"' in r.headers["content-disposition"]
    assert list(store.files) == [f"invoices/{bid}/{inv['number']}-open.pdf"]

    store.files[f"invoices/{bid}/{inv['number']}-open.pdf"] = b"%PDF-stored"            # the stored copy is what a second download returns
    assert (await client.get(f"{V1}/billing/invoices/{inv['id']}/pdf", headers=hdr(owner))).content == b"%PDF-stored"

    assert (await client.post(f"{V1}/billing/invoices/{inv['id']}/pay", headers=hdr(owner))).status_code == 200
    paid = await client.get(f"{V1}/billing/invoices/{inv['id']}/pdf", headers=hdr(owner))
    assert paid.status_code == 200 and paid.content.startswith(b"%PDF-1") and "-paid.pdf" in paid.headers["content-disposition"]
    assert sorted(store.files) == sorted([f"invoices/{bid}/{inv['number']}-open.pdf", f"invoices/{bid}/{inv['number']}-paid.pdf"])   # the issued one is kept
    async with world.rt.db.system_tx() as c:
        row = await (await c.execute("SELECT pdf_key, pdf_status FROM invoices WHERE id=%s", (inv["id"],))).fetchone()
    assert row["pdf_status"] == "paid" and row["pdf_key"].endswith("-paid.pdf")


async def test_another_business_cannot_download_the_invoice(world, client, store):
    owner = await new_shop(world, client, "Mine")
    other = await new_shop(world, client, "Theirs")
    inv = (await client.post(f"{V1}/billing/subscribe", headers=hdr(owner), json={"plan": "growth", "interval": "month"})).json()["invoice"]
    assert (await client.get(f"{V1}/billing/invoices/{inv['id']}/pdf", headers=hdr(other))).status_code == 404


async def test_a_storage_outage_never_blocks_the_download_and_the_sweep_catches_up(world, client, store):
    owner = await new_shop(world, client, "Outage Shop")
    inv = (await client.post(f"{V1}/billing/subscribe", headers=hdr(owner), json={"plan": "growth", "interval": "month"})).json()["invoice"]
    store.fail = True
    r = await client.get(f"{V1}/billing/invoices/{inv['id']}/pdf", headers=hdr(owner))
    assert r.status_code == 200 and r.content.startswith(b"%PDF-") and store.files == {}
    store.fail = False
    assert await world.rt.billing.store_pending_pdfs(limit=500) >= 1
    assert any(k.endswith(f"{inv['number']}-open.pdf") for k in store.files)
    before = len(store.files)
    await world.rt.billing.store_pending_pdfs(limit=500)
    assert len(store.files) == before                                              # nothing twice


async def test_without_s3_nothing_is_stored_and_the_pdf_is_made_each_time(world, client):
    before = world.rt.billing.documents
    world.rt.billing.documents = None
    try:
        owner = await new_shop(world, client, "Local Shop")
        inv = (await client.post(f"{V1}/billing/subscribe", headers=hdr(owner), json={"plan": "growth", "interval": "month"})).json()["invoice"]
        assert (await client.get(f"{V1}/billing/invoices/{inv['id']}/pdf", headers=hdr(owner))).content.startswith(b"%PDF-")
        assert await world.rt.billing.store_pending_pdfs() == 0
    finally:
        world.rt.billing.documents = before


async def test_the_payment_receipt_carries_the_invoice_pdf(world, client, store):
    owner, bid = await shop_with_email(world, client)
    inv = await pay_an_invoice(client, owner)
    sent = Sent()
    await dispatcher(world, sent, attach=world.rt.billing.mail_attachments).dispatch()
    (msg,) = [m for m in sent.msgs if m["Subject"].startswith("Payment received")]
    (att,) = list(msg.iter_attachments())
    assert att.get_content_type() == "application/pdf" and att.get_filename() == f"{inv['number']}-paid.pdf"
    assert att.get_content().startswith(b"%PDF-")
    assert await world.rt.billing.mail_attachments("trial_ending", bid, {}) == []


# ---------------------------------------------------------------- pictures in the owner app, and the S3 check
def _media(**kw) -> MediaStore:
    from tests.test_client_mail import _settings
    return MediaStore(_settings(**kw))


def test_the_app_shows_pictures_from_its_own_address_with_a_signed_link():
    m = _media(media_storage="s3", s3_bucket="b")                   # the base test settings carry a master key
    pid = uuid.uuid4()
    link = m.app_link({"id": pid, "storage": "s3", "object_key": "pictures/x.jpg"})
    assert link.startswith(f"/api/v1/media/{pid}?e=")                               # relative: same origin, so the app's img-src 'self' allows it
    q = dict(p.split("=", 1) for p in link.split("?", 1)[1].split("&"))
    assert valid_signature(m.s, pid, int(q["e"]), q["s"])


async def test_the_media_link_serves_the_bytes_instead_of_redirecting_to_the_bucket(world, client):
    owner = await new_shop(world, client, "Picture Shop")
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
    up = await client.post(f"{V1}/business/pictures", headers=hdr(owner), files={"file": ("p.png", png, "image/png")})
    assert up.status_code == 201, up.text
    url = up.json()["url"]
    assert (await client.get(f"{V1}/business/pictures", headers=hdr(owner))).json()[0]["url"].startswith("/api/v1/media/")
    assert url.startswith("/api/v1/media/")
    r = await client.get(url, follow_redirects=False)
    assert r.status_code == 200 and r.content == png and r.headers["content-type"] == "image/png"


async def test_the_s3_check_finds_a_stored_file_and_says_when_it_is_missing():
    class Fake(MediaStore):
        def __init__(self, have: set[str]):
            super().__init__(_media(media_storage="s3", s3_bucket="b").s)
            self.have = have

        async def _call(self, method, **kw):
            assert kw["Bucket"] == "b"
            if method == "head_object" and kw["Key"] not in self.have:
                raise FileNotFoundError("404 Not Found")
            return {}
    assert await Fake({"pictures/a.jpg"}).check_stored("pictures/a.jpg") is None
    problem = await Fake(set()).check_stored("pictures/a.jpg")
    assert problem and "404" in problem
