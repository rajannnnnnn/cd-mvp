"""The tax invoice as a PDF (ADR 0084). Pure: facts in, bytes out; no database, no storage, no clock.

Uses fpdf2's built-in Helvetica, which covers Latin-1 only. The rupee sign is written "Rs." and any character outside Latin-1 (for example
a business name typed in Devanagari) becomes "?" rather than failing the invoice. A Unicode font would lift that: see the ADR."""
from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from fpdf import FPDF

INK, MUTED, LINE, BRAND, FILL = (20, 24, 31), (96, 104, 115), (214, 219, 225), (16, 122, 87), (244, 246, 248)
GST_RATE = 18
_ONES = "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen".split()  # noqa: SIM905
_TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()  # noqa: SIM905


def _t(s: Any) -> str:
    """Text Helvetica can draw: the rupee sign spelled out, typographic quotes and dashes simplified, anything else outside Latin-1 as '?'."""
    out = str(s if s is not None else "")
    for a, b in (("₹", "Rs. "), ("–", "-"), ("—", "-"), ("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"'), ("…", "..."), ("·", "-")):
        out = out.replace(a, b)
    return out.encode("latin-1", "replace").decode("latin-1")


def rupees(paise: int) -> str:
    """Indian digit grouping: Rs. 1,23,456.78."""
    r, p = divmod(abs(int(paise)), 100)
    s = str(r)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        s = f"{head},{tail}"
    return f"{'-' if paise < 0 else ''}Rs. {s}.{p:02d}"


def _words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " Hundred" + ("" if n % 100 == 0 else " " + _words(n % 100))
    for size, name in ((10_000_000, "Crore"), (100_000, "Lakh"), (1000, "Thousand")):
        if n >= size:
            return _words(n // size) + " " + name + ("" if n % size == 0 else " " + _words(n % size))
    return ""


def amount_in_words(paise: int) -> str:
    """Indian style, as invoices write it: "Rupees Two Thousand Nine Hundred Forty Eight and Eighty Two Paise Only"."""
    r, p = divmod(abs(int(paise)), 100)
    return "Rupees " + _words(r) + (f" and {_words(p)} Paise" if p else "") + " Only"


def _day(t: datetime | None) -> str:
    return t.strftime("%d %b %Y") if t else "-"


def _state(gstin: str) -> str:
    """A GSTIN starts with its two-digit state code; "" when there is no real GSTIN."""
    g = (gstin or "").strip()
    return g[:2] if len(g) == 15 and g[:2].isdigit() else ""


class _Doc(FPDF):
    foot = ""

    def footer(self) -> None:
        self.set_y(-14)
        self.set_draw_color(*LINE)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(*MUTED)
        self.cell(0, 6, _t(self.foot), align="L")
        self.set_x(self.l_margin)
        self.cell(0, 6, f"Page {self.page_no()} of {{nb}}", align="R")


def render_invoice_pdf(inv: dict[str, Any], business: dict[str, Any], seller: dict[str, str]) -> bytes:
    """A GST tax invoice on A4 (more pages when it has many lines). `inv` is an invoices row; `business` has name and profile (address,
    optional gstin); `seller` name, address, gstin and optionally pan, email, phone, sac. Tax is split CGST + SGST when supplier and recipient
    are in the same state (or the recipient's state is not known: the supplier's location is then the place of supply), IGST otherwise."""
    prof = business.get("profile") or {}
    s_gst, b_gst = str(seller.get("gstin", "")), str(prof.get("gstin") or "")
    s_st, b_st = _state(s_gst), _state(b_gst)
    inter = bool(s_st and b_st and s_st != b_st)
    pdf = _Doc(format="A4", unit="mm")
    pdf.foot = f"{seller.get('name', '')}  |  This is a computer-generated invoice and needs no signature."
    pdf.alias_nb_pages()
    pdf.set_title(_t(f"Tax invoice {inv['number']}"))
    pdf.set_author(_t(seller.get("name", "")))
    pdf.set_creator("ChatDeal")
    pdf.set_margins(16, 16, 16)
    pdf.set_auto_page_break(True, 22)
    pdf.add_page()
    L, w = pdf.l_margin, pdf.w - pdf.l_margin - pdf.r_margin
    paid = inv["status"] == "paid"

    # header: supplier on the left, the document's name on the right
    pdf.set_fill_color(*FILL)
    pdf.rect(0, 0, pdf.w, 38, "F")
    pdf.set_fill_color(*BRAND)
    pdf.rect(0, 38, pdf.w, 0.9, "F")
    mono = "".join(x[0] for x in _t(seller.get("name", "")).split()[:2]).upper() or "-"
    pdf.rect(L, 13, 14, 14, "F")
    pdf.set_xy(L, 13)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(14, 14, mono, align="C")
    pdf.set_xy(L + 18, 13)
    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(w * 0.6 - 18, 8, _t(seller.get("name", "")))
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(w * 0.4, 8, "TAX INVOICE", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(*MUTED)
    contact = "  |  ".join(x for x in (seller.get("email", ""), seller.get("phone", "")) if x)
    pdf.set_x(L + 18)
    pdf.cell(w * 0.6 - 18, 5, _t(contact))
    pdf.cell(w * 0.4, 5, "Original for recipient", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*(BRAND if paid else (180, 83, 9)))
    pdf.set_x(L + 18)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*MUTED)
    pdf.cell(w * 0.6 - 18, 5, _t(seller.get("website", "")))
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*(BRAND if paid else (180, 83, 9)))
    pdf.cell(w * 0.4, 5, "PAID" if paid else str(inv["status"]).upper().replace("_", " "), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(45)

    # the invoice's facts, a boxed grid
    facts = [("Invoice number", inv["number"]), ("Invoice date", _day(inv["issued_at"])), ("Due date", _day(inv["due_at"])),
             ("Service period", f"{_day(inv['period_start'])} - {_day(inv['period_end'])}"),
             ("Place of supply", f"State code {b_st or s_st}" if (b_st or s_st) else "-"),
             ("Paid on" if inv.get("paid_at") else "Payment terms", _day(inv.get("paid_at")) if inv.get("paid_at") else "Due on the due date")]
    cw, y0 = w / 3, pdf.get_y()
    pdf.set_draw_color(*LINE)
    for k, (label, value) in enumerate(facts):
        x, y = L + (k % 3) * cw, y0 + (k // 3) * 12
        pdf.rect(x, y, cw, 12)
        pdf.set_xy(x + 2.5, y + 1.6)
        pdf.set_font("Helvetica", "", 7.5)
        pdf.set_text_color(*MUTED)
        pdf.cell(cw - 5, 4, label.upper())
        pdf.set_xy(x + 2.5, y + 5.8)
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.set_text_color(*INK)
        pdf.cell(cw - 5, 5, _t(value))
    pdf.set_y(y0 + 24 + 5)

    # supplier and recipient, side by side
    def party(x: float, head: str, name: str, lines: list[str]) -> float:
        pdf.set_xy(x, y1)
        pdf.set_font("Helvetica", "B", 7.5)
        pdf.set_text_color(*MUTED)
        pdf.cell(w / 2 - 4, 5, head.upper(), new_x="LEFT", new_y="NEXT")
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_text_color(*INK)
        pdf.multi_cell(w / 2 - 4, 5, _t(name), new_x="LEFT", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(60, 66, 74)
        for ln in lines:
            if ln:
                pdf.multi_cell(w / 2 - 4, 4.6, _t(ln), new_x="LEFT", new_y="NEXT")
        return pdf.get_y()
    y1 = pdf.get_y()
    pan = seller.get("pan") or (s_gst[2:12] if s_st else "")
    a = party(L, "Supplier", seller.get("name", ""), [seller.get("address", ""), f"GSTIN: {s_gst}" if s_gst else "",
                                                     f"PAN: {pan}" if pan else "", f"State code: {s_st}" if s_st else ""])
    b = party(L + w / 2 + 4, "Billed to", business.get("name", ""), [prof.get("address") or "", f"GSTIN: {b_gst}" if b_gst else "GSTIN: Unregistered",
                                                                     f"Customer ID: {str(business.get('id', ''))[:8].upper()}" if business.get("id") else "",
                                                                     str(business.get("email") or ""),
                                                                     f"State code: {b_st}" if b_st else ""])
    pdf.set_y(max(a, b) + 6)

    # the lines
    sac = seller.get("sac", "")
    cols = [("#", 8, "C"), ("Description", w - 8 - 18 - 14 - 28 - 30, "L"), ("SAC", 18, "C"), ("Qty", 14, "R"), ("Rate", 28, "R"), ("Amount", 30, "R")]
    def table_head() -> None:
        pdf.set_fill_color(*INK)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 8.5)
        for name, cwid, al in cols:
            pdf.cell(cwid, 8, name, align=al, fill=True)
        pdf.ln(8)
    table_head()
    pdf.set_draw_color(*LINE)
    for n, x in enumerate(inv["lines"] or [], 1):
        text = _t(x["description"])
        dw = cols[1][1] - 3
        pdf.set_font("Helvetica", "", 9)
        wrapped = cast(list[str], pdf.multi_cell(dw, 5, text, dry_run=True, output="LINES"))
        h = max(8.0, len(wrapped) * 5 + 3)
        if pdf.get_y() + h > pdf.page_break_trigger:
            pdf.add_page()
            table_head()
        y = pdf.get_y()
        if n % 2 == 0:
            pdf.set_fill_color(*FILL)
            pdf.rect(L, y, w, h, "F")
        pdf.set_text_color(*INK)
        pdf.set_xy(L, y)
        pdf.cell(cols[0][1], h, str(n), align="C")
        pdf.set_xy(L + cols[0][1] + 1.5, y + 1.5)
        pdf.multi_cell(dw, 5, text, align="L")
        x0 = L + cols[0][1] + cols[1][1]
        for (_, cwid, al), val in zip(cols[2:], (sac, str(x["quantity"]), rupees(int(x["unit_paise"])), rupees(int(x["amount_paise"]))), strict=True):
            pdf.set_xy(x0, y)
            pdf.cell(cwid, h, _t(val), align=al)
            x0 += cwid
        pdf.line(L, y + h, L + w, y + h)
        pdf.set_y(y + h)

    # totals, with the tax split as the law asks
    gst = int(inv["gst_paise"])
    half = gst // 2
    rows: list[tuple[str, int]] = [("Taxable value", int(inv["subtotal_paise"]))]
    rows += [(f"IGST @ {GST_RATE}%", gst)] if inter else [(f"CGST @ {GST_RATE // 2}%", half), (f"SGST @ {GST_RATE // 2}%", gst - half)]
    if pdf.get_y() + 8 * (len(rows) + 1) + 30 > pdf.page_break_trigger:
        pdf.add_page()
    pdf.ln(3)
    tx, lw, vw = L + w - 90, 56, 34
    for label, paise in rows:
        pdf.set_x(tx)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(60, 66, 74)
        pdf.cell(lw, 7, label, align="L")
        pdf.cell(vw, 7, rupees(paise), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(tx)
    pdf.set_fill_color(*FILL)
    pdf.set_font("Helvetica", "B", 10.5)
    pdf.set_text_color(*INK)
    pdf.cell(lw, 9, "  Total (incl. GST)", align="L", fill=True)
    pdf.cell(vw, 9, rupees(int(inv["total_paise"])) + " ", align="R", fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*MUTED)
    pdf.cell(w, 4.5, "AMOUNT IN WORDS", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*INK)
    pdf.multi_cell(w, 5, amount_in_words(int(inv["total_paise"])), new_x="LMARGIN", new_y="NEXT")

    # tax summary by SAC, as GST returns read it
    pdf.ln(4)
    heads = ["SAC", "Taxable value"] + (["IGST rate", "IGST amount"] if inter else ["CGST rate", "CGST amount", "SGST rate", "SGST amount"]) + ["Total tax"]
    vals = [sac or "-", rupees(int(inv["subtotal_paise"]))] + ([f"{GST_RATE}%", rupees(gst)] if inter else
            [f"{GST_RATE // 2}%", rupees(half), f"{GST_RATE // 2}%", rupees(gst - half)]) + [rupees(gst)]
    cwid = w / len(heads)
    if pdf.get_y() + 70 > pdf.page_break_trigger:
        pdf.add_page()
    pdf.set_font("Helvetica", "B", 7.5)
    pdf.set_fill_color(*FILL)
    pdf.set_text_color(*MUTED)
    for hd in heads:
        pdf.cell(cwid, 7, hd.upper(), border=1, align="C", fill=True)
    pdf.ln(7)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(*INK)
    for v in vals:
        pdf.cell(cwid, 7, _t(v), border=1, align="C")
    pdf.ln(11)

    # how to pay, and who signs
    yb = pdf.get_y()
    pdf.set_font("Helvetica", "B", 7.5)
    pdf.set_text_color(*MUTED)
    pdf.cell(w / 2, 5, "PAYMENT", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(*INK)
    pay = [x for x in str(seller.get("payment", "")).split("\n") if x] or ["Pay securely from Billing in the ChatDeal app,",
                                                                          f"quoting invoice {inv['number']}."]
    for pl in pay:
        pdf.cell(w / 2, 4.6, _t(pl), new_x="LMARGIN", new_y="NEXT")
    ye = pdf.get_y()
    pdf.set_xy(L + w / 2, yb)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(w / 2, 5, _t(f"For {seller.get('name', '')}"), align="R", new_x="LEFT", new_y="NEXT")
    pdf.ln(9)
    pdf.set_x(L + w / 2)
    pdf.set_draw_color(*LINE)
    pdf.line(L + w - 50, pdf.get_y(), L + w, pdf.get_y())
    pdf.set_font("Helvetica", "", 7.5)
    pdf.set_text_color(*MUTED)
    pdf.cell(w / 2, 5, "Authorised signatory", align="R")
    pdf.set_y(max(ye, pdf.get_y() + 5))

    # terms
    pdf.ln(4)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*MUTED)
    terms = [f"Tax is charged at {GST_RATE}% GST on the taxable value. Whether tax is payable on reverse charge: No.",
             f"Paid in full on {_day(inv['paid_at'])}. Thank you." if inv.get("paid_at") else f"Please pay by {_day(inv['due_at'])}; service may be paused after the due date.",
             "Amounts are in Indian Rupees (INR)."]
    for tline in terms:
        pdf.multi_cell(w, 4.5, _t(tline), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
