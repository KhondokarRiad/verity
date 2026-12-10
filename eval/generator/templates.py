"""HTML invoice layouts rendered to PDF with PyMuPDF's Story engine.

Seven *development* layouts plus two *held-out* layouts (``h1_statement``,
``h2_grid``) whose wording/structure was not used while tuning the
deterministic extractor - they measure generalisation honestly.
"""

from __future__ import annotations

import html
import io
import random

import pymupdf

from .spec import InvoiceSpec, fmt_amount, fmt_date

DEV_TEMPLATES = ["classic", "modern", "european", "receipt", "consulting", "india_gst", "multipage"]
HELDOUT_TEMPLATES = ["h1_statement", "h2_grid"]
ALL_TEMPLATES = DEV_TEMPLATES + HELDOUT_TEMPLATES

# what each layout actually prints (ground truth must only contain printed values)
NO_DUE_DATE = {"european", "receipt", "india_gst", "h1_statement", "h2_grid"}
ITEM_COLUMNS = {
    "receipt": {"quantity", "amount"},
    "consulting": {"amount"},
    "h1_statement": {"amount"},
}


def printed_label(spec: InvoiceSpec) -> dict:
    """Ground-truth label restricted to the values the layout really prints."""
    lab = spec.label()
    if spec.template in NO_DUE_DATE:
        lab["due_date"] = None
    cols = ITEM_COLUMNS.get(spec.template, {"quantity", "unit_price", "amount"})
    for it in lab["line_items"]:
        for k in ("quantity", "unit_price"):
            if k not in cols:
                it[k] = None
    return lab

BASE_CSS = """
* { font-family: sans-serif; }
body { font-size: 10pt; color: #111; }
table { border-collapse: collapse; }
td, th { padding: 3px 6px; vertical-align: top; white-space: nowrap; }
th { text-align: left; }
.r { text-align: right; }
.c { text-align: center; }
.muted { color: #555; font-size: 8.5pt; }
.big { font-size: 18pt; font-weight: bold; }
.title { font-size: 22pt; font-weight: bold; }
"""


def e(s: object) -> str:
    return html.escape(str(s)) if s is not None else ""


def _amt(spec: InvoiceSpec, v, symbol: bool = False) -> str:
    s = fmt_amount(v, spec.number_style)
    if symbol:
        if spec.number_style == "eu":
            return f"{s} {spec.symbol}"
        return f"{spec.symbol}{s}" if len(spec.symbol) == 1 else f"{spec.symbol} {s}"
    return s


def _rate(spec: InvoiceSpec) -> str:
    if spec.tax_rate is None:
        return ""
    pct = (spec.tax_rate * 100).normalize()
    return f"{pct:f}".rstrip("0").rstrip(".") + "%"


def _addr(lines: list[str]) -> str:
    return "<br/>".join(e(a) for a in lines)


def _totals(rows: str) -> str:
    """Right-aligned totals block (spacer cell; MuPDF ignores table margins)."""
    return (f"<table style='width:100%; margin-top:10px'><tr><td style='width:52%'>&#160;</td><td>"
            f"<table style='width:100%'>{rows}</table></td></tr></table>")


def _items_rows(spec: InvoiceSpec, cols: list[str]) -> str:
    rows = []
    for idx, it in enumerate(spec.items, 1):
        cells = []
        for c in cols:
            if c == "no":
                cells.append(f"<td class='c'>{idx}</td>")
            elif c == "desc":
                cells.append(f"<td>{e(it.description)}</td>")
            elif c == "hsn":
                cells.append(f"<td class='c'>{8471 + idx * 7}</td>")
            elif c == "qty":
                q = it.quantity if it.quantity is not None else ""
                cells.append(f"<td class='c'>{e(q)}</td>")
            elif c == "price":
                cells.append(f"<td class='r'>{_amt(spec, it.unit_price) if it.unit_price is not None else ''}</td>")
            elif c == "amount":
                cells.append(f"<td class='r'>{_amt(spec, it.amount)}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "\n".join(rows)


# --------------------------------------------------------------------------- #
def classic(spec: InvoiceSpec, rng: random.Random) -> str:
    ds = rng.choice([0, 0, 1, 2])
    due = f"Due Date: {fmt_date(spec.due_date, spec.date_order, ds)}<br/>" if spec.due_date else ""
    tax_row = (f"<tr><td>{e(spec.tax_label)} ({_rate(spec)})</td><td class='r'>{_amt(spec, spec.tax)}</td></tr>"
               if spec.tax is not None else "")
    cust = (f"<p><b>Bill To:</b><br/>{e(spec.customer.name)}<br/>{_addr(spec.customer.address)}</p>"
            if spec.customer else "")
    return f"""
<table style="width:100%"><tr>
<td><span class="big">{e(spec.supplier.name)}</span><br/>{_addr(spec.supplier.address)}<br/>
<span class="muted">Tax ID: {e(spec.supplier.tax_id)} &#183; {e(spec.supplier.email)}</span></td>
<td class="r"><span class="title">INVOICE</span><br/>Invoice No: {e(spec.number)}<br/>
Date: {fmt_date(spec.issue_date, spec.date_order, ds)}<br/>{due}</td></tr></table>
{cust}
<table style="width:100%; margin-top:10px">
<tr style="background-color:#e5e7eb"><th>Description</th><th class="c">Qty</th><th class="r">Unit Price</th><th class="r">Amount</th></tr>
{_items_rows(spec, ["desc", "qty", "price", "amount"])}
</table>
{_totals(f"""<tr><td>Subtotal</td><td class="r">{_amt(spec, spec.subtotal)}</td></tr>
{tax_row}
<tr><td><b>Total ({spec.currency})</b></td><td class="r"><b>{_amt(spec, spec.total, True)}</b></td></tr>""")}
<p class="muted" style="margin-top:24px">Thank you for your business. Please pay within the agreed terms.</p>
"""


def modern(spec: InvoiceSpec, rng: random.Random) -> str:
    due = fmt_date(spec.due_date, spec.date_order, 1) if spec.due_date else "On receipt"
    tax_row = (f"<tr><td>Tax ({_rate(spec)})</td><td class='r'>{_amt(spec, spec.tax)}</td></tr>"
               if spec.tax is not None else "")
    cust = (f"<p><span class='muted'>BILLED TO</span><br/><b>{e(spec.customer.name)}</b><br/>{_addr(spec.customer.address)}</p>"
            if spec.customer else "")
    return f"""
<div style="background-color:#1e3a8a; color:#ffffff; padding:14px">
<span class="big">{e(spec.supplier.name)}</span><br/><span style="font-size:8.5pt">{e(", ".join(spec.supplier.address))}</span></div>
<table style="width:100%; margin-top:14px"><tr>
<td><span class="muted">INVOICE NO.</span><br/><b>{e(spec.number)}</b></td>
<td><span class="muted">ISSUE DATE</span><br/><b>{fmt_date(spec.issue_date, spec.date_order, 1)}</b></td>
<td><span class="muted">DUE DATE</span><br/><b>{due}</b></td>
<td class="r"><span class="muted">AMOUNT DUE</span><br/><b>{_amt(spec, spec.total, True)}</b></td>
</tr></table>
{cust}
<table style="width:100%; margin-top:8px">
<tr style="background-color:#dbeafe"><th>Item</th><th class="c">Hours</th><th class="r">Rate</th><th class="r">Line Total</th></tr>
{_items_rows(spec, ["desc", "qty", "price", "amount"])}
</table>
{_totals(f"""<tr><td>Subtotal</td><td class="r">{_amt(spec, spec.subtotal)}</td></tr>{tax_row}
<tr><td><b>Total Due</b></td><td class="r"><b>{_amt(spec, spec.total, True)} {spec.currency}</b></td></tr>""")}
"""


def european(spec: InvoiceSpec, rng: random.Random) -> str:
    cust = (f"<p><span class='muted'>Invoice to:</span><br/>{e(spec.customer.name)}<br/>{_addr(spec.customer.address)}</p>"
            if spec.customer else "<p>&#160;</p>")
    delivery = fmt_date(spec.issue_date, "dmy", 4)
    tax_row = (f"<tr><td>{e(spec.tax_label)} {_rate(spec)}</td><td class='r'>{_amt(spec, spec.tax, True)}</td></tr>"
               if spec.tax is not None else "")
    return f"""
<p class="muted">{e(spec.supplier.name)} &#183; {e(" &#183; ".join(spec.supplier.address))}</p>
<table style="width:100%"><tr><td width="270" style="white-space:normal">{cust}</td>
<td style="white-space:normal"><b style="font-size:14pt">{e(spec.supplier.name)}</b><br/>
Invoice no.: {e(spec.number)}<br/>Invoice date: {fmt_date(spec.issue_date, "dmy", 4)}<br/>
Customer no.: K-{rng.randint(10000, 99999)}<br/>Delivery date: {delivery}</td></tr></table>
<p class="title" style="font-size:16pt">Invoice</p>
<table style="width:100%">
<tr style="background-color:#f3f4f6"><th>Pos.</th><th>Description</th><th class="c">Quantity</th><th class="r">Unit price</th><th class="r">Total</th></tr>
{_items_rows(spec, ["no", "desc", "qty", "price", "amount"])}
</table>
{_totals(f"""<tr><td>Net amount</td><td class="r">{_amt(spec, spec.subtotal, True)}</td></tr>{tax_row}
<tr><td><b>Gross amount</b></td><td class="r"><b>{_amt(spec, spec.total, True)}</b></td></tr>""")}
<p class="muted" style="margin-top:20px">Bank: Sparkasse &#183; IBAN DE{rng.randint(10, 99)} 1002 0500 {rng.randint(1000, 9999)} {rng.randint(1000, 9999)} 00 &#183; BIC BFSWDE33</p>
"""


def receipt(spec: InvoiceSpec, rng: random.Random) -> str:
    tax_row = (f"<tr><td>{e(spec.tax_label)} ({_rate(spec)})</td><td class='r'>{_amt(spec, spec.tax)}</td></tr>"
               if spec.tax is not None else "")
    rows = "".join(
        f"<tr><td width='118' style='white-space:normal'>{e(it.description)}</td><td class='c'>{e(it.quantity)}</td>"
        f"<td class='r'>{_amt(spec, it.amount)}</td></tr>"
        for it in spec.items)
    return f"""
<p class="c"><b style="font-size:13pt">{e(spec.supplier.name)}</b><br/>{_addr(spec.supplier.address[:2])}<br/>{e(spec.supplier.phone)}</p>
<p>Receipt #: {e(spec.number)}<br/>Date: {fmt_date(spec.issue_date, spec.date_order, 1)} {rng.randint(8, 20):02d}:{rng.randint(0, 59):02d}</p>
<table style="width:100%"><tr><th>Item</th><th class="c">Qty</th><th class="r">Amount</th></tr>{rows}</table>
<table style="width:100%; margin-top:8px">
<tr><td>Sub Total</td><td class="r">{_amt(spec, spec.subtotal)}</td></tr>{tax_row}
<tr><td><b>TOTAL</b></td><td class="r"><b>{_amt(spec, spec.total, True)}</b></td></tr></table>
<p class="c muted">Paid by card ****{rng.randint(1000, 9999)}<br/>Thank you for shopping with us!</p>
"""


def consulting(spec: InvoiceSpec, rng: random.Random) -> str:
    cust = (f"<b>Bill To:</b><br/>{e(spec.customer.name)}<br/>{_addr(spec.customer.address)}" if spec.customer else "")
    tax_row = (f"<tr><td>Tax ({_rate(spec)})</td><td class='r'>{_amt(spec, spec.tax)}</td></tr>"
               if spec.tax is not None else "")
    rows = "".join(f"<tr><td>{e(it.description)}</td><td class='r'>{_amt(spec, it.amount)}</td></tr>" for it in spec.items)
    due = f"<br/>Due Date: {fmt_date(spec.due_date, spec.date_order, 3)}" if spec.due_date else ""
    return f"""
<p class="title">Invoice</p>
<table style="width:100%"><tr>
<td width="250" style="white-space:normal"><b>Bill From:</b><br/>{e(spec.supplier.name)}<br/>{_addr(spec.supplier.address)}<br/>{e(spec.supplier.email)}</td>
<td style="white-space:normal">{cust}</td></tr></table>
<p>Invoice Number: {e(spec.number)}<br/>Date of Issue: {fmt_date(spec.issue_date, spec.date_order, 3)}{due}</p>
<table style="width:100%"><tr style="background-color:#ecfdf5"><th>Description</th><th class="r">Amount</th></tr>{rows}</table>
{_totals(f"""<tr><td>Subtotal</td><td class="r">{_amt(spec, spec.subtotal)}</td></tr>{tax_row}
<tr><td><b>Total Due</b></td><td class="r"><b>{_amt(spec, spec.total, True)}</b></td></tr>""")}
"""


def india_gst(spec: InvoiceSpec, rng: random.Random) -> str:
    half = None
    if spec.tax is not None:
        half = (spec.tax / 2).quantize(spec.tax)  # tax built so halves are exact enough for display
    cust = (f"<p><b>Buyer (Bill to)</b><br/>{e(spec.customer.name)}<br/>{_addr(spec.customer.address)}</p>" if spec.customer else "")
    tax_rows = ""
    if spec.tax is not None:
        r = (spec.tax_rate * 50).normalize()
        tax_rows = (f"<tr><td>CGST @ {r:f}%</td><td class='r'>{_amt(spec, half)}</td></tr>"
                    f"<tr><td>SGST @ {r:f}%</td><td class='r'>{_amt(spec, spec.tax - half)}</td></tr>"
                    f"<tr><td>Total Tax</td><td class='r'>{_amt(spec, spec.tax)}</td></tr>")
    return f"""
<p class="c"><b style="font-size:16pt">TAX INVOICE</b></p>
<table style="width:100%"><tr><td><b>{e(spec.supplier.name)}</b><br/>{_addr(spec.supplier.address)}<br/>GSTIN: 29ABCDE{rng.randint(1000, 9999)}F1Z5</td>
<td class="r">Invoice No: {e(spec.number)}<br/>Dated: {fmt_date(spec.issue_date, "dmy", 2)}<br/>Mode of Payment: NEFT</td></tr></table>
{cust}
<table style="width:100%">
<tr style="background-color:#fef3c7"><th>Sl No</th><th>Description of Goods</th><th>HSN/SAC</th><th class="c">Qty</th><th class="r">Rate</th><th class="r">Amount</th></tr>
{_items_rows(spec, ["no", "desc", "hsn", "qty", "price", "amount"])}
</table>
{_totals(f"""<tr><td>Taxable Value</td><td class="r">{_amt(spec, spec.subtotal, True)}</td></tr>{tax_rows}
<tr><td><b>Grand Total</b></td><td class="r"><b>{_amt(spec, spec.total, True)}</b></td></tr>""")}
<p class="muted">Amount chargeable (in words): as stated above. E. &amp; O.E.</p>
"""


def h1_statement(spec: InvoiceSpec, rng: random.Random) -> str:
    rows = "".join(
        f"<tr><td>{e(it.description)}</td><td>{fmt_date(spec.issue_date, spec.date_order, 3)}</td><td class='r'>{_amt(spec, it.amount)}</td></tr>"
        for it in spec.items)
    tax_row = f"<p>Tax: {_amt(spec, spec.tax)}</p>" if spec.tax is not None else ""
    cust = f"<p>Customer: {e(spec.customer.name)}</p>" if spec.customer else ""
    return f"""
<p class="muted">STATEMENT OF CHARGES</p>
<p class="big">{e(spec.supplier.name)}</p>
<p>Reference: {e(spec.number)}<br/>Issued: {fmt_date(spec.issue_date, spec.date_order, 1)}</p>
{cust}
<table style="width:100%"><tr><th>Service</th><th>Period</th><th class="r">Charge</th></tr>{rows}</table>
<p>Net: {_amt(spec, spec.subtotal)}</p>{tax_row}
<p><b>Amount payable: {_amt(spec, spec.total, True)} {spec.currency}</b></p>
"""


def h2_grid(spec: InvoiceSpec, rng: random.Random) -> str:
    cust = e(spec.customer.name) if spec.customer else "-"
    tax_row = f"<tr><td class='r'>TAX</td><td class='r'>{_amt(spec, spec.tax)}</td></tr>" if spec.tax is not None else ""
    return f"""
<table style="width:100%"><tr><td><span class="big">{e(spec.supplier.name)}</span></td><td class="r"><span class="title">INVOICE</span></td></tr></table>
<table style="width:100%; margin-top:10px; border: 1px solid #999">
<tr class="muted"><td>INVOICE NUMBER</td><td>INVOICE DATE</td><td>PAYMENT TERMS</td><td>CUSTOMER</td></tr>
<tr><td><b>{e(spec.number)}</b></td><td><b>{fmt_date(spec.issue_date, spec.date_order, 2)}</b></td><td>Net 30</td><td><b>{cust}</b></td></tr>
</table>
<table style="width:100%; margin-top:12px">
<tr style="background-color:#eee"><th>Product</th><th class="c">Units</th><th class="r">Unit Cost</th><th class="r">Total</th></tr>
{_items_rows(spec, ["desc", "qty", "price", "amount"])}
</table>
{_totals(f"""<tr><td class="r">SUBTOTAL</td><td class="r">{_amt(spec, spec.subtotal)}</td></tr>{tax_row}
<tr><td class="r"><b>TOTAL</b></td><td class="r"><b>{_amt(spec, spec.total, True)}</b></td></tr>""")}
"""


RENDERERS = {
    "classic": classic, "modern": modern, "european": european, "receipt": receipt,
    "consulting": consulting, "india_gst": india_gst, "multipage": classic,
    "h1_statement": h1_statement, "h2_grid": h2_grid,
}


def render_pdf(spec: InvoiceSpec, seed: int) -> bytes:
    """Render an invoice spec to PDF bytes (adds 'Page x of y' footers)."""
    rng = random.Random(seed)
    body = RENDERERS[spec.template](spec, rng)
    story = pymupdf.Story(html=f"<body>{body}</body>", user_css=BASE_CSS)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    if spec.template == "receipt":
        mediabox = pymupdf.Rect(0, 0, 260, 620)
        where = mediabox + (14, 14, -14, -14)
    else:
        mediabox = pymupdf.paper_rect("a4" if spec.currency != "USD" else "letter")
        where = mediabox + (40, 40, -40, -50)
    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    doc = pymupdf.open(stream=buf.getvalue(), filetype="pdf")
    if doc.page_count > 1:
        for i, page in enumerate(doc):
            page.insert_text((page.rect.width - 110, page.rect.height - 22), f"Page {i + 1} of {doc.page_count}",
                             fontsize=8, fontname="helv")
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out
