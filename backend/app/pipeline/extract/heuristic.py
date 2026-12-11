"""Deterministic, layout-aware invoice extractor (no network, no LLM).

How it works
------------
1. **Label search** - every visual segment is scanned for field labels
   ("Invoice No", "Bill To", "Subtotal", "VAT 20%", ...), with negative labels
   to avoid look-alikes ("Tax ID", "PO Number", "Total Qty").
2. **Value association** - the value is taken from the same segment (inline),
   the segment to the right, or the segment below (vertical forms), in that
   order of preference. Table header rows never donate "below" values.
3. **Typed parsing** - amounts / dates / identifiers / party names are parsed
   with the locale-aware normalisers and rejected when they do not parse.
4. **Scoring** - confidence = label strength x position quality x OCR quality.
5. **Consistency resolution** - when several candidates exist, arithmetic
   (subtotal + tax = total, sum(lines) = subtotal) picks between them. It is
   only used to *choose* among values printed in the document, never to
   compute a value that is not there.
6. **Line items** - column-aligned table parsing from a detected header row,
   multi-line descriptions, multi-page continuation and totals-row stop rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from statistics import median

from rapidfuzz import fuzz

from app.pipeline.extract.base import (
    Evidence,
    FieldResult,
    InvoiceExtraction,
    LineItemResult,
)
from app.pipeline.extract.normalize import (
    clean_party_name,
    detect_currency,
    detect_decimal_comma,
    find_amounts,
    find_dates,
    infer_dayfirst,
    norm_space,
)
from app.pipeline.layout import Line, PageContent, Segment

# --------------------------------------------------------------------------- #
# Label dictionaries: (regex, strength)
# --------------------------------------------------------------------------- #
_SEP = r"[\s:#.\-–]*"

LABELS: dict[str, list[tuple[str, float]]] = {
    "invoice_number": [
        (r"invoice\s*(?:no\.?|number|num(?:ber)?\.?|nr\.?|#|id|ref(?:erence)?\.?)(?![a-z])", 1.0),
        (r"inv\.?\s*(?:no\.?|#|number|num\.?)(?![a-z])", 0.95),
        (r"bill\s*(?:no\.?|number|#)(?![a-z])", 0.85),
        (r"receipt\s*(?:no\.?|number|#)(?![a-z])", 0.85),
        (r"(?:billing|document)\s+(?:no\.?|number|#|reference)(?![a-z])", 0.75),
        (r"(?<![a-z])invoice(?![a-z])", 0.6),
    ],
    "invoice_date": [
        (r"(?:invoice|bill|billing)\s+date(?![a-z])", 1.0),
        (r"date\s+of\s+(?:invoice|issue)(?![a-z])", 1.0),
        (r"(?:issue|issued|issuance)\s*(?:date|on)?(?![a-z])", 0.9),
        (r"tax\s+point(?:\s+date)?(?![a-z])", 0.8),
        (r"(?<![a-z])dated(?![a-z])", 0.75),
        (r"(?<![a-z])date(?![a-z])", 0.7),
    ],
    "due_date": [
        (r"(?:payment\s+)?due\s*(?:date|on|by)?(?![a-z])", 0.95),
        (r"pay(?:able)?\s+by(?![a-z])", 0.85),
    ],
    "subtotal": [
        (r"sub[\s\-]?total(?![a-z])", 1.0),
        (r"(?:total\s+)?(?:amount\s+)?(?:before|excl\.?|excluding|net\s+of)\s+(?:tax|vat|gst)(?![a-z])", 0.95),
        (r"net\s+(?:amount|total|value)(?![a-z])", 0.9),
        (r"total\s+net(?![a-z])", 0.9),
        (r"taxable\s+(?:amount|value)(?![a-z])", 0.85),
        (r"charges\s+before\s+(?:tax|vat)(?![a-z])", 0.85),
    ],
    "tax": [
        (r"total\s+(?:tax|vat|gst)(?:\s+amount)?(?![a-z])", 1.0),
        (r"(?:tax|vat|gst)\s+(?:amount|total)(?![a-z])", 1.0),
        (r"sales\s+tax(?![a-z])", 0.95),
        (r"(?<![a-z])(?:vat|gst|hst|igst|cgst|sgst|utgst)(?![a-z])", 0.9),
        (r"(?<![a-z])tax(?:es)?(?![a-z])", 0.85),
    ],
    "total": [
        (r"grand\s+total(?![a-z])", 1.0),
        (r"(?:invoice|bill)\s+total(?![a-z])", 1.0),
        (r"total\s+(?:amount\s+)?(?:due|payable)(?![a-z])", 0.95),
        (r"total\s+amount(?![a-z])", 0.95),
        (r"total\s+(?:incl\.?|including|inc\.?)\s+(?:tax|vat|gst)(?![a-z])", 0.95),
        (r"(?:gross\s+(?:amount|total))(?![a-z])", 0.9),
        (r"(?<![a-z])total(?![a-z])", 0.85),
        (r"amount\s+(?:due|payable)(?![a-z])", 0.85),
        (r"balance\s+due(?![a-z])", 0.75),
    ],
    "customer_name": [
        (r"bill(?:ed)?\s+to(?![a-z])", 1.0),
        (r"invoice(?:d)?\s+to(?![a-z])", 1.0),
        (r"sold\s+to(?![a-z])", 0.95),
        (r"(?:customer|client|buyer)(?:\s+name)?(?![a-z])", 0.9),
        (r"(?:recipient|purchaser)(?![a-z])", 0.85),
        (r"ship(?:ped)?\s+to(?![a-z])", 0.6),
        (r"^to(?![a-z])", 0.7),
    ],
    "supplier_name": [
        (r"bill(?:ed)?\s+from(?![a-z])", 1.0),
        (r"(?:supplier|vendor|seller)(?:\s+name)?(?![a-z])", 0.95),
        (r"(?:sold|issued|provided)\s+by(?![a-z])", 0.9),
        (r"(?:remit|pay)\s+to(?![a-z])", 0.75),
        (r"payee(?![a-z])", 0.75),
        (r"^from(?![a-z])", 0.85),
    ],
}

NEGATIVE: dict[str, list[str]] = {
    "invoice_number": [r"purchase\s+order", r"\bp\.?o\.?\b", r"order\s+(?:no|number|#)", r"customer\s+(?:no|id|number)",
                       r"account", r"vat\s+(?:no|reg)", r"tax\s+(?:id|no)", r"invoice\s+(?:date|total|amount|to|period)"],
    "invoice_date": [r"due", r"deliver", r"order\s+date", r"ship", r"period", r"payment\s+date", r"valid", r"expir",
                     r"print", r"service\s+date", r"start", r"end\s+date", r"\bpo\b"],
    "due_date": [r"overdue", r"amount\s+due", r"balance\s+due", r"total\s+due", r"due\s+amount"],
    "subtotal": [],
    "tax": [r"tax\s*(?:id|no\.?|number|reg|registration|code|exempt)", r"(?:vat|gst)\s*(?:no\.?|number|reg|registration|id)",
            r"gstin", r"before\s+tax", r"excl", r"incl", r"pre-?tax", r"tax\s+invoice", r"tax\s+rate\s*$", r"net\s+of"],
    "total": [r"sub[\s\-]?total", r"total\s+(?:before|excl|excluding|net|tax|vat|gst|qty|quantity|items?|hours|units|discount|weight|pages)",
              r"net\s+total", r"total\s+paid", r"amount\s+paid", r"(?:tax|vat|gst)\s+total"],
    "customer_name": [r"customer\s+(?:no|id|number|account|ref)", r"client\s+(?:no|id|number|ref)", r"ship\s+(?:date|via|method)"],
    "supplier_name": [r"vendor\s+(?:no|id|number)", r"supplier\s+(?:no|id|number)", r"from\s*:\s*\d"],
}

FIELD_KIND = {
    "invoice_number": "id", "invoice_date": "date", "due_date": "date", "subtotal": "amount",
    "tax": "amount", "total": "amount", "customer_name": "party", "supplier_name": "party",
}

_COMPILED = {f: [(re.compile(p, re.IGNORECASE), s) for p, s in pats] for f, pats in LABELS.items()}
_NEG = {f: [re.compile(p, re.IGNORECASE) for p in pats] for f, pats in NEGATIVE.items()}
_ALL_LABELS = [rx for pats in _COMPILED.values() for rx, _ in pats]

TITLE_WORDS = re.compile(r"^(?:tax\s+)?(?:invoice|receipt|bill|statement|credit\s+note|debit\s+note|quotation|proforma(?:\s+invoice)?|sales\s+receipt|statement\s+of\s+charges)\b", re.IGNORECASE)
COMPANY_SUFFIX = re.compile(
    r"\b(?:inc|llc|l\.l\.c|ltd|limited|gmbh|corp|corporation|co|company|plc|pvt|pte|pty|s\.?a|b\.?v|n\.?v|ag|sarl|srl|"
    r"group|holdings|enterprises?|industries|solutions|services|technologies|tech|trading|consulting|studios?|partners|"
    r"associates|labs?|systems|supplies|logistics|traders|agency|works|media|foods|ventures|international)\b\.?",
    re.IGNORECASE,
)
NON_NAME = re.compile(
    r"@|https?://|www\.|\b(?:tel|phone|fax|mobile|email|e-mail|vat|tax\s*id|gstin|iban|swift|bic|reg\.?\s*no|"
    r"account|a/c|page\s+\d|street|st\.|road|rd\.|avenue|ave\.|suite|floor|p\.?o\.?\s*box|zip|postcode)\b",
    re.IGNORECASE,
)
ID_TOKEN = re.compile(r"^[\s:#.\-–]*(?:no\.?|number|#)?[\s:#.\-–]*([A-Z0-9][A-Z0-9\-/_.]{0,30}[A-Z0-9]|\d)", re.IGNORECASE)

# --- line-item table header keywords --------------------------------------
COLUMN_KEYWORDS: list[tuple[str, str]] = [
    ("description", r"item\s+description|description\s+of\s+(?:goods|services)|description|particulars|details|product|services?|items?|article"),
    ("unit_price", r"unit\s+price|price\s*/\s*unit|unit\s+cost|unit\s+rate|hourly\s+rate|u\.\s*price|rate|price|cost|each"),
    ("quantity", r"quantity|qty\.?|hours|hrs\.?|units|pcs|no\.\s+of\s+units"),
    ("amount", r"line\s+total|ext(?:ended)?\.?\s+price|net\s+amount|amount|total|value|sum"),
    ("ignore", r"hsn(?:/sac)?|sku|code|tax\s*%|vat\s*%|gst\s*%|disc(?:ount)?\.?|uom|s\.?\s*no\.?|sl\.?\s*no\.?|#"),
]
def _ocr_tolerant(rx: str) -> str:
    """Let header keywords survive common OCR confusions (ltem, Qtv, Am0unt, Descrlption)."""
    out, esc, in_class = [], False, False
    for ch in rx:
        if esc:
            out.append(ch); esc = False; continue
        if ch == "\\":
            out.append(ch); esc = True; continue
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        if not in_class and ch in "il":
            out.append("[il1|!]")
        elif not in_class and ch == "o":
            out.append("[o0]")
        elif not in_class and ch == "y":
            out.append("[yv]")
        else:
            out.append(ch)
    return "".join(out)


_COLUMN_RX = [(kind, re.compile(r"^(?:" + _ocr_tolerant(rx) + r")$", re.IGNORECASE)) for kind, rx in COLUMN_KEYWORDS]
STOP_ROW = re.compile(
    r"\b(?:sub[\s\-]?total|total|tax|vat|gst|cgst|sgst|igst|amount\s+due|balance|notes?|terms|payment|thank\s+you|bank|"
    r"remarks|discount|shipping|freight|in\s+words)\b", re.IGNORECASE,
)
# rows that always end a line-item table, whatever numbers they contain
STRONG_STOP = re.compile(
    r"^(?:sub[\s\-]?total|grand\s+total|total(?:\s+(?:due|amount|payable|incl|\())?|amount\s+(?:due|payable)|balance\s+due|"
    r"net\s+amount|taxable\s+(?:value|amount)|total\s+tax|thank\s+you|notes?\s*:|terms\s*(?:&|and|:)|"
    r"payment\s+(?:terms|details|instructions|information)|bank\s+(?:details|account|transfer)|(?:amount|total)\s+in\s+words)",
    re.IGNORECASE,
)
# words that may follow a weak stop keyword on a genuine totals row ("Shipping & handling", "VAT @ 20%")
_TOTALS_FILLER = re.compile(
    r"[\d.,%()@:\-–/&+*$€£¥₹]|\b(?:and|on|of|at|rate|amount|charges?|handling|fees?|total|due|in|words|incl|excl|"
    r"tax|vat|gst|cgst|sgst|igst|cost|costs|delivery|postage)\b", re.IGNORECASE,
)
LEGAL_START = re.compile(r"^(?:&\s*)?(?:co\.?|company|gmbh|kgaa|kg|ag|ltd\.?|limited|llc|l\.l\.c\.?|inc\.?|plc|corp\.?|"
                         r"s\.?a\.?|b\.?v\.?|n\.?v\.?|pvt\.?|pte\.?|pty\.?)(?![a-z])", re.IGNORECASE)
ADDRESS_LIKE = re.compile(r"\b(?:flat|apt|apartment|unit|studio|suite|building|block|house|floor|room)\s+\d|\d.*,|,.*\d", re.IGNORECASE)


def _identifier_like(text: str) -> bool:
    """Document numbers and codes ("INV-27800", "SI 22067", "2025/0519") rather than names."""
    alnum = [c for c in text if c.isalnum()]
    digits = sum(c.isdigit() for c in alnum)
    return bool(alnum) and (digits / len(alnum) >= 0.4 or bool(re.fullmatch(r"[A-Z]{1,6}[\s#:/-]*\d[\d\s/-]*", text.strip())))


@dataclass
class Candidate:
    field: str
    value: object
    score: float
    line: Line
    segment: Segment
    raw: str
    order: int  # global reading order (used for tie-breaks)
    label_strength: float
    notes: tuple[str, ...] = ()


@dataclass
class Column:
    kind: str
    x0: float
    x1: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


class HeuristicExtractor:
    name = "heuristic"

    def extract(self, pages: list[PageContent]) -> InvoiceExtraction:
        lines = [ln for p in pages for ln in p.lines]
        self.pages = {p.number: p for p in pages}
        text = "\n".join(ln.text for ln in lines)
        self.decimal_comma = detect_decimal_comma(text)
        cur = detect_currency(text)
        self.dayfirst = infer_dayfirst(text, cur.code if cur else None)
        self.lines = lines
        self.header_lines: set[int] = set()

        result = InvoiceExtraction(method=self.name)
        if pages:
            result.page_start, result.page_end = pages[0].number, pages[-1].number
        result.line_items, self.header_lines = self._line_items(pages)

        cands = self._collect_candidates(lines)
        chosen = self._choose(cands, result.line_items)
        for fname, cand in chosen.items():
            result.fields[fname] = self._to_field(cand)

        # parties: label-based first, then layout heuristics for the supplier
        for party in ("customer_name", "supplier_name"):
            if party not in result.fields:
                fr = self._party_from_labels(party, lines)
                if fr:
                    result.fields[party] = fr
        if "supplier_name" not in result.fields:
            fr = self._supplier_from_layout(pages, result.fields.get("customer_name"))
            if fr:
                result.fields["supplier_name"] = fr

        if cur:
            notes = [f"inferred from symbol '{cur.evidence}'"] if cur.inferred else []
            ev = self._find_evidence(cur.evidence)
            result.fields["currency"] = FieldResult(cur.code, cur.confidence, self.name, ev, cur.evidence, notes)

        if "invoice_date" not in result.fields:
            fr = self._unlabeled_date(pages)
            if fr:
                result.fields["invoice_date"] = fr
        result.document_type = self._document_type(text)
        return result

    # ------------------------------------------------------------------ #
    # candidates
    # ------------------------------------------------------------------ #
    def _collect_candidates(self, lines: list[Line]) -> list[Candidate]:
        cands: list[Candidate] = []
        order = 0
        for li, line in enumerate(lines):
            is_header = id(line) in self.header_lines
            for si, seg in enumerate(line.segments):
                seg_text = seg.text
                for fname, patterns in _COMPILED.items():
                    if FIELD_KIND[fname] == "party":
                        continue  # parties are handled by dedicated block logic
                    for rx, strength in patterns:
                        for m in rx.finditer(seg_text):
                            context = seg_text[max(0, m.start() - 12): m.end() + 22]
                            if any(n.search(context) for n in _NEG[fname]):
                                continue
                            rest = seg_text[m.end():]
                            # cut the inline value at the next label in the same segment
                            nxt = _next_label_pos(rest)
                            inline = rest[:nxt] if nxt is not None else rest
                            options: list[tuple[str, Segment, Line, float]] = []
                            if inline.strip(" :#.-–\t"):
                                options.append((inline, seg, line, 1.0))
                                if FIELD_KIND[fname] == "date" and si + 1 < len(line.segments):
                                    # OCR split one token over two segments ("Janu" | "ary 5, 2027")
                                    nxt_txt = line.segments[si + 1].text
                                    options.append((inline.rstrip() + nxt_txt.lstrip(), seg, line, 0.9))
                            if si + 1 < len(line.segments):
                                nseg = line.segments[si + 1]
                                if not _starts_with_label(nseg.text):
                                    options.append((nseg.text, nseg, line, 0.92))
                            if not is_header and not inline.strip(" :#.-–\t"):
                                below = _segment_below(lines, li, seg)
                                if below is not None:
                                    bline, bseg = below
                                    options.append((bseg.text, bseg, bline, 0.8))
                                if FIELD_KIND[fname] == "amount" and li + 1 < len(lines):
                                    # value wrapped onto the next row, right of the label
                                    nl = lines[li + 1]
                                    if nl.page == line.page and nl.y0 - line.y1 < (line.y1 - line.y0) * 1.5:
                                        for s2 in nl.segments:
                                            if s2.x0 > seg.x1 and not _starts_with_label(s2.text):
                                                options.append((s2.text, s2, nl, 0.72))
                            for value_text, vseg, vline, pos_q in options:
                                parsed = self._parse(fname, value_text)
                                if parsed is None:
                                    continue
                                value, raw, notes = parsed
                                ocr_q = 0.5 + 0.5 * min(vseg.conf, 100.0) / 100.0
                                score = strength * pos_q * ocr_q
                                if fname in ("subtotal", "tax", "total") and is_header:
                                    score *= 0.3
                                cands.append(Candidate(fname, value, score, vline, vseg, raw, order,
                                                       strength, tuple(notes)))
                                break  # first parseable option for this label wins
                            order += 1
        return cands

    def _parse(self, fname: str, text: str) -> tuple[object, str, list[str]] | None:
        kind = FIELD_KIND[fname]
        text = text.strip()
        if not text:
            return None
        if kind == "amount":
            amounts = [a for a in find_amounts(text, self.decimal_comma)]
            if not amounts:
                return None
            # prefer values with decimals / currency markers; take the last one on the segment
            best = [a for a in amounts if a.decimals or a.currency_hint] or amounts
            a = best[-1]
            return a.value, a.raw, []
        if kind == "date":
            ds = find_dates(text, self.dayfirst)
            if not ds:
                return None
            d = ds[0]
            notes = ["day/month order ambiguous; resolved from document context"] if d.ambiguous else []
            return d.value, d.raw, notes
        if kind == "id":
            m = ID_TOKEN.match(text)
            if not m:
                return None
            token = m.group(1).rstrip(".-/_")
            if not any(ch.isdigit() for ch in token) or len(token) < 2:
                return None
            if find_dates(token) or re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d{2}", token):
                return None
            return token, token, []
        return None

    def _choose(self, cands: list[Candidate], items: list[LineItemResult]) -> dict[str, Candidate]:
        by_field: dict[str, list[Candidate]] = {}
        for c in cands:
            by_field.setdefault(c.field, []).append(c)
        chosen: dict[str, Candidate] = {}
        for fname, cs in by_field.items():
            if fname in ("total", "subtotal", "tax"):
                continue
            # header fields: strongest score, earliest occurrence on ties
            chosen[fname] = max(cs, key=lambda c: (round(c.score, 3), -c.order))

        # --- amounts: consistency-aware choice among printed candidates ---
        line_sum = sum((i.amount for i in items if i.amount is not None), Decimal(0)) if items else None
        subs = self._with_ocr_alternatives(_dedupe(by_field.get("subtotal", [])))
        taxes = _dedupe(by_field.get("tax", []))
        totals = self._with_ocr_alternatives(_dedupe(by_field.get("total", [])))
        tax_cand = self._choose_tax(taxes)

        best_combo: tuple[float, Candidate | None, Candidate | None, Candidate | None] | None = None
        for s in subs or [None]:
            for t in totals or [None]:
                sc = (s.score if s else 0) + (t.score if t else 0) + (tax_cand.score if tax_cand else 0)
                if t is not None:
                    # later "total" lines are usually the final amount
                    sc += 0.02 * (t.order / max(1, len(self.lines)))
                if s and t and tax_cand and _close(s.value + tax_cand.value, t.value):
                    sc += 1.0
                elif self._tax_from_difference(s, tax_cand, t) is not None:
                    sc += 0.8  # the tax's visible digits confirm total - subtotal (leading digits lost)
                elif s and t and not tax_cand and _close(s.value, t.value):
                    sc += 0.4
                if s and line_sum is not None and _close(line_sum, s.value):
                    sc += 0.6
                if t and line_sum is not None and not s and tax_cand and _close(line_sum + tax_cand.value, t.value):
                    sc += 0.6
                if s and t and s.value > t.value and t.value >= 0:
                    sc -= 0.8  # a subtotal cannot exceed the invoice total
                if best_combo is None or sc > best_combo[0]:
                    best_combo = (sc, s, tax_cand, t)
        if best_combo:
            _, s, tx, t = best_combo
            tx = self._complete_tax(s, tx, t)
            if s:
                chosen["subtotal"] = s
            if tx:
                chosen["tax"] = tx
            if t:
                chosen["total"] = t
        return chosen

    def _with_ocr_alternatives(self, cands: list[Candidate]) -> list[Candidate]:
        """Two common OCR misreads of amounts get repaired alternatives:

        * a currency symbol read as a digit ("₹1,34,937.94" -> "21,34,937.94"): the value
          without that leading character;
        * separators broken apart by a poor scan ("£22, 144, 72." or "6.    185,15"), which
          leaves only a fragment ("22", "6") as the parsed value: the whole amount.

        Alternatives are weaker than what was read. They win only when the other amounts on
        the page support them (subtotal + tax = total, the line items, or a subtotal that
        would otherwise exceed the total), and the note raises OCR_CORRECTED for review."""
        out = list(cands)
        for c in cands:
            page = self.pages.get(c.line.page)
            if page is None or page.source != "ocr":
                continue
            for value, run in _spaced_amounts(_tail_text(c)):
                if value != c.value and value > 0:
                    out.append(Candidate(c.field, value, c.score * 0.55, c.line, c.segment, run, c.order,
                                         c.label_strength,
                                         c.notes + (f"OCR correction: '{run}' read as one amount whose "
                                                    "separators the scan broke apart",)))
            raw = c.raw.strip()
            if len(raw) < 5 or raw[0] not in "23456789%SsFfXxZzR":
                continue
            alt = find_amounts(raw[1:], self.decimal_comma)
            if not alt or alt[0].start != 0 or alt[0].value == c.value or alt[0].value <= 0:
                continue
            out.append(Candidate(c.field, alt[0].value, c.score * 0.55, c.line, c.segment, c.raw, c.order,
                                 c.label_strength,
                                 c.notes + (f"OCR correction: leading '{raw[0]}' read as a currency symbol "
                                            "(confirmed by subtotal + tax = total)",)))
        return out

    def _tax_from_difference(self, s: Candidate | None, tx: Candidate | None, t: Candidate | None) -> Decimal | None:
        """A poor scan can lose the leading digits of the tax ("a 690. 79" for 3,690.79). When
        total - subtotal ends in exactly the digits that are visible (at least four of them),
        that difference is the tax. Returns it, or None when the evidence is not there."""
        if not (s and tx and t) or _close(s.value + tx.value, t.value):
            return None
        page = self.pages.get(tx.line.page)
        if page is None or page.source != "ocr":
            return None
        diff = t.value - s.value
        if diff <= 0:
            return None
        runs = _AMOUNT_RUN.findall(_tail_text(tx))
        seen = "".join(ch for ch in (runs[-1] if runs else "") if ch.isdigit())
        want = format(diff.quantize(Decimal("0.01")), "f").replace(".", "")
        if len(seen) < 4 or len(want) <= len(seen) or not want.endswith(seen):
            return None
        return diff

    def _complete_tax(self, s: Candidate | None, tx: Candidate | None, t: Candidate | None) -> Candidate | None:
        """Replace a tax that lost its leading digits (see _tax_from_difference); the note
        raises OCR_CORRECTED so a person confirms it."""
        diff = self._tax_from_difference(s, tx, t)
        if diff is None or tx is None:
            return tx
        return Candidate("tax", diff, tx.score * 0.55, tx.line, tx.segment, tx.raw, tx.order, tx.label_strength,
                         tx.notes + (f"OCR correction: leading digits of the tax were lost; total - subtotal = "
                                     f"{diff} ends in the printed digits",))

    def _choose_tax(self, taxes: list[Candidate]) -> Candidate | None:
        if not taxes:
            return None
        strong = [c for c in taxes if c.label_strength >= 1.0]
        if strong:
            return max(strong, key=lambda c: (c.score, c.order))
        # several component lines (CGST + SGST, VAT 5% + VAT 20%) with no total line
        distinct_lines = {id(c.line): c for c in taxes}
        comps = list(distinct_lines.values())
        if len(comps) >= 2 and all(c.value >= 0 for c in comps):
            labels = {c.line.text.split()[0].lower() for c in comps}
            if len(labels) >= 2 or len(comps) == 2:
                total = sum((c.value for c in comps), Decimal(0))
                base = max(comps, key=lambda c: c.score)
                return Candidate("tax", total, min(c.score for c in comps) * 0.85, base.line, base.segment,
                                 " + ".join(c.raw for c in comps), base.order, base.label_strength,
                                 (f"sum of {len(comps)} tax lines",))
        return max(taxes, key=lambda c: (c.score, c.order))

    # ------------------------------------------------------------------ #
    # parties
    # ------------------------------------------------------------------ #
    def _party_from_labels(self, fname: str, lines: list[Line]) -> FieldResult | None:
        best: tuple[float, str, Segment, Line] | None = None
        for li, line in enumerate(lines):
            for si, seg in enumerate(line.segments):
                for rx, strength in _COMPILED[fname]:
                    m = rx.search(seg.text)
                    if not m or (m.start() > 0 and rx.pattern.startswith("^")):
                        continue
                    if m.start() > 3:  # label must start the segment
                        continue
                    if any(n.search(seg.text) for n in _NEG[fname]):
                        continue
                    inline = seg.text[m.end():].strip(" :-–\t")
                    if inline and not _valid_name(inline):
                        inline = ""  # e.g. "Buyer (Bill to)": the rest is part of the label
                    options: list[tuple[str, Segment, Line, float]] = []
                    if inline:
                        options.append((inline, seg, line, 1.0))
                    if si + 1 < len(line.segments) and not inline:
                        options.append((line.segments[si + 1].text, line.segments[si + 1], line, 0.85))
                    below = _segment_below(lines, li, seg, max_lines=2)
                    if below and not inline:
                        options.append((below[1].text, below[1], below[0], 0.95))
                    for text, vseg, vline, pos_q in options:
                        name = _valid_name(text)
                        if not name:
                            continue
                        score = strength * pos_q * (0.5 + 0.5 * min(vseg.conf, 100) / 100)
                        if best is None or score > best[0]:
                            best = (score, name, vseg, vline)
                        break
        if not best:
            return None
        score, name, vseg, vline = best
        return FieldResult(name, round(min(score, 0.97), 3), self.name, self._evidence(vline, vseg), vseg.text)

    def _supplier_from_layout(self, pages: list[PageContent], customer: FieldResult | None) -> FieldResult | None:
        if not pages:
            return None
        first = pages[0]
        customer_name = (customer.value or "").lower() if customer else ""
        top = []
        for ln in first.lines:
            if id(ln) in self.header_lines:
                break  # the supplier is printed above the line-item table
            if ln.y1 <= first.height * 0.35:
                top.append(ln)
        top = top or first.lines[:8]
        heights = [w.height for ln in top for w in ln.words] or [1.0]
        med_h = median(heights)
        best: tuple[float, str, Segment, Line] | None = None
        blocked = False
        rank = 0  # how many plausible names were seen before this one
        for line in top:
            for seg in line.segments:
                t = seg.text.strip()
                if _starts_with_label(t) and re.match(r"(?i)\s*(bill(ed)?|invoice(d)?|sold|ship(ped)?)\s+to|customer|client|buyer", t):
                    blocked = True  # everything below a "Bill To" label in that column is the customer
                    break
                name = _valid_name(t, allow_title=False)
                if not name or name.lower() == customer_name:
                    continue
                if TITLE_WORDS.match(name) or _identifier_like(name):
                    continue
                score = 0.42
                tail = " ".join(name.split()[-3:])
                if COMPANY_SUFFIX.search(tail) and not COMPANY_SUFFIX.fullmatch(name):
                    score += 0.25
                if ADDRESS_LIKE.search(name):
                    score -= 0.3
                if len(name.replace(".", "")) <= 3:
                    score -= 0.3  # "SA", "QLD", "NY": state codes under an address
                h = median(w.height for w in seg.words)
                if h >= med_h * 1.25:
                    score += 0.15
                score += (0.12, 0.05)[rank] if rank < 2 else 0.0
                rank += 1
                if blocked:
                    score -= 0.2
                score *= 0.5 + 0.5 * min(seg.conf, 100) / 100
                if best is None or score > best[0]:
                    best = (score, name, seg, line)
        # footer: "Make all cheques payable to X" / "Thank you for choosing X"
        for line in (ln for p in pages for ln in p.lines):
            m = re.search(r"(?i)(?:payable\s+to|thank\s+you\s+for\s+choosing)\s+([A-Z][\w&.,' -]{2,60})", line.text)
            if m:
                name = _valid_name(m.group(1))
                if name and (best is None or best[0] < 0.62):
                    best = (0.62, name, line.segments[0], line)
        if not best:
            return None
        score, name, seg, line = best
        name, raw = _merge_wrapped_name(first.lines, line, seg, name)
        return FieldResult(name, round(min(score, 0.85), 3), self.name, self._evidence(line, seg), raw,
                           ["supplier inferred from document header layout (no explicit label)"])

    def _unlabeled_date(self, pages: list[PageContent]) -> FieldResult | None:
        if not pages:
            return None
        first = pages[0]
        for line in first.lines:
            if line.y1 > first.height * 0.4:
                break
            low = line.text.lower()
            if any(n.search(low) for n in _NEG["invoice_date"]):
                continue
            ds = find_dates(line.text, self.dayfirst)
            if ds:
                seg = next((s for s in line.segments if find_dates(s.text, self.dayfirst)), line.segments[0])
                return FieldResult(ds[0].value, 0.45, self.name, self._evidence(line, seg), ds[0].raw,
                                   ["date found near the top of the document without an explicit label"])
        return None

    # ------------------------------------------------------------------ #
    # line items
    # ------------------------------------------------------------------ #
    def _line_items(self, pages: list[PageContent]) -> tuple[list[LineItemResult], set[int]]:
        items: list[LineItemResult] = []
        header_ids: set[int] = set()
        columns: list[Column] | None = None
        open_table = False
        for page in pages:
            page_lines = page.lines
            start = 0
            hdr = None
            for i, ln in enumerate(page_lines):
                cols = _header_columns(ln)
                if cols:
                    hdr, start = cols, i + 1
                    header_ids.add(id(ln))
                    break
            if hdr is not None:
                columns, open_table = hdr, True
            elif not (open_table and columns):
                continue
            gaps = [b.y0 - a.y1 for a, b in zip(page_lines, page_lines[1:], strict=False) if b.y0 > a.y1]
            typical_gap = median(gaps) if gaps else 0
            prev_line: Line | None = None
            for ln in page_lines[start:]:
                first_seg = ln.segments[0].text.strip().lower()
                if STRONG_STOP.match(first_seg) or (page.source == "ocr" and _fuzzy_stop(first_seg)):
                    open_table = False
                    break
                if _is_totals_row(ln, first_seg, columns, self.decimal_comma):
                    open_table = False
                    break
                if re.match(r"(?i)page\s+\d+\s+of\s+\d+", ln.text.strip()):
                    continue  # page footer inside a multi-page table
                if prev_line is not None and typical_gap and (ln.y0 - prev_line.y1) > max(typical_gap * 4, ln.y1 - ln.y0) * 2.5 and items:
                    open_table = False
                    break
                if _header_columns(ln):
                    header_ids.add(id(ln))
                    prev_line = ln
                    continue
                row = _row_numbers(ln, columns, self.decimal_comma)
                desc = row.get("description_text", "").strip()
                has_num = any(row.get(k) is not None for k in ("amount", "unit_price", "quantity"))
                if has_num and (desc or row.get("amount") is not None):
                    conf = 0.85 * (0.5 + 0.5 * min(ln.conf, 100) / 100)
                    q, p, a = row.get("quantity"), row.get("unit_price"), row.get("amount")
                    if q is not None and p is not None and a is not None and _close(q * p, a):
                        conf = min(0.97, conf + 0.1)
                    items.append(LineItemResult(
                        description=norm_space(desc), quantity=q, unit_price=p, amount=a,
                        confidence=round(conf, 3), evidence=self._evidence(ln, None),
                    ))
                elif desc and not has_num and items and prev_line is not None and _is_continuation(prev_line, ln):
                    items[-1].description = norm_space(items[-1].description + " " + desc)
                elif not has_num and items:
                    pass  # unrelated text inside table area
                prev_line = ln
        return items, header_ids

    # ------------------------------------------------------------------ #
    def _to_field(self, c: Candidate) -> FieldResult:
        return FieldResult(c.value, round(min(c.score, 0.98), 3), self.name, self._evidence(c.line, c.segment),
                           c.raw, list(c.notes))

    def _evidence(self, line: Line, seg: Segment | None) -> Evidence:
        page = self.pages.get(line.page)
        target = seg if seg is not None else line
        bbox = page.norm_bbox(target.x0, target.y0, target.x1, target.y1) if page else None
        cell = seg.cell_ref if seg is not None else (line.segments[0].cell_ref if line.segments else None)
        return Evidence(page=line.page, bbox=bbox, text=line.text[:300], cell=cell)

    def _find_evidence(self, token: str) -> Evidence | None:
        for line in self.lines:
            if token in line.text:
                seg = next((s for s in line.segments if token in s.text), line.segments[0])
                return self._evidence(line, seg)
        return None

    @staticmethod
    def _document_type(text: str) -> str:
        head = text[:600].lower()
        if "credit note" in head or "credit memo" in head:
            return "credit_note"
        if "purchase order" in head and "invoice" not in head:
            return "purchase_order"
        if "receipt" in head and "invoice" not in head:
            return "receipt"
        if "statement" in head and "invoice" not in head:
            return "statement"
        return "invoice"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
_AMOUNT_RUN = re.compile(r"\d[\d\s,.'’]*\d")


def _spaced_amounts(text: str) -> list[tuple[Decimal, str]]:
    """Amounts whose separators a poor scan broke apart: "“18, 453, 93." -> 18453.93,
    "6.    185,15" -> 6185.15. Only digit groups shaped like money qualify (1-3 digits,
    then 3-digit groups, then exactly 2 decimals) and at least one space must be inside,
    the mark of a broken token; "1,344.66" or "083.271.36" are left alone."""
    out: list[tuple[Decimal, str]] = []
    for m in _AMOUNT_RUN.finditer(text):
        run = m.group(0)
        if not any(ch.isspace() for ch in run):
            continue
        groups = re.findall(r"\d+", run)
        if len(groups) < 2 or len(groups[-1]) != 2 or not 1 <= len(groups[0]) <= 3:
            continue
        if any(len(g) != 3 for g in groups[1:-1]):
            continue
        out.append((Decimal("".join(groups[:-1]) + "." + groups[-1]), run))
    return out


def _tail_text(c: Candidate) -> str:
    """The value text of a candidate: its segment and the rest of the line to the right
    (OCR may split one amount over two segments: "6." | "185,15 €")."""
    segs = c.line.segments
    idx = next((i for i, sg in enumerate(segs) if sg is c.segment), None)
    return c.segment.text if idx is None else " ".join(sg.text for sg in segs[idx:])


def _close(a: Decimal, b: Decimal, tol: Decimal = Decimal("0.02")) -> bool:
    try:
        return abs(a - b) <= max(tol, abs(b) * Decimal("0.00001"))
    except Exception:  # noqa: BLE001
        return False


def _dedupe(cs: list[Candidate]) -> list[Candidate]:
    seen: dict[tuple[str, object], Candidate] = {}
    for c in cs:
        key = (str(c.value), id(c.line))
        if key not in seen or c.score > seen[key].score:
            seen[key] = c
    return sorted(seen.values(), key=lambda c: -c.score)[:6]


def _starts_with_label(text: str) -> bool:
    t = text.strip()
    return any(rx.match(t) for rx in _ALL_LABELS)


def _next_label_pos(rest: str) -> int | None:
    pos = None
    for rx in _ALL_LABELS:
        m = rx.search(rest, 1)
        if m and m.start() > 0 and (pos is None or m.start() < pos):
            # only treat as a new label when it is followed by a separator
            tail = rest[m.end(): m.end() + 2]
            if tail[:1] in (":", "#", " ", "") or tail.startswith(" "):
                pos = m.start()
    return pos


def _segment_below(lines: list[Line], li: int, seg: Segment, max_lines: int = 2) -> tuple[Line, Segment] | None:
    label_line = lines[li]
    for nl in lines[li + 1: li + 1 + max_lines]:
        if nl.page != label_line.page:
            return None
        if nl.y0 - label_line.y1 > (label_line.y1 - label_line.y0) * 3.5:
            return None
        for s in nl.segments:
            overlap = min(s.x1, seg.x1 + (seg.x1 - seg.x0) * 0.5) - max(s.x0, seg.x0 - 4)
            if overlap > 0 and (s.x0 <= seg.x1):
                return nl, s
    return None


def _valid_name(text: str, allow_title: bool = True) -> str | None:
    # sender lines such as "Acme GmbH · Main St 5 · Berlin" / "Acme Ltd | VAT GB123"
    parts = re.split(r"\s+[·•|]\s+|\s+[-–]\s+(?=\d)", text or "")
    name = clean_party_name(parts[0] if parts else text)
    if not name or len(name) < 2 or len(name) > 90:
        return None
    if not re.search(r"[A-Za-z]{2}", name):
        return None
    if NON_NAME.search(name):
        return None
    if re.match(r"^\d+[\s,]", name):  # street address
        return None
    if find_dates(name) or (find_amounts(name) and len(re.sub(r"[\d.,\s$€£]", "", name)) < 3):
        return None
    if _starts_with_label(name) or re.search(r"(?i)\b(?:bill(?:ed)?|ship(?:ped)?|invoice(?:d)?|sold)\s+(?:to|from)\b", name):
        return None
    if name.startswith("(") and name.endswith(")"):
        return None
    if not allow_title and TITLE_WORDS.match(name):
        return None
    return name


def _tokens_with_x(line: Line) -> list[tuple[str, float, float]]:
    """Split words into tokens with interpolated x positions."""
    out: list[tuple[str, float, float]] = []
    for w in line.words:
        text = w.text
        if not text:
            continue
        width = (w.x1 - w.x0) / max(len(text), 1)
        for m in re.finditer(r"\S+", text):
            out.append((m.group(0), w.x0 + m.start() * width, w.x0 + m.end() * width))
    return out


def _header_columns(line: Line) -> list[Column] | None:
    toks = _tokens_with_x(line)
    if len(toks) < 2 or len(toks) > 18:
        return None
    cols: list[Column] = []
    i = 0
    unknown = 0
    while i < len(toks):
        matched = False
        for span in (4, 3, 2, 1):
            if i + span > len(toks):
                continue
            phrase = " ".join(t[0] for t in toks[i: i + span]).strip(":").lower()
            for kind, rx in _COLUMN_RX:
                if rx.match(phrase):
                    cols.append(Column(kind, toks[i][1], toks[i + span - 1][2]))
                    i += span
                    matched = True
                    break
            if matched:
                break
        if not matched:
            unknown += 1
            i += 1
    kinds = [c.kind for c in cols]
    numeric = {"quantity", "unit_price", "amount"} & set(kinds)
    if "description" not in kinds or not numeric or len(set(kinds) - {"ignore"}) < 2:
        return None
    if unknown > len(cols):
        return None
    # each kind once; merge duplicates by keeping the first
    seen: set[str] = set()
    uniq = []
    for c in cols:
        if c.kind in seen and c.kind != "ignore":
            continue
        seen.add(c.kind)
        uniq.append(c)
    return uniq


def _line_char_map(line: Line) -> tuple[str, list[float]]:
    """Line text plus the approximate x-centre of every character, so regex
    matches over the text can be mapped back to page positions."""
    parts: list[str] = []
    xs: list[float] = []
    for si, seg in enumerate(line.segments):
        if si:
            parts.append("    ")
            xs.extend([seg.x0 - 1.0] * 4)
        for wi, w in enumerate(seg.words):
            if wi:
                parts.append(" ")
                xs.append(w.x0 - 0.5)
            n = max(len(w.text), 1)
            step = (w.x1 - w.x0) / n
            parts.append(w.text)
            xs.extend(w.x0 + step * (k + 0.5) for k in range(len(w.text)))
    return "".join(parts), xs


def _row_numbers(line: Line, columns: list[Column], decimal_comma: bool | None) -> dict:
    numeric_cols = [c for c in columns if c.kind in ("quantity", "unit_price", "amount", "ignore")]
    real_numeric = [c for c in numeric_cols if c.kind != "ignore"]
    first_numeric_x = min((c.x0 for c in real_numeric), default=float("inf"))
    desc_col = next((c for c in columns if c.kind == "description"), None)
    # numbers may start a little left of a right-aligned column header
    numeric_zone = first_numeric_x - max(24.0, (desc_col.x1 - desc_col.x0) * 0.1 if desc_col else 24.0)
    left_bound = -1.0
    if desc_col is not None:
        left_cols = [c for c in columns if c.kind == "ignore" and c.x1 <= desc_col.x0]
        if left_cols:
            left_bound = max(c.x1 for c in left_cols) + 2.0  # "Sl No" / "#" column left of the description
    text, xs = _line_char_map(line)
    text = _fix_numeric_zone(text, xs, numeric_zone)
    out: dict = {"description_text": ""}
    taken: list[tuple[int, int]] = []
    for am in find_amounts(text, decimal_comma):
        s, e = am.start, am.end
        x0, x1 = xs[am.num_start], xs[min(am.num_end, len(xs)) - 1]
        if x0 < numeric_zone:
            continue  # a number inside the description (e.g. "A4 paper 80gsm", "Model 2000")
        xc = (x0 + x1) / 2
        col = min(numeric_cols, key=lambda c: min(abs(x1 - c.x1), abs(xc - c.xc)))
        taken.append((s, e))
        if col.kind != "ignore" and out.get(col.kind) is None:
            out[col.kind] = am.value
    desc_chars = []
    for i, ch in enumerate(text):
        if any(s <= i < e for s, e in taken):
            continue
        if left_bound < xs[i] < numeric_zone:
            desc_chars.append(ch)
    desc = re.sub(r"\s+", " ", "".join(desc_chars)).strip()
    # strip leading row numbers ("1.", "01", "#3")
    out["description_text"] = re.sub(r"^\s*#?\d{1,3}[.)]?\s+(?=\D)", "", desc)
    return out


def _is_totals_row(line: Line, first_seg: str, columns: list[Column] | None, decimal_comma: bool | None) -> bool:
    """A weak stop keyword ("Shipping", "VAT", "Discount") ends the table only when it is
    the whole label, or when the label sits in the totals area right of the description
    column. "Freight shipping (pallet)" in the description column is a line item."""
    m = STOP_ROW.match(first_seg)
    if not m:
        return False
    rest = _TOTALS_FILLER.sub(" ", first_seg[m.end():]).strip()
    if not rest:
        return True
    if columns:
        desc = next((c for c in columns if c.kind == "description"), None)
        nums = [c.x0 for c in columns if c.kind in ("quantity", "unit_price", "amount")]
        if desc is not None and nums:
            threshold = desc.x0 + 0.45 * (min(nums) - desc.x0)
            if line.segments[0].x0 > threshold:
                return True
    return len(find_amounts(line.text, decimal_comma)) == 0 and len(line.segments) == 1


def _merge_wrapped_name(lines: list[Line], line: Line, seg: Segment, name: str) -> tuple[str, str]:
    """Join a company name that wrapped over two lines ("Wernecke Bolnbach Stiftung &" / "Co. KGaA")."""
    try:
        idx = next(i for i, ln in enumerate(lines) if ln is line)
    except StopIteration:
        return name, seg.text


    def adjacent(a: Line, b: Line) -> bool:
        ha, hb = max(a.y1 - a.y0, 1.0), max(b.y1 - b.y0, 1.0)
        return -0.35 * min(ha, hb) <= b.y0 - a.y1 < 0.9 * max(ha, hb) and 0.7 <= ha / hb <= 1.4 and len(a.segments) == 1 and len(b.segments) == 1

    raw = seg.text
    if idx > 0:
        prev = lines[idx - 1]
        ptxt = prev.text.strip()
        if adjacent(prev, line) and (re.search(r"(?:&|\band|,|-)$", ptxt, re.IGNORECASE) or LEGAL_START.match(name)):
            merged = _valid_name(f"{ptxt} {name}", allow_title=False)
            if merged and not ADDRESS_LIKE.search(ptxt):
                return merged, f"{ptxt} {raw}"
    if idx + 1 < len(lines):
        nxt = lines[idx + 1]
        ntxt = nxt.text.strip()
        if adjacent(line, nxt) and (re.search(r"(?:&|\band|,|-)$", name, re.IGNORECASE) or LEGAL_START.match(ntxt)):
            merged = _valid_name(f"{name} {ntxt}", allow_title=False)
            if merged and not ADDRESS_LIKE.search(ntxt):
                return merged, f"{raw} {ntxt}"
    return name, raw


_STOP_PHRASES = ("subtotal", "sub total", "sub-total", "total", "grand total", "total due", "amount due",
                 "balance due", "taxable value", "taxable amount", "total amount", "net amount", "total tax")


def _fuzzy_stop(first_seg: str) -> bool:
    """OCR-tolerant totals-row detection ("Sub Tota1", "Taxable Valuo", "TOTAI")."""
    words = re.sub(r"[^a-z0-9 \-]", " ", first_seg.lower()).split()
    if not words or len(words) > 4:
        return False
    for n in (1, 2):
        head = " ".join(words[:n])
        if len(head) >= 5 and any(fuzz.ratio(head, ph) >= 85 for ph in _STOP_PHRASES):
            return True
    return False


def _fix_numeric_zone(text: str, xs: list[float], numeric_zone: float) -> str:
    """Inside numeric columns only: 'l', 'I', '|' standing alone -> '1'; 'O' between digits -> '0'."""
    chars = list(text)
    n = len(chars)
    for i, ch in enumerate(chars):
        if xs[i] < numeric_zone:
            continue
        prev = chars[i - 1] if i else " "
        nxt = chars[i + 1] if i + 1 < n else " "
        if ch in "lI|" and (prev.isspace() or prev.isdigit()) and (nxt.isspace() or nxt.isdigit() or nxt in ".,"):
            chars[i] = "1"
        elif ch in "Oo" and (prev.isdigit() or nxt.isdigit()):
            chars[i] = "0"
    return "".join(chars)


def _is_continuation(prev: Line, cur: Line) -> bool:
    gap = cur.y0 - prev.y1
    h = max(prev.y1 - prev.y0, 1.0)
    return gap < h * 1.2 and cur.segments[0].x0 >= prev.segments[0].x0 - h
