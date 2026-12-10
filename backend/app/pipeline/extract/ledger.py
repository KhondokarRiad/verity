"""Tabular spreadsheets: AP registers / ledgers and line-level exports.

A sheet is classified by its header row:

* **ledger**     - one row per invoice (invoice no + amounts, no item columns).
                   Every row becomes a ``ledger_entry`` record; these are the
                   books against which documents are cross-verified.
* **line-level** - item columns (description / qty / price) and repeated invoice
                   numbers: rows are grouped into invoices with line items.
* **form**       - no recognisable header row: the sheet is an invoice laid out
                   like a document and is handled by the layout extractor.

Every value keeps its cell reference (``Sheet!C7``) as evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from app.pipeline.extract.base import (
    Evidence,
    FieldResult,
    InvoiceExtraction,
    LineItemResult,
)
from app.pipeline.extract.normalize import (
    CURRENCY_CODES,
    clean_party_name,
    detect_decimal_comma,
    parse_amount,
    parse_date,
    symbol_to_code,
)
from app.pipeline.spreadsheet import SheetTable, col_letter

SYNONYMS: dict[str, tuple[str, ...]] = {
    "invoice_number": ("invoice no", "invoice number", "invoice num", "invoice #", "invoice id", "inv no", "inv #",
                       "inv number", "invoice", "bill no", "bill number", "document no", "document number", "doc no",
                       "reference", "ref", "invoice ref", "invoice reference", "invoice_number", "invoiceno"),
    "invoice_date": ("invoice date", "date", "bill date", "issue date", "document date", "doc date", "posting date",
                     "invoice_date", "inv date", "date issued"),
    "due_date": ("due date", "payment due", "due", "due_date", "payment date due"),
    "supplier_name": ("supplier", "vendor", "supplier name", "vendor name", "seller", "payee", "creditor", "from",
                      "supplier_name", "vendor_name"),
    "customer_name": ("customer", "client", "customer name", "client name", "buyer", "bill to", "sold to",
                      "customer_name", "debtor"),
    "subtotal": ("subtotal", "sub total", "net", "net amount", "amount excl tax", "amount excl vat", "taxable value",
                 "net total", "net value", "amount before tax", "sub_total", "excl vat", "excl tax"),
    "tax": ("tax", "vat", "gst", "tax amount", "vat amount", "gst amount", "sales tax", "tax_amount", "total tax"),
    "total": ("total", "gross", "total amount", "grand total", "invoice total", "gross amount", "amount due",
              "total_amount", "invoice amount", "amount incl tax", "amount incl vat", "gross total"),
    "currency": ("currency", "ccy", "cur", "curr", "currency code"),
    "description": ("description", "item", "item description", "details", "product", "service", "particulars",
                    "line description"),
    "quantity": ("qty", "quantity", "units", "hours", "qty."),
    "unit_price": ("unit price", "price", "rate", "unit cost", "unit_price", "price per unit"),
    "line_amount": ("line total", "line amount", "line_amount", "ext price", "extended amount", "line value"),
    "amount": ("amount", "value"),
}
_NORMALISED = {k: {re.sub(r"[^a-z#]", "", s) for s in v} for k, v in SYNONYMS.items()}


def _norm_header(s: str) -> str:
    return re.sub(r"[^a-z#]", "", (s or "").lower())


@dataclass
class TableLayout:
    header_row: int
    columns: dict[str, int]  # field -> column index
    kind: str  # ledger | lines


def detect_table(sheet: SheetTable, max_scan: int = 20) -> TableLayout | None:
    best: tuple[int, int, dict[str, int]] | None = None
    for r, row in enumerate(sheet.rows[:max_scan]):
        cols: dict[str, int] = {}
        for c, cell in enumerate(row):
            h = _norm_header(cell)
            if not h or len(h) > 40:
                continue
            for fname, variants in _NORMALISED.items():
                if h in variants and fname not in cols:
                    cols[fname] = c
                    break
        score = len(cols)
        if best is None or score > best[0]:
            best = (score, r, cols)
    if best is None:
        return None
    score, r, cols = best
    has_id = "invoice_number" in cols
    amounts = {"subtotal", "tax", "total", "amount", "line_amount"} & set(cols)
    if score < 3 or not has_id or not amounts:
        return None
    data_rows = [row for row in sheet.rows[r + 1:] if any(cell for cell in row)]
    if len(data_rows) < 1:
        return None
    line_level = "description" in cols or "quantity" in cols or "unit_price" in cols or "line_amount" in cols
    if line_level:
        if "amount" in cols and "line_amount" not in cols:
            cols["line_amount"] = cols.pop("amount")
    elif "amount" in cols and "total" not in cols:
        cols["total"] = cols.pop("amount")
    cols.pop("amount", None)
    return TableLayout(r, cols, "lines" if line_level else "ledger")


class LedgerExtractor:
    name = "ledger"

    def extract(self, sheet: SheetTable, layout: TableLayout, page_number: int) -> list[InvoiceExtraction]:
        sample = " ".join(c for row in sheet.rows[layout.header_row + 1: layout.header_row + 60] for c in row if c)
        self.decimal_comma = detect_decimal_comma(sample)
        self.sheet = sheet
        self.page = page_number
        rows = self._data_rows(layout)
        if layout.kind == "ledger":
            return [self._row_to_entry(r, row, layout) for r, row in rows]
        return self._group_lines(rows, layout)

    # ------------------------------------------------------------------ #
    def _data_rows(self, layout: TableLayout) -> list[tuple[int, list[str]]]:
        out: list[tuple[int, list[str]]] = []
        blank_run = 0
        id_col = layout.columns["invoice_number"]
        for r in range(layout.header_row + 1, len(self.sheet.rows)):
            row = self.sheet.rows[r]
            if not any(cell for cell in row):
                blank_run += 1
                if blank_run >= 3 and out:
                    break
                continue
            blank_run = 0
            ident = row[id_col] if id_col < len(row) else ""
            first = next((c for c in row if c), "")
            if not ident and re.match(r"(?i)^\s*(grand\s+)?total|^\s*sum\b", first):
                break  # summary row
            if not ident:
                continue
            out.append((r, row))
        return out

    def _cell(self, row: list[str], layout: TableLayout, fname: str) -> tuple[str | None, str | None]:
        c = layout.columns.get(fname)
        if c is None or c >= len(row):
            return None, None
        v = (row[c] or "").strip()
        return (v or None), f"{self.sheet.name}!{col_letter(c)}"

    def _field(self, fname: str, raw: str | None, ref: str | None, r: int, row: list[str]) -> FieldResult | None:
        if raw is None:
            return None
        value = _parse(fname, raw, self.decimal_comma)
        if value is None:
            return FieldResult(None, 0.0, self.name, None, raw, [f"cell value {raw!r} could not be parsed"])
        cell = f"{ref}{r + 1}" if ref else None
        ev = Evidence(page=self.page, bbox=None, text=" | ".join(c for c in row if c)[:300], cell=cell)
        conf = 0.97
        notes: list[str] = []
        if fname in ("invoice_date", "due_date") and isinstance(value, date) and re.fullmatch(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}", raw):
            a, b = re.split(r"[/.-]", raw)[:2]
            if int(a) <= 12 and int(b) <= 12 and a != b:
                notes.append("day/month order ambiguous; resolved from document context")
                conf = 0.75
        return FieldResult(value, conf, self.name, ev, raw, notes)

    def _row_to_entry(self, r: int, row: list[str], layout: TableLayout) -> InvoiceExtraction:
        ext = InvoiceExtraction(method=self.name, record_type="ledger_entry", page_start=self.page,
                                page_end=self.page, source_ref=f"{self.sheet.name}!{r + 1}", document_type="ledger_entry")
        for fname in ("invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name",
                      "subtotal", "tax", "total", "currency"):
            raw, ref = self._cell(row, layout, fname)
            fr = self._field(fname, raw, ref, r, row)
            if fr is not None and fr.present:
                ext.fields[fname] = fr
            elif fr is not None:
                ext.warnings.append(fr.notes[0])
        return ext

    def _group_lines(self, rows: list[tuple[int, list[str]]], layout: TableLayout) -> list[InvoiceExtraction]:
        groups: dict[str, list[tuple[int, list[str]]]] = {}
        for r, row in rows:
            raw, _ = self._cell(row, layout, "invoice_number")
            groups.setdefault(raw or "", []).append((r, row))
        out: list[InvoiceExtraction] = []
        for members in groups.values():
            r0, row0 = members[0]
            ext = InvoiceExtraction(method=self.name, record_type="invoice", page_start=self.page, page_end=self.page,
                                    source_ref=f"{self.sheet.name}!{members[0][0] + 1}:{members[-1][0] + 1}")
            for fname in ("invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name",
                          "subtotal", "tax", "total", "currency"):
                raw, ref = self._cell(row0, layout, fname)
                fr = self._field(fname, raw, ref, r0, row0)
                if fr is not None and fr.present:
                    # header values repeated on every row must agree
                    others = {self._cell(row, layout, fname)[0] for _, row in members}
                    if len(others - {None}) > 1:
                        fr.confidence = 0.5
                        fr.notes.append(f"rows of this invoice disagree on {fname}: {sorted(o for o in others if o)}")
                    ext.fields[fname] = fr
            for r, row in members:
                desc, _ = self._cell(row, layout, "description")
                q_raw, _ = self._cell(row, layout, "quantity")
                p_raw, _ = self._cell(row, layout, "unit_price")
                a_raw, a_ref = self._cell(row, layout, "line_amount")
                item = LineItemResult(
                    description=desc or "",
                    quantity=_num(q_raw, self.decimal_comma),
                    unit_price=_num(p_raw, self.decimal_comma),
                    amount=_num(a_raw, self.decimal_comma),
                    confidence=0.97,
                    evidence=Evidence(page=self.page, cell=f"{a_ref}{r + 1}" if a_ref else None,
                                      text=" | ".join(c for c in row if c)[:300]),
                )
                ext.line_items.append(item)
            out.append(ext)
        return out


def _num(raw: str | None, decimal_comma: bool | None) -> Decimal | None:
    if raw is None or raw == "":
        return None
    s = raw.strip()
    if re.fullmatch(r"-?\d+(?:\.\d+)?", s) and not decimal_comma:
        try:
            return Decimal(s)
        except InvalidOperation:
            return None
    return parse_amount(s, decimal_comma)


def _parse(fname: str, raw: str, decimal_comma: bool | None):
    if fname in ("subtotal", "tax", "total"):
        return _num(raw, decimal_comma)
    if fname in ("invoice_date", "due_date"):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T].*)?", raw):
            try:
                return date.fromisoformat(raw[:10])
            except ValueError:
                return None
        return parse_date(raw)
    if fname == "currency":
        code = raw.strip().upper()
        if code in CURRENCY_CODES:
            return code
        return symbol_to_code(raw.strip())
    if fname in ("supplier_name", "customer_name"):
        return clean_party_name(raw)
    if fname == "invoice_number":
        s = raw.strip()
        if re.fullmatch(r"\d+\.0", s):  # numeric ids stored as floats
            s = s[:-2]
        return s[:64] or None
    return raw
