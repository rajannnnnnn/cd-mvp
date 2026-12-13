"""The tax invoice as a PDF (ADR 0084). Pure: facts in, bytes out; no database, no storage, no clock.

Uses fpdf2's built-in Helvetica, which covers Latin-1 only. The rupee sign is written "Rs." and any character outside Latin-1 (for example
a business name typed in Devanagari) becomes "?" rather than failing the invoice. A Unicode font would lift that: see the ADR."""
from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from fpdf import FPDF

INK, MUTED, LINE, BRAND = (17, 17, 17), (102, 102, 102), (221, 221, 221), (16, 122, 87)


def _t(s: Any) -> str:
    """Text Helvetica can draw: the rupee sign spelled out, typographic quotes and dashes simplified, anything else outside Latin-1 as '?'."""
    out = str(s if s is not None else "")
    for a, b in (("₹", "Rs. "), ("–", "-"), ("—", "-"), ("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"'), ("…", "..."), ("·", "-")):
        out = out.replace(a, b)
    return out.encode("latin-1", "replace").decode("latin-1")


def rupees(paise: int) -> str:
    return f"Rs. {paise / 100:,.2f}"


def _day(t: datetime | None) -> str:
    return t.strftime("%d %b %Y") if t else ""


def render_invoice_pdf(inv: dict[str, Any], business: dict[str, Any], seller: dict[str, str]) -> bytes:
    """One A4 page per invoice (more if it has many lines). `inv` is an invoices row; `business` has name and profile; `seller` name, address, gstin."""
    pdf = FPDF(format="A4", unit="mm")
    pdf.set_title(_t(f"Invoice {inv['number']}"))
    pdf.set_author(_t(seller.get("name", "")))
    pdf.set_creator("ChatDeal")
    pdf.set_margins(18, 18, 18)
    pdf.set_auto_page_break(True, 18)
    pdf.add_page()
    w = pdf.w - pdf.l_margin - pdf.r_margin

    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(w * 0.6, 10, "Tax invoice")
    paid = inv["status"] == "paid"
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(*(BRAND if paid else (180, 110, 0)))
    pdf.cell(w * 0.4, 10, _t(str(inv["status"]).upper()), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*MUTED)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(w, 6, _t(f"{inv['number']}  -  issued {_day(inv['issued_at'])}  -  due {_day(inv['due_at'])}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # seller and buyer side by side
    top = pdf.get_y()
    col = w / 2 - 4
    for x, head, lines in ((pdf.l_margin, "From", [seller.get("name", ""), seller.get("address", ""), f"GSTIN {seller.get('gstin', '')}"]),
                           (pdf.l_margin + w / 2 + 4, "Billed to", [business.get("name", ""), ((business.get("profile") or {}).get("address") or "")])):
        pdf.set_xy(x, top)
        pdf.set_text_color(*MUTED)
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(col, 5, head.upper(), new_x="LEFT", new_y="NEXT")
        pdf.set_text_color(*INK)
        for i, line in enumerate(x for x in lines if x):
            pdf.set_font("Helvetica", "B" if i == 0 else "", 11 if i == 0 else 10)
            pdf.multi_cell(col, 5.5, _t(line), new_x="LEFT", new_y="NEXT")
    pdf.set_y(max(pdf.get_y(), top + 24) + 6)

    # lines
    widths = (w * 0.52, w * 0.1, w * 0.19, w * 0.19)
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*MUTED)
    for (head, align), cw in zip((("DESCRIPTION", "L"), ("QTY", "R"), ("RATE", "R"), ("AMOUNT", "R")), widths, strict=True):
        pdf.cell(cw, 8, head, align=align)
    pdf.ln(8)
    pdf.set_draw_color(*LINE)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + w, pdf.get_y())
    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "", 10)
    for x in inv["lines"] or []:
        text = _t(x["description"])
        wrapped = cast(list[str], pdf.multi_cell(widths[0] - 2, 5.5, text, dry_run=True, output="LINES", align="L"))   # output=LINES: the wrapped lines
        n = len(wrapped)
        h = max(9.0, n * 5.5 + 3.5)
        if pdf.get_y() + h > pdf.page_break_trigger:
            pdf.add_page()
        y = pdf.get_y()
        pdf.set_xy(pdf.l_margin, y + 1.75)
        pdf.multi_cell(widths[0] - 2, 5.5, text, align="L")
        pdf.set_xy(pdf.l_margin + widths[0], y)
        pdf.cell(widths[1], 9, str(x["quantity"]), align="R")
        pdf.cell(widths[2], 9, rupees(int(x["unit_paise"])), align="R")
        pdf.cell(widths[3], 9, rupees(int(x["amount_paise"])), align="R")
        pdf.set_y(y + h)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + w, pdf.get_y())

    # totals
    pdf.ln(2)
    for label, paise, bold in (("Subtotal", inv["subtotal_paise"], False), ("GST (18%)", inv["gst_paise"], False), ("Total", inv["total_paise"], True)):
        pdf.set_font("Helvetica", "B" if bold else "", 11 if bold else 10)
        pdf.cell(widths[0] + widths[1], 8, "")
        pdf.cell(widths[2], 8, label, align="R")
        pdf.cell(widths[3], 8, rupees(int(paise)), align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(6)
    pdf.set_text_color(*MUTED)
    pdf.set_font("Helvetica", "", 9)
    note = f"Service period {_day(inv['period_start'])} to {_day(inv['period_end'])}."
    if inv.get("paid_at"):
        note += f" Paid on {_day(inv['paid_at'])}."
    pdf.multi_cell(w, 5, _t(note))
    return bytes(pdf.output())
