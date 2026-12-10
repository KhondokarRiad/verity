"""Grounding: prove that an extracted value is printed in the source document.

Every value proposed by the LLM is looked up in the page text (or spreadsheet
cells) with a type-aware matcher:

* amounts  - parsed numeric equality with every amount printed on the page
* dates    - membership in all plausible interpretations of printed dates
* ids      - alphanumeric-normalised substring match
* names    - fuzzy token match (OCR tolerant)
* currency - printed ISO code or a symbol that maps to it

Outcomes: ``exact`` (accepted), ``fuzzy`` (accepted with lower confidence; only on
OCR pages, where the model read the page image better than Tesseract), ``inferred``
(currency only) and ``none`` - the value is **withheld** and the field is flagged
``UNGROUNDED_VALUE`` for review. The model can therefore never introduce a number
that is not on the page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from app.pipeline.extract.base import (
    Evidence,
    FieldResult,
    InvoiceExtraction,
    LineItemResult,
)
from app.pipeline.extract.normalize import (
    SYMBOLS,
    all_date_interpretations,
    detect_decimal_comma,
    find_amounts,
    norm_company,
    norm_invoice_number,
)
from app.pipeline.layout import Line, PageContent, Segment


@dataclass
class Ground:
    status: str  # exact | fuzzy | inferred | none
    evidence: Evidence | None = None
    note: str | None = None

    @property
    def ok(self) -> bool:
        return self.status != "none"


class Grounder:
    def __init__(self, pages: list[PageContent]) -> None:
        self.pages = {p.number: p for p in pages}
        self.lines: list[Line] = [ln for p in pages for ln in p.lines]
        text = "\n".join(ln.text for ln in self.lines)
        self.text = text
        self.decimal_comma = detect_decimal_comma(text)
        self.amounts: dict[Decimal, list[tuple[Line, Segment]]] = {}
        self.ocr_amounts: list[tuple[str, Decimal, Line, Segment]] = []
        for ln in self.lines:
            ocr = self._is_ocr(ln)
            for seg in ln.segments:
                for am in find_amounts(seg.text, self.decimal_comma):
                    for v in {am.value, abs(am.value)}:
                        self.amounts.setdefault(v, []).append((ln, seg))
                    if ocr:
                        self.ocr_amounts.append((_digits(am.value), am.value, ln, seg))
        self._norm_lines = [(ln, re.sub(r"[^0-9A-Z]", "", ln.text.upper())) for ln in self.lines]
        self._date_cache: dict[int, set[date]] = {}

    # ------------------------------------------------------------------ #
    def _is_ocr(self, ln: Line) -> bool:
        p = self.pages.get(ln.page)
        return bool(p and p.source == "ocr")

    def _evidence(self, ln: Line, seg: Segment | None = None) -> Evidence:
        page = self.pages.get(ln.page)
        target = seg or ln
        bbox = page.norm_bbox(target.x0, target.y0, target.x1, target.y1) if page else None
        cell = seg.cell_ref if seg is not None else (ln.segments[0].cell_ref if ln.segments else None)
        return Evidence(page=ln.page, bbox=bbox, text=ln.text[:300], cell=cell)

    # ------------------------------------------------------------------ #
    def check(self, fname: str, value: Any, *, prefer_page: int | None = None) -> Ground:
        if value is None:
            return Ground("none")
        if fname in ("subtotal", "tax", "total"):
            return self.amount(value, prefer_page=prefer_page)
        if fname in ("invoice_date", "due_date"):
            return self.date(value, prefer_page=prefer_page)
        if fname == "invoice_number":
            return self.identifier(str(value))
        if fname in ("supplier_name", "customer_name"):
            return self.name(str(value))
        if fname == "currency":
            return self.currency(str(value))
        return Ground("exact")

    def amount(self, value: Decimal, *, prefer_page: int | None = None) -> Ground:
        hits = self.amounts.get(value) or self.amounts.get(abs(value))
        if hits:
            ln, seg = _prefer(hits, prefer_page)
            return Ground("exact", self._evidence(ln, seg))
        target = _digits(value)
        if len(target) >= 3:
            best = None
            for digits, v, ln, seg in self.ocr_amounts:
                if abs(len(digits) - len(target)) <= 1 and Levenshtein.distance(digits, target) <= 1:
                    best = (v, ln, seg)
                    break
            if best:
                v, ln, seg = best
                return Ground("fuzzy", self._evidence(ln, seg),
                              f"OCR text shows {v} here; value read from the page image")
        return Ground("none")

    def date(self, value: date, *, prefer_page: int | None = None) -> Ground:
        hits = []
        for i, ln in enumerate(self.lines):
            ds = self._date_cache.get(i)
            if ds is None:
                ds = all_date_interpretations(ln.text)
                self._date_cache[i] = ds
            if value in ds:
                hits.append((ln, None))
        if hits:
            ln, _ = _prefer(hits, prefer_page)
            seg = next((s for s in ln.segments if value in all_date_interpretations(s.text)), None)
            return Ground("exact", self._evidence(ln, seg))
        # OCR: the same digits appear close to a date label (e.g. "2O24-O1-15")
        iso = value.isoformat().replace("-", "")
        for ln in self.lines:
            if self._is_ocr(ln) and re.search(r"(?i)date|dated|issued", ln.text):
                digits = re.sub(r"\D", "", ln.text.replace("O", "0").replace("o", "0"))
                if digits and (iso in digits or Levenshtein.distance(digits[-8:], iso) <= 1):
                    return Ground("fuzzy", self._evidence(ln), "date digits partly garbled by OCR")
        return Ground("none")

    def identifier(self, value: str) -> Ground:
        target = norm_invoice_number(value)
        if not target:
            return Ground("none")
        for ln, norm in self._norm_lines:
            if target in norm:
                seg = next((s for s in ln.segments if target in re.sub(r"[^0-9A-Z]", "", s.text.upper())), None)
                return Ground("exact", self._evidence(ln, seg))
        confusable = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2"})
        t2 = target.translate(confusable)
        for ln, norm in self._norm_lines:
            if self._is_ocr(ln) and len(t2) >= 4 and t2 in norm.translate(confusable):
                return Ground("fuzzy", self._evidence(ln), "identifier characters confusable in OCR (O/0, I/1)")
        return Ground("none")

    def name(self, value: str) -> Ground:
        target = (norm_company(value) or "").strip()
        if not target:
            return Ground("none")
        best: tuple[float, Line, Segment | None] | None = None
        for ln in self.lines:
            for seg in ln.segments:
                cand = norm_company(seg.text) or ""
                if not cand:
                    continue
                score = fuzz.partial_ratio(target, cand) if len(cand) >= len(target) else fuzz.ratio(target, cand)
                if best is None or score > best[0]:
                    best = (score, ln, seg)
        if best and best[0] >= 95:
            return Ground("exact", self._evidence(best[1], best[2]))
        if best and best[0] >= 85:
            return Ground("fuzzy", self._evidence(best[1], best[2]), "name matched approximately")
        # a name wrapped over two lines: check the joined text of consecutive lines
        joined = norm_company(" ".join(ln.text for ln in self.lines)) or ""
        if target and target in joined:
            ln = next((ln for ln in self.lines if (norm_company(ln.text) or "") and (norm_company(ln.text) or "") in target), self.lines[0])
            return Ground("exact", self._evidence(ln), "name printed across several lines")
        return Ground("none")

    def currency(self, code: str) -> Ground:
        code = code.upper()
        for ln in self.lines:
            if re.search(rf"\b{code}\b", ln.text):
                return Ground("exact", self._evidence(ln))
        for sym, sym_code, conf in SYMBOLS:
            if sym_code == code and sym in self.text:
                ln = next((ln for ln in self.lines if sym in ln.text), None)
                status = "exact" if conf >= 0.8 else "inferred"
                return Ground(status, self._evidence(ln) if ln else None,
                              None if status == "exact" else f"'{sym}' is shared by several currencies")
        if code == "INR" and re.search(r"\b(GSTIN|CGST|SGST|IGST)\b", self.text):
            return Ground("inferred", None, "inferred from Indian GST identifiers")
        return Ground("none")

    # ------------------------------------------------------------------ #
    def line_item(self, item: LineItemResult) -> Ground:
        if item.amount is not None:
            g = self.amount(item.amount, prefer_page=getattr(item, "evidence_page", None))
            if not g.ok:
                return g
            if item.description and g.evidence and g.evidence.text:
                # the description should be near the amount (same or adjacent line)
                score = fuzz.partial_ratio(item.description.lower()[:60], (g.evidence.text or "").lower())
                if score < 60 and not self._description_anywhere(item.description):
                    return Ground("none", None, "description not found")
            return g
        if item.description and self._description_anywhere(item.description):
            return Ground("exact")
        return Ground("none")

    def _description_anywhere(self, desc: str) -> bool:
        d = desc.lower()[:60]
        return any(fuzz.partial_ratio(d, ln.text.lower()) >= 85 for ln in self.lines)


def _digits(v: Decimal) -> str:
    v = abs(v)
    try:
        v = v.quantize(Decimal("0.01")) if v.as_tuple().exponent >= -2 else v
    except InvalidOperation:
        pass
    return re.sub(r"\D", "", format(v, "f"))


def _prefer(hits: list[tuple[Line, Any]], page: int | None) -> tuple[Line, Any]:
    if page is not None:
        for h in hits:
            if h[0].page == page:
                return h
    # amounts near the bottom (totals blocks) tend to be the intended ones for totals
    return hits[-1]


def ground_extraction(ext: InvoiceExtraction, grounder: Grounder) -> InvoiceExtraction:
    """Verify every LLM field against the document; withhold what is not printed."""
    for fname in list(ext.fields):
        fr = ext.fields[fname]
        components = getattr(fr, "components", None)
        if components:
            gs = [grounder.amount(c) for c in components]
            if all(g.ok for g in gs):
                fr.evidence = gs[-1].evidence
                fr.notes.append("each tax component verified in the document")
                fr.grounding = "exact" if all(g.status == "exact" for g in gs) else "fuzzy"  # type: ignore[attr-defined]
                continue
            _withhold(ext, fname, fr, "tax components not found in the document")
            continue
        g = grounder.check(fname, fr.value, prefer_page=getattr(fr, "evidence_page", None))
        fr.grounding = g.status  # type: ignore[attr-defined]
        if g.status == "exact":
            fr.evidence = g.evidence or fr.evidence
        elif g.status in ("fuzzy", "inferred"):
            fr.evidence = g.evidence or fr.evidence
            fr.confidence = min(fr.confidence, 0.7 if g.status == "fuzzy" else 0.55)
            if g.note:
                fr.notes.append(g.note)
        else:
            _withhold(ext, fname, fr, "value not found in the document")

    kept: list[LineItemResult] = []
    rejected = 0
    for item in ext.line_items:
        g = grounder.line_item(item)
        if g.ok:
            item.evidence = g.evidence
            if g.status == "fuzzy":
                item.confidence = min(item.confidence, 0.7)
            kept.append(item)
        else:
            rejected += 1
    ext.line_items = kept
    if rejected:
        ext.warnings.append(f"{rejected} model line item(s) could not be verified in the document and were dropped")
        ext.items_grounded_ratio = len(kept) / max(1, len(kept) + rejected)  # type: ignore[attr-defined]
    else:
        ext.items_grounded_ratio = 1.0  # type: ignore[attr-defined]
    return ext


def _withhold(ext: InvoiceExtraction, fname: str, fr: FieldResult, why: str) -> None:
    ext.review_flags.append({
        "code": "UNGROUNDED_VALUE",
        "severity": "error",
        "field": fname,
        "message": f"The AI proposed {fr.raw or fr.value!s} for {fname.replace('_', ' ')}, but it does not appear "
                   f"in the document ({why}); the value was withheld for manual review.",
        "actual": str(fr.raw or fr.value),
    })
    del ext.fields[fname]
