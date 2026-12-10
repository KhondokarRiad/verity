"""Split a multi-page document into individual invoices.

Batch scans and statement packs often contain many invoices in one file (the
brief mentions PDFs of ~1000 pages). Pages are grouped with simple, explainable
signals:

* ``Page 1 of N`` starts a document; ``Page k of N`` (k > 1) continues one
* an invoice number on the page that differs from the current invoice's number
* an invoice title at the top of a page right after a page that closed a totals block

Pages without any signal (continuation pages, blank / failed pages) stay with
the current invoice. Each segment records why it was started.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.pipeline.extract.heuristic import ID_TOKEN, NEGATIVE, TITLE_WORDS
from app.pipeline.extract.normalize import norm_invoice_number
from app.pipeline.layout import PageContent

_INV_LABEL = re.compile(
    r"(?i)(?:invoice|inv\.?|bill|receipt)\s*(?:no\.?|number|num\.?|nr\.?|#|id)(?![a-z])[\s:#.\-–]*"
)
_NEG_INV = [re.compile(p, re.IGNORECASE) for p in NEGATIVE["invoice_number"]]
_PAGE_OF = re.compile(r"(?i)\bpage\s+(\d{1,4})\s*(?:of|/)\s*(\d{1,4})\b")
_TOTALS = re.compile(r"(?i)\b(?:grand\s+total|total\s+(?:due|amount|payable)|amount\s+due|balance\s+due|total)\b")


@dataclass
class PageSignals:
    invoice_number: str | None = None
    page_of: tuple[int, int] | None = None
    title_top: bool = False
    has_totals: bool = False
    empty: bool = False


@dataclass
class DocSegment:
    pages: list[PageContent] = field(default_factory=list)
    reason: str = "start of document"
    invoice_number: str | None = None

    @property
    def page_start(self) -> int:
        return self.pages[0].number

    @property
    def page_end(self) -> int:
        return self.pages[-1].number


def page_signals(page: PageContent) -> PageSignals:
    sig = PageSignals(empty=not page.lines)
    if sig.empty:
        return sig
    for ln in page.lines:
        text = ln.text
        if sig.invoice_number is None:
            m = _INV_LABEL.search(text)
            if m and not any(n.search(text[max(0, m.start() - 12): m.end() + 22]) for n in _NEG_INV):
                rest = text[m.end():]
                t = ID_TOKEN.match(rest)
                if t and any(ch.isdigit() for ch in t.group(1)):
                    sig.invoice_number = t.group(1)
        if sig.page_of is None:
            m = _PAGE_OF.search(text)
            if m:
                sig.page_of = (int(m.group(1)), int(m.group(2)))
    top = [ln for ln in page.lines if ln.y1 <= page.height * 0.3][:12]
    sig.title_top = any(TITLE_WORDS.match(s.text.strip()) for ln in top for s in ln.segments)
    bottom = page.lines[len(page.lines) // 2:]
    sig.has_totals = any(_TOTALS.search(ln.segments[0].text if ln.segments else "") or
                         any(_TOTALS.match(s.text.strip()) for s in ln.segments) for ln in bottom)
    return sig


def segment_document(pages: list[PageContent]) -> list[DocSegment]:
    if not pages:
        return []
    segments: list[DocSegment] = []
    current: DocSegment | None = None
    prev_sig: PageSignals | None = None
    for page in pages:
        sig = page_signals(page)
        reason = None
        if current is None:
            reason = "start of document"
        elif sig.empty or page.source == "failed":
            reason = None
        elif sig.page_of and sig.page_of[0] > 1:
            reason = None  # explicit continuation page
        elif sig.page_of and sig.page_of[0] == 1:
            reason = f"'Page 1 of {sig.page_of[1]}' marker"
        elif sig.invoice_number and current.invoice_number and \
                norm_invoice_number(sig.invoice_number) != norm_invoice_number(current.invoice_number):
            reason = f"new invoice number {sig.invoice_number}"
        elif sig.invoice_number and not current.invoice_number and prev_sig and prev_sig.has_totals:
            reason = f"invoice number {sig.invoice_number} after a closed totals block"
        elif sig.title_top and prev_sig and prev_sig.has_totals and not sig.invoice_number:
            reason = "invoice title after a closed totals block"
        if reason is not None:
            current = DocSegment(pages=[page], reason=reason, invoice_number=sig.invoice_number)
            segments.append(current)
        else:
            assert current is not None
            current.pages.append(page)
            if current.invoice_number is None and sig.invoice_number:
                current.invoice_number = sig.invoice_number
        if not sig.empty:
            prev_sig = sig
    return segments
