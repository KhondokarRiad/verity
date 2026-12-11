"""Validation rules.

Rules are pure functions over :class:`InvoiceView`, a storage-agnostic view of
an invoice, so the same rules run right after extraction *and* after a reviewer
edits a value. Each rule yields :class:`Issue` objects with a stable ``code``,
a severity and - where it helps the reviewer - the expected value.

Severity policy: ``error`` and ``warning`` put the record in the review queue;
``info`` is shown but does not block approval.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.pipeline.extract.normalize import CURRENCY_CODES

ISSUE_CATALOG: dict[str, str] = {
    "MISSING_REQUIRED_FIELD": "A required field could not be found in the document",
    "MISSING_FIELD": "An expected field is missing",
    "INVALID_AMOUNT": "An amount is negative, zero or implausible",
    "TOTAL_MISMATCH": "Subtotal + tax does not equal the total",
    "TOTAL_ROUNDED": "The total is subtotal + tax rounded to a whole amount (round-off)",
    "SUBTOTAL_MISMATCH": "The line items do not add up to the subtotal",
    "LINE_ITEM_MATH": "Quantity x unit price does not equal the line amount",
    "TAX_RATE_UNUSUAL": "The implied tax rate is unusual",
    "FUTURE_DATE": "The invoice date is in the future",
    "DUE_BEFORE_ISSUE": "The due date is before the invoice date",
    "OLD_DATE": "The invoice date is unusually old",
    "AMBIGUOUS_DATE": "Day and month could be swapped",
    "UNKNOWN_CURRENCY": "The currency code is not recognised",
    "CURRENCY_INFERRED": "The currency was inferred, not printed",
    "LOW_CONFIDENCE": "A key field was extracted with low confidence",
    "UNGROUNDED_VALUE": "The AI proposed a value that is not printed in the document",
    "EXTRACTOR_DISAGREEMENT": "The two extractors read different values",
    "OCR_LOW_QUALITY": "The scan quality is poor; values may be misread",
    "OCR_CORRECTED": "An OCR misread was corrected using the arithmetic check",
    "AI_UNAVAILABLE": "AI extraction was unavailable; layout parser only",
    "DUPLICATE_INVOICE": "Another invoice has the same supplier and invoice number",
    "POSSIBLE_DUPLICATE": "Another invoice looks very similar",
    "DUPLICATE_FILE": "The same file was uploaded before",
    "CROSS_DOC_MISMATCH": "A related record in another document disagrees",
    "PARTIAL_DOCUMENT": "Some pages could not be read",
    "NO_LINE_ITEMS": "No line items were found",
    "NO_INVOICE_FOUND": "No invoice data was found in the document",
}

# typical severity of each code (some rules escalate or soften depending on context)
ISSUE_SEVERITY: dict[str, str] = {
    "MISSING_REQUIRED_FIELD": "error", "MISSING_FIELD": "warning", "INVALID_AMOUNT": "error",
    "TOTAL_MISMATCH": "error", "TOTAL_ROUNDED": "info", "SUBTOTAL_MISMATCH": "error", "LINE_ITEM_MATH": "warning",
    "TAX_RATE_UNUSUAL": "warning", "FUTURE_DATE": "warning", "DUE_BEFORE_ISSUE": "warning", "OLD_DATE": "warning",
    "AMBIGUOUS_DATE": "info", "UNKNOWN_CURRENCY": "warning", "CURRENCY_INFERRED": "info", "LOW_CONFIDENCE": "warning",
    "UNGROUNDED_VALUE": "error", "EXTRACTOR_DISAGREEMENT": "warning", "OCR_LOW_QUALITY": "warning",
    "OCR_CORRECTED": "warning", "AI_UNAVAILABLE": "info", "DUPLICATE_INVOICE": "error",
    "POSSIBLE_DUPLICATE": "warning", "DUPLICATE_FILE": "warning", "CROSS_DOC_MISMATCH": "warning",
    "PARTIAL_DOCUMENT": "warning", "NO_LINE_ITEMS": "info", "NO_INVOICE_FOUND": "warning",
}

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass
class Issue:
    code: str
    severity: str
    message: str
    field: str | None = None
    expected: str | None = None
    actual: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "severity": self.severity, "field": self.field, "message": self.message,
                "expected": self.expected, "actual": self.actual}


@dataclass
class LineView:
    description: str = ""
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


@dataclass
class InvoiceView:
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    currency: str | None = None
    document_type: str = "invoice"
    record_type: str = "invoice"
    line_items: list[LineView] = field(default_factory=list)
    field_meta: dict[str, dict[str, Any]] = field(default_factory=dict)  # confidence / notes / source per field
    ocr_confidence: float | None = None
    failed_pages: int = 0
    pre_flags: list[dict[str, Any]] = field(default_factory=list)  # flags raised during extraction


# ISO 4217 currencies whose minor unit is not 1/100
_ZERO_DECIMAL = {"BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG", "RWF", "UGX", "UYI", "VND", "VUV",
                 "XAF", "XOF", "XPF"}
_THREE_DECIMAL = {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}


def minor_unit(currency: str | None) -> Decimal:
    """Smallest amount the currency is printed in (1 for JPY, 0.001 for KWD, else 0.01)."""
    if currency in _ZERO_DECIMAL:
        return Decimal(1)
    if currency in _THREE_DECIMAL:
        return Decimal("0.001")
    return Decimal("0.01")


@dataclass
class RuleConfig:
    # Totals are checked to the cent: each term may be off by its rounding (tolerance_abs per term, or two minor
    # units of the currency when that is larger). A relative tolerance would hide real errors on large invoices
    # (1e-6 of a 1.2 M total is 1.22), so it is off unless configured.
    tolerance_abs: Decimal = Decimal("0.02")
    tolerance_rel: Decimal = Decimal("0")
    low_confidence: float = 0.6
    max_tax_rate: Decimal = Decimal("0.35")
    today: date | None = None
    future_grace_days: int = 1
    old_years: int = 10

    def close(self, a: Decimal, b: Decimal, n_terms: int = 1, currency: str | None = None) -> bool:
        per_term = max(self.tolerance_abs, 2 * minor_unit(currency))
        tol = max(per_term * n_terms, abs(b) * self.tolerance_rel)
        return abs(a - b) <= tol


def _fmt(v: Decimal | None) -> str | None:
    if v is None:
        return None
    return format(v.quantize(Decimal("0.01")), "f") if v == v.quantize(Decimal("0.01")) else format(v.normalize(), "f")


Rule = Callable[[InvoiceView, RuleConfig], Iterable[Issue]]


# --------------------------------------------------------------------------- #
def rule_required(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    if v.record_type == "ledger_entry":
        required = ("invoice_number", "total")
    else:
        required = ("invoice_number", "invoice_date", "supplier_name", "total")
    for f in required:
        if getattr(v, f) in (None, ""):
            yield Issue("MISSING_REQUIRED_FIELD", "error", f"{f.replace('_', ' ').capitalize()} was not found in the document.", f)
    if v.record_type == "invoice":
        if not v.currency:
            yield Issue("MISSING_FIELD", "warning", "Currency is not printed; amounts cannot be interpreted safely.", "currency")
        if not v.customer_name and v.document_type == "invoice":
            yield Issue("MISSING_FIELD", "info", "Customer name is not printed on the document.", "customer_name")


def rule_amounts(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    credit = v.document_type == "credit_note"
    for f in ("subtotal", "tax", "total"):
        val = getattr(v, f)
        if val is None:
            continue
        if val < 0 and not credit:
            yield Issue("INVALID_AMOUNT", "error", f"{f.capitalize()} is negative ({_fmt(val)}) on a non-credit document.", f, actual=_fmt(val))
        if abs(val) > Decimal("1e11"):
            yield Issue("INVALID_AMOUNT", "error", f"{f.capitalize()} is implausibly large ({_fmt(val)}).", f, actual=_fmt(val))
    if v.total is not None and v.total == 0 and v.line_items:
        yield Issue("INVALID_AMOUNT", "warning", "Total is zero although line items are present.", "total", actual="0")
    if v.subtotal is not None and v.total is not None and v.tax is not None and v.tax >= 0 and v.subtotal > v.total + cfg.tolerance_abs and not credit:
        yield Issue("INVALID_AMOUNT", "warning", "Subtotal is larger than the total.", "subtotal", expected=f"<= {_fmt(v.total)}", actual=_fmt(v.subtotal))


def rule_totals(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    s, t, T = v.subtotal, v.tax, v.total
    cur = v.currency
    if s is not None and t is not None and T is not None:
        computed = s + t
        diff = T - computed
        if cfg.close(computed, T, 2, cur):
            return
        if abs(diff) < 1 and T == T.to_integral_value() and computed != computed.to_integral_value():
            # many invoices (India, Switzerland, cash receipts) print a whole-number total with a round-off line
            yield Issue("TOTAL_ROUNDED", "info",
                        f"The total {_fmt(T)} is subtotal + tax ({_fmt(computed)}) rounded to a whole amount "
                        f"(round-off {_fmt(diff)}).", "total", expected=_fmt(computed), actual=_fmt(T))
        else:
            yield Issue("TOTAL_MISMATCH", "error",
                        f"Subtotal {_fmt(s)} + tax {_fmt(t)} = {_fmt(s + t)}, but the total is {_fmt(T)} "
                        f"(difference {_fmt(T - (s + t))}).", "total", expected=_fmt(s + t), actual=_fmt(T))
    elif s is not None and T is not None and t is None and not cfg.close(s, T, 1, cur):
        diff = T - s
        yield Issue("TOTAL_MISMATCH", "warning",
                    f"No tax amount was found, and the subtotal {_fmt(s)} differs from the total {_fmt(T)} "
                    f"by {_fmt(diff)} (possibly an unlabelled tax or fee).", "tax", expected=_fmt(diff), actual=None)


def rule_line_items(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    if v.record_type != "invoice":
        return
    items = v.line_items
    if not items:
        if v.document_type in ("invoice", "receipt") and v.total is not None:
            yield Issue("NO_LINE_ITEMS", "info", "No line items were found on the document.", "line_items")
        return
    for i, li in enumerate(items, start=1):
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            expected = li.quantity * li.unit_price
            if (not cfg.close(expected, li.amount, 1, v.currency)
                    and not cfg.close(expected.quantize(minor_unit(v.currency)), li.amount, 1, v.currency)):
                yield Issue("LINE_ITEM_MATH", "warning",
                            f"Line {i} ({li.description[:40]!s}): {_fmt(li.quantity)} x {_fmt(li.unit_price)} = "
                            f"{_fmt(expected)}, but the line amount is {_fmt(li.amount)}.",
                            f"line_items[{i - 1}].amount", expected=_fmt(expected), actual=_fmt(li.amount))
    amounts = [li.amount for li in items]
    if any(a is None for a in amounts):
        missing = sum(1 for a in amounts if a is None)
        yield Issue("SUBTOTAL_MISMATCH", "warning", f"{missing} line item(s) have no amount; the subtotal cannot be verified.", "line_items")
        return
    line_sum = sum(amounts, Decimal(0))
    n = len(items)
    if v.subtotal is not None:
        if not cfg.close(line_sum, v.subtotal, n, v.currency):
            yield Issue("SUBTOTAL_MISMATCH", "error",
                        f"The {n} line items add up to {_fmt(line_sum)}, but the subtotal is {_fmt(v.subtotal)} "
                        f"(difference {_fmt(v.subtotal - line_sum)}).", "subtotal", expected=_fmt(line_sum), actual=_fmt(v.subtotal))
    elif v.total is not None:
        base = line_sum + (v.tax or Decimal(0))
        if not cfg.close(base, v.total, n + 1, v.currency) and not cfg.close(line_sum, v.total, n, v.currency):
            yield Issue("SUBTOTAL_MISMATCH", "error",
                        f"The line items ({_fmt(line_sum)}){' plus tax' if v.tax is not None else ''} do not add up to "
                        f"the total {_fmt(v.total)}.", "total", expected=_fmt(base), actual=_fmt(v.total))


def rule_tax_rate(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    s, t = v.subtotal, v.tax
    if s is None or t is None or s <= 0:
        return
    rate = t / s
    if t < 0:
        yield Issue("TAX_RATE_UNUSUAL", "warning", f"Tax is negative ({_fmt(t)}).", "tax", actual=_fmt(t))
    elif rate > cfg.max_tax_rate:
        yield Issue("TAX_RATE_UNUSUAL", "warning",
                    f"The implied tax rate is {rate * 100:.1f}%, above the expected maximum of {cfg.max_tax_rate * 100:.0f}%.",
                    "tax", expected=f"<= {cfg.max_tax_rate * 100:.0f}%", actual=f"{rate * 100:.1f}%")


def rule_dates(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    today = cfg.today or date.today()
    d = v.invoice_date
    if d is not None:
        if d > today + timedelta(days=cfg.future_grace_days):
            yield Issue("FUTURE_DATE", "warning", f"The invoice date {d.isoformat()} is in the future.", "invoice_date", actual=d.isoformat())
        if d < today.replace(year=today.year - cfg.old_years):
            yield Issue("OLD_DATE", "info", f"The invoice date {d.isoformat()} is more than {cfg.old_years} years old.", "invoice_date", actual=d.isoformat())
    if d is not None and v.due_date is not None and v.due_date < d:
        yield Issue("DUE_BEFORE_ISSUE", "warning",
                    f"The due date {v.due_date.isoformat()} is before the invoice date {d.isoformat()}.", "due_date",
                    expected=f">= {d.isoformat()}", actual=v.due_date.isoformat())
    for f in ("invoice_date", "due_date"):
        notes = " ".join(v.field_meta.get(f, {}).get("notes") or [])
        if "ambiguous" in notes and getattr(v, f) is not None:
            yield Issue("AMBIGUOUS_DATE", "info",
                        f"{f.replace('_', ' ').capitalize()} {getattr(v, f).isoformat()} has an ambiguous day/month "
                        "order; resolved from the document's locale.", f)


def rule_currency(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    if not v.currency:
        return
    if v.currency not in CURRENCY_CODES:
        yield Issue("UNKNOWN_CURRENCY", "error", f"'{v.currency}' is not a recognised ISO 4217 currency code.", "currency", actual=v.currency)
        return
    meta = v.field_meta.get("currency", {})
    notes = " ".join(meta.get("notes") or [])
    if "inferred" in notes or "shared by several" in notes:
        yield Issue("CURRENCY_INFERRED", "warning",
                    f"Currency {v.currency} was inferred ({notes.strip()}); please confirm.", "currency", actual=v.currency)


def rule_confidence(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    keys = ("invoice_number", "invoice_date", "supplier_name", "total", "subtotal", "tax")
    for f in keys:
        meta = v.field_meta.get(f)
        if not meta or getattr(v, f, None) in (None, ""):
            continue
        if meta.get("source") == "manual":
            continue
        conf = float(meta.get("confidence") or 0)
        if conf < cfg.low_confidence:
            yield Issue("LOW_CONFIDENCE", "warning",
                        f"{f.replace('_', ' ').capitalize()} was extracted with low confidence ({conf:.0%}).", f,
                        actual=str(meta.get("value")))
        notes = " ".join(meta.get("notes") or [])
        if "OCR correction" in notes:
            yield Issue("OCR_CORRECTED", "warning", f"{f.capitalize()}: {notes}", f, actual=str(meta.get("value")))


def rule_quality(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    if v.ocr_confidence is not None and v.ocr_confidence < 70:
        yield Issue("OCR_LOW_QUALITY", "warning",
                    f"Average OCR confidence on these pages is {v.ocr_confidence:.0f}%; please check values against the image.")
    if v.failed_pages:
        yield Issue("PARTIAL_DOCUMENT", "warning", f"{v.failed_pages} page(s) of this record could not be read.")


def rule_pre_flags(v: InvoiceView, cfg: RuleConfig) -> Iterable[Issue]:
    for f in v.pre_flags:
        # a manual correction of the field resolves extraction-time doubts about it
        fld = f.get("field")
        if fld and v.field_meta.get(fld, {}).get("source") == "manual":
            continue
        yield Issue(f["code"], f.get("severity", "warning"), f.get("message", ISSUE_CATALOG.get(f["code"], "")), fld,
                    f.get("expected"), f.get("actual"))


RULES: list[Rule] = [rule_required, rule_amounts, rule_totals, rule_line_items, rule_tax_rate, rule_dates,
                     rule_currency, rule_confidence, rule_quality, rule_pre_flags]


def validate(view: InvoiceView, cfg: RuleConfig | None = None) -> list[Issue]:
    cfg = cfg or RuleConfig()
    issues: list[Issue] = []
    seen: set[tuple[str, str | None, str]] = set()
    for rule in RULES:
        for issue in rule(view, cfg):
            key = (issue.code, issue.field, issue.message)
            if key not in seen:
                seen.add(key)
                issues.append(issue)
    issues.sort(key=lambda i: (SEVERITY_ORDER.get(i.severity, 3), i.code))
    return issues


def needs_review(issues: Iterable[Issue | dict]) -> bool:
    for i in issues:
        sev = i.severity if isinstance(i, Issue) else i.get("severity")
        if sev in ("error", "warning"):
            return True
    return False
