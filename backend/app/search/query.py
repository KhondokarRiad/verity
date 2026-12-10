"""Natural-language search query parsing.

"unpaid EUR invoices over 5k from March 2025 that need review" ->
    text="unpaid", currency=EUR, min_total=5000, date 2025-03-01..2025-03-31, status=needs_review

The parsed filters are returned to the UI as chips, so users can see (and remove)
exactly how their query was understood. Nothing is silently guessed.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.pipeline.extract.normalize import CURRENCY_CODES, MONTHS

_CUR_WORDS = {
    "euro": "EUR", "euros": "EUR", "dollar": "USD", "dollars": "USD", "usd": "USD", "pound": "GBP", "pounds": "GBP",
    "sterling": "GBP", "rupee": "INR", "rupees": "INR", "taka": "BDT", "yen": "JPY", "€": "EUR", "£": "GBP", "₹": "INR",
    "৳": "BDT",
}
_STATUS = [
    (r"\b(?:need(?:s|ing)?\s+review|to\s+review|flagged|for\s+review|review\s+queue|unreviewed)\b", "needs_review"),
    (r"\bapproved\b", "approved"),
    (r"\brejected\b", "rejected"),
    (r"\b(?:valid|clean|ok)\b", "valid"),
]
_ISSUES = [
    (r"\bduplicates?\b|\bdouble[\s-]?billed\b", "DUPLICATE_INVOICE"),
    (r"\b(?:total|amount)s?\s+mismatch(?:es)?\b|\bdon'?t\s+add\s+up\b|\bmath\s+errors?\b|\barithmetic\b", "TOTAL_MISMATCH"),
    (r"\bmissing\s+(?:fields?|data|values?)\b", "MISSING_REQUIRED_FIELD"),
    (r"\b(?:cross[\s-]?doc|ledger)\s+mismatch(?:es)?\b|\bdoesn'?t\s+match\s+(?:the\s+)?ledger\b", "CROSS_DOC_MISMATCH"),
    (r"\blow\s+confidence\b|\buncertain\b", "LOW_CONFIDENCE"),
]
_STOP = {"show", "me", "find", "all", "the", "invoices", "invoice", "bills", "bill", "documents", "document", "with",
         "that", "which", "are", "is", "a", "an", "of", "for", "in", "on", "and", "list", "get", "any", "from"}
_NUM = r"[$€£₹৳]?\s?(\d[\d,]*(?:\.\d+)?)\s*(k|m|thousand|million)?"


@dataclass
class ParsedQuery:
    text: str = ""
    min_total: Decimal | None = None
    max_total: Decimal | None = None
    currency: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    status: str | None = None
    issue_code: str | None = None
    record_type: str | None = None
    chips: list[str] = field(default_factory=list)

    def filters(self) -> dict[str, Any]:
        return {k: (str(v) if isinstance(v, (Decimal, date)) else v) for k, v in {
            "min_total": self.min_total, "max_total": self.max_total, "currency": self.currency,
            "date_from": self.date_from, "date_to": self.date_to, "status": self.status,
            "issue_code": self.issue_code, "record_type": self.record_type}.items() if v is not None}


def _amount(num: str, mult: str | None) -> Decimal | None:
    try:
        v = Decimal(num.replace(",", ""))
    except InvalidOperation:
        return None
    if mult:
        v *= Decimal(1000) if mult.lower() in ("k", "thousand") else Decimal(1_000_000)
    return v


def parse_query(q: str, today: date | None = None) -> ParsedQuery:
    today = today or date.today()
    pq = ParsedQuery()
    s = " " + (q or "").strip() + " "

    def cut(m: re.Match[str]) -> None:
        nonlocal s
        s = s[: m.start()] + " " + s[m.end():]

    # --- amounts ---------------------------------------------------------
    m = re.search(rf"(?i)\bbetween\s+{_NUM}\s+(?:and|-|to)\s+{_NUM}", s)
    if m:
        pq.min_total, pq.max_total = _amount(m.group(1), m.group(2)), _amount(m.group(3), m.group(4))
        cut(m)
    for rx, attr in ((rf"(?i)(?:\bover|\babove|\bmore\s+than|\bgreater\s+than|\bat\s+least|>=?)\s*{_NUM}", "min_total"),
                     (rf"(?i)(?:\bunder|\bbelow|\bless\s+than|\bat\s+most|<=?)\s*{_NUM}", "max_total")):
        m = re.search(rx, s)
        if m:
            setattr(pq, attr, _amount(m.group(1), m.group(2)))
            cut(m)
    if pq.min_total is not None:
        pq.chips.append(f"Total ≥ {pq.min_total:,.2f}")
    if pq.max_total is not None:
        pq.chips.append(f"Total ≤ {pq.max_total:,.2f}")

    # --- currency ----------------------------------------------------------
    for m in re.finditer(r"\b([A-Z]{3})\b", s):
        if m.group(1) in CURRENCY_CODES:
            pq.currency = m.group(1)
            cut(m)
            break
    if pq.currency is None:
        for word, code in _CUR_WORDS.items():
            m = re.search(rf"(?i)(?<!\w){re.escape(word)}(?!\w)", s)
            if m:
                pq.currency = code
                cut(m)
                break
    if pq.currency:
        pq.chips.append(f"Currency {pq.currency}")

    # --- dates ------------------------------------------------------------
    mon = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    m = re.search(rf"(?i)\b(?:in\s+|from\s+|during\s+)?{mon}\s+(\d{{4}})\b", s)
    if m:
        month = MONTHS[m.group(1).lower()[:3]] if m.group(1).lower()[:3] in MONTHS else MONTHS[m.group(1).lower()]
        year = int(m.group(2))
        pq.date_from, pq.date_to = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        pq.chips.append(f"Date {pq.date_from:%b %Y}")
        cut(m)
    else:
        m = re.search(r"(?i)\b(before|after|since)\s+(\d{4}-\d{2}-\d{2})\b", s)
        if m:
            d = date.fromisoformat(m.group(2))
            if m.group(1).lower() == "before":
                pq.date_to = d - timedelta(days=1)
                pq.chips.append(f"Date < {d}")
            else:
                pq.date_from = d
                pq.chips.append(f"Date ≥ {d}")
            cut(m)
        else:
            m = re.search(r"(?i)\b(last|this)\s+(month|year|quarter)\b|\blast\s+(\d{1,3})\s+days\b", s)
            if m:
                if m.group(3):
                    pq.date_from, pq.date_to = today - timedelta(days=int(m.group(3))), today
                elif m.group(2).lower() == "month":
                    first = today.replace(day=1)
                    if m.group(1).lower() == "last":
                        end = first - timedelta(days=1)
                        pq.date_from, pq.date_to = end.replace(day=1), end
                    else:
                        pq.date_from, pq.date_to = first, today
                elif m.group(2).lower() == "year":
                    y = today.year - (1 if m.group(1).lower() == "last" else 0)
                    pq.date_from, pq.date_to = date(y, 1, 1), date(y, 12, 31) if m.group(1).lower() == "last" else today
                else:
                    qstart_month = 3 * ((today.month - 1) // 3) + 1
                    start = date(today.year, qstart_month, 1)
                    if m.group(1).lower() == "last":
                        end = start - timedelta(days=1)
                        start = date(end.year, 3 * ((end.month - 1) // 3) + 1, 1)
                        pq.date_from, pq.date_to = start, end
                    else:
                        pq.date_from, pq.date_to = start, today
                pq.chips.append(f"Date {pq.date_from} – {pq.date_to}")
                cut(m)
            else:
                m = re.search(r"(?i)\b(?:in\s+|from\s+|during\s+)?((?:19|20)\d{2})\b(?!\s*[-/])", s)
                if m:
                    y = int(m.group(1))
                    pq.date_from, pq.date_to = date(y, 1, 1), date(y, 12, 31)
                    pq.chips.append(f"Year {y}")
                    cut(m)

    # --- status / issues / type ---------------------------------------------
    for rx, status in _STATUS:
        m = re.search("(?i)" + rx, s)
        if m:
            pq.status = status
            pq.chips.append(f"Status {status.replace('_', ' ')}")
            cut(m)
            break
    for rx, code in _ISSUES:
        m = re.search("(?i)" + rx, s)
        if m:
            pq.issue_code = code
            pq.chips.append(f"Issue {code.replace('_', ' ').lower()}")
            cut(m)
            break
    m = re.search(r"(?i)\bledger\s+(?:entries|entry|rows?)\b|\bledgers?\b", s)
    if m:
        pq.record_type = "ledger_entry"
        pq.chips.append("Ledger entries")
        cut(m)

    words = [w for w in re.findall(r"[\w&'.\-/#]+", s) if w.lower() not in _STOP]
    pq.text = " ".join(words).strip()
    return pq
