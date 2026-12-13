"""Billing API: plans (public), the owner's subscription, usage, invoices and payment."""
from __future__ import annotations

import html
import uuid
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict

from salesai.api.deps import RT, Owner, tx
from salesai.modules.billing import catalogue
from salesai.modules.catalog import repo

router = APIRouter(tags=["billing"])


class SubscribeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: str
    interval: Literal["month", "year"] = "month"


class InvoiceLine(BaseModel):
    description: str
    quantity: int
    unit_paise: int
    amount_paise: int


class InvoiceOut(BaseModel):
    id: uuid.UUID
    number: str
    status: Literal["open", "paid", "void"]
    plan: str
    billing_interval: str
    period_start: datetime
    period_end: datetime
    lines: list[InvoiceLine]
    subtotal_paise: int
    gst_paise: int
    total_paise: int
    currency: str
    issued_at: datetime
    due_at: datetime
    paid_at: datetime | None


class PaymentOutcome(BaseModel):
    status: Literal["succeeded", "pending", "failed"]
    mode: str
    instructions: str | None = None
    checkout_url: str | None = None          # a hosted payment page to send the owner to (the mock gateway); absent for instant and bank-transfer payments


class PaidInvoice(InvoiceOut):
    payment: PaymentOutcome


class SubscribeOut(BaseModel):
    scheduled: bool
    invoice: InvoiceOut | None


class Usage(BaseModel):
    conversations: int
    products: int
    numbers: int
    team: int
    included_conversations: int | None
    period_start: datetime | None
    period_end: datetime | None


class OpenInvoice(BaseModel):
    id: uuid.UUID
    number: str
    total_paise: int
    due_at: datetime


class BillingOut(BaseModel):
    status: str
    state: str
    plan: str
    plan_name: str
    interval: str
    trial_ends_at: datetime | None
    trial_days_left: int | None
    current_period_start: datetime | None
    current_period_end: datetime | None
    cancel_at_period_end: bool
    pending_plan: str | None
    pending_interval: str | None
    usage: Usage
    limits: dict[str, int | None]
    open_invoice: OpenInvoice | None
    assistant_paused_by_billing: bool
    payment_mode: str


@router.get("/plans", summary="Plans and prices (public)")
async def plans() -> dict[str, Any]:
    return catalogue()


@router.get("/billing", response_model=BillingOut, summary="The subscription, usage and what is due")
async def billing(rt: RT, p: Owner) -> Any:
    return await rt.billing.view(p.bid)


@router.post("/billing/subscribe", response_model=SubscribeOut, summary="Choose a plan: upgrades bill now, downgrades apply at the end of the period")
async def subscribe(body: SubscribeIn, rt: RT, p: Owner) -> Any:
    res = await rt.billing.subscribe(p.bid, body.plan, body.interval)
    async with tx(rt, p) as c:
        await repo.audit(c, p.bid, p.account_id, "owner", "billing.plan_chosen", "subscription", p.bid.hex, {"plan": body.plan, "interval": body.interval, "scheduled": res["scheduled"]})
    return res


@router.post("/billing/cancel", response_model=BillingOut, summary="Cancel at the end of the paid period (or end the trial now)")
async def cancel(rt: RT, p: Owner) -> Any:
    out = await rt.billing.cancel(p.bid)
    async with tx(rt, p) as c:
        await repo.audit(c, p.bid, p.account_id, "owner", "billing.cancelled", "subscription", p.bid.hex)
    return out


@router.post("/billing/resume", response_model=BillingOut, summary="Keep the subscription after all")
async def resume(rt: RT, p: Owner) -> Any:
    return await rt.billing.resume(p.bid)


@router.get("/billing/invoices", response_model=list[InvoiceOut])
async def invoices(rt: RT, p: Owner) -> Any:
    return await rt.billing.invoices(p.bid)


@router.post("/billing/invoices/{invoice_id}/pay", response_model=PaidInvoice, summary="Pay an open invoice")
async def pay(invoice_id: uuid.UUID, rt: RT, p: Owner) -> Any:
    out = await rt.billing.pay(p.bid, invoice_id)
    if out["status"] == "paid":
        async with tx(rt, p) as c:
            await repo.audit(c, p.bid, p.account_id, "owner", "billing.paid", "invoice", str(invoice_id), {"number": out["number"]})
    return out


# ---------------------------------------------------------------------- the stand-in payment page (PAYMENT_PROVIDER=mock; never in production)
def _back(ret: str | None, extra: str) -> str:
    """Where to send the owner afterwards: only a path of this site (never another host), with the outcome added."""
    r = ret if ret and ret.startswith("/") and not ret.startswith("//") and "\\" not in ret and len(ret) < 300 and "\n" not in ret and "\r" not in ret else "/"
    return r + ("&" if "?" in r else "?") + extra


_MOCK_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Payment (test page)</title>
<style>body{{font:16px system-ui,sans-serif;background:#f0f2f5;margin:0;color:#111b21}}main{{max-width:420px;margin:8vh auto;background:#fff;border-radius:16px;padding:28px;box-shadow:0 6px 30px #0002}}
h1{{font-size:20px;margin:0 0 4px}}.t{{display:inline-block;background:#fff4d6;color:#7a4b00;border-radius:8px;padding:3px 10px;font-size:12px;font-weight:700;margin-bottom:14px}}
.a{{font-size:34px;font-weight:800;margin:14px 0 2px}}.m{{color:#667781;font-size:14px}}form{{display:inline}}button{{font:inherit;font-weight:700;border-radius:10px;padding:12px 18px;border:1px solid #cdd5da;background:#fff;cursor:pointer}}
button.p{{background:#00a884;border-color:#00a884;color:#fff}}.r{{display:flex;gap:10px;margin-top:22px}}</style></head><body><main>
<span class="t">TEST PAGE: no real money moves</span><h1>{title}</h1><div class="m">{business} · Invoice {number}</div><div class="a">{amount}</div>{body}</main></body></html>"""


@router.get("/mock-pay/{ref}", response_class=HTMLResponse, summary="The stand-in payment page (test gateway only)")
async def mock_page(ref: str, rt: RT, ret: str | None = Query(default=None, alias="return")) -> Any:
    c = await rt.billing.mock_checkout(ref)
    if c is None:
        raise HTTPException(404, "Not found")
    q = f"?return={quote(ret or '/', safe='')}"
    if c["status"] == "paid":
        body = f'<p class="m">This invoice is already paid.</p><div class="r"><a href="{html.escape(_back(ret, "paid=1"))}"><button class="p">Back to the app</button></a></div>'
    else:
        body = (f'<div class="r"><form method="post" action="/api/v1/mock-pay/{html.escape(ref)}/paid{html.escape(q)}"><button class="p">Mark as paid</button></form>'
                f'<form method="post" action="/api/v1/mock-pay/{html.escape(ref)}/cancel{html.escape(q)}"><button>Cancel</button></form></div>')
    amount = f"₹{c['total_paise'] / 100:,.2f}"
    return HTMLResponse(_MOCK_PAGE.format(title="Complete your payment", business=html.escape(c["business_name"]), number=html.escape(c["number"]), amount=amount, body=body))


@router.post("/mock-pay/{ref}/paid", summary="The stand-in for the gateway's callback: mark the payment as paid, then return to the app")
async def mock_paid(ref: str, rt: RT, ret: str | None = Query(default=None, alias="return")) -> Any:
    if not await rt.billing.mock_mark_paid(ref):
        raise HTTPException(404, "Not found")
    return RedirectResponse(_back(ret, "paid=1"), status_code=303)


@router.post("/mock-pay/{ref}/cancel", summary="Leave the stand-in payment page without paying")
async def mock_cancel(ref: str, rt: RT, ret: str | None = Query(default=None, alias="return")) -> Any:
    if await rt.billing.mock_checkout(ref) is None:
        raise HTTPException(404, "Not found")
    return RedirectResponse(_back(ret, "canceled=1"), status_code=303)


@router.get("/billing/invoices/{invoice_id}/pdf", response_class=Response, summary="The tax invoice as a PDF (kept in S3, ADR 0084)",
            responses={200: {"content": {"application/pdf": {}}}})
async def invoice_pdf(invoice_id: uuid.UUID, rt: RT, p: Owner) -> Response:
    name, data = await rt.billing.invoice_pdf(p.bid, invoice_id)
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"})


@router.get("/billing/invoices/{invoice_id}/document", response_class=HTMLResponse, summary="A printable tax invoice")
async def document(invoice_id: uuid.UUID, rt: RT, p: Owner) -> Any:
    return HTMLResponse(await rt.billing.invoice_html(p.bid, invoice_id))

