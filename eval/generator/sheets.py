"""Spreadsheet writers: invoices laid out in sheets, AP ledgers and CSV exports."""

from __future__ import annotations

import csv
import io
from decimal import Decimal

from .spec import InvoiceSpec, fmt_date


def _f(v: Decimal | None) -> float | None:
    return None if v is None else float(v)


def invoice_rows(spec: InvoiceSpec) -> list[list[object]]:
    rows: list[list[object]] = [
        [spec.supplier.name, None, None, "INVOICE"],
        [", ".join(spec.supplier.address)],
        [],
        ["Invoice Number", spec.number, None, "Bill To", spec.customer.name if spec.customer else None],
        ["Invoice Date", fmt_date(spec.issue_date, spec.date_order, 3)],
        ["Due Date", fmt_date(spec.due_date, spec.date_order, 3) if spec.due_date else None],
        ["Currency", spec.currency],
        [],
        ["Description", "Quantity", "Unit Price", "Amount"],
    ]
    for it in spec.items:
        rows.append([it.description, _f(it.quantity), _f(it.unit_price), _f(it.amount)])
    rows.append([])
    rows.append([None, None, "Subtotal", _f(spec.subtotal)])
    if spec.tax is not None:
        rows.append([None, None, f"{spec.tax_label}", _f(spec.tax)])
    rows.append([None, None, "Total", _f(spec.total)])
    return rows


def invoice_xlsx(spec: InvoiceSpec) -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    for r in invoice_rows(spec):
        ws.append(r)
    notes = wb.create_sheet("Payment")
    notes.append(["Bank", "First National"])
    notes.append(["Account", "0012345678"])
    notes.append(["Terms", "Net 30"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def invoice_xls(spec: InvoiceSpec) -> bytes:
    import xlwt

    wb = xlwt.Workbook()
    ws = wb.add_sheet("Invoice")
    for r, row in enumerate(invoice_rows(spec)):
        for c, v in enumerate(row):
            if v is not None:
                ws.write(r, c, v)
    ws2 = wb.add_sheet("Payment")
    ws2.write(0, 0, "Terms")
    ws2.write(0, 1, "Net 30")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


LEDGER_HEADER = ["Invoice No", "Vendor", "Invoice Date", "Net Amount", "VAT", "Gross Amount", "Currency", "Status"]


def ledger_row(spec: InvoiceSpec, *, total_override: Decimal | None = None) -> list[object]:
    return [spec.number, spec.supplier.name, spec.issue_date.isoformat(), _f(spec.subtotal), _f(spec.tax),
            _f(total_override if total_override is not None else spec.total), spec.currency, "Posted"]


def ledger_xlsx(groups: dict[str, list[list[object]]]) -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in groups.items():
        ws = wb.create_sheet(name)
        ws.append(["Accounts Payable Register"])
        ws.append([])
        ws.append(LEDGER_HEADER)
        for r in rows:
            ws.append(r)
    summary = wb.create_sheet("Summary")
    summary.append(["Sheets", len(groups)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def ledger_xls(rows: list[list[object]]) -> bytes:
    import xlwt

    wb = xlwt.Workbook()
    ws = wb.add_sheet("Register")
    for c, h in enumerate(LEDGER_HEADER):
        ws.write(0, c, h)
    for r, row in enumerate(rows, start=1):
        for c, v in enumerate(row):
            if v is not None:
                ws.write(r, c, v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def lines_csv(specs: list[InvoiceSpec], *, delimiter: str = ",", decimal_comma: bool = False,
              encoding: str = "utf-8") -> bytes:
    """Line-level export: one row per line item, invoice header repeated."""
    def num(v: Decimal | None) -> str:
        if v is None:
            return ""
        s = f"{v:.2f}"
        return s.replace(".", ",") if decimal_comma else s

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter)
    w.writerow(["invoice_number", "supplier", "customer", "invoice_date", "currency", "description",
                "quantity", "unit_price", "line_amount", "subtotal", "tax", "total"])
    for s in specs:
        for it in s.items:
            w.writerow([s.number, s.supplier.name, s.customer.name if s.customer else "", s.issue_date.isoformat(),
                        s.currency, it.description, num(it.quantity) if it.quantity is not None else "",
                        num(it.unit_price), num(it.amount), num(s.subtotal), num(s.tax), num(s.total)])
    return buf.getvalue().encode(encoding, errors="replace")
