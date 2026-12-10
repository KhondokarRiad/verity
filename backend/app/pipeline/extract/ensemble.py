"""Combine the deterministic and the LLM extractor into one decision per field.

* Agreement  -> ``consensus`` source, confidence boosted.
* One side missing -> the other side's (grounded) value.
* Disagreement -> amounts are resolved by arithmetic (the subtotal / tax / total
  combination that adds up, cross-checked with the line-item sum); other fields
  prefer the value with the stronger grounding, then the LLM (better at semantics
  such as who is the supplier). Every disagreement on a key field raises an
  ``EXTRACTOR_DISAGREEMENT`` flag that records both readings for the reviewer.
"""

from __future__ import annotations

from decimal import Decimal
from itertools import product

from rapidfuzz import fuzz

from app.pipeline.extract.base import (
    AMOUNT_FIELDS,
    HEADER_FIELDS,
    REQUIRED_FIELDS,
    FieldResult,
    InvoiceExtraction,
)
from app.pipeline.extract.normalize import norm_company, norm_invoice_number

GROUND_RANK = {"exact": 3, "fuzzy": 2, "inferred": 1, None: 2, "none": 0}


def same_value(fname: str, a, b) -> bool:
    if a is None or b is None:
        return False
    if fname in AMOUNT_FIELDS:
        return abs(Decimal(a) - Decimal(b)) <= Decimal("0.01")
    if fname == "invoice_number":
        return norm_invoice_number(str(a)) == norm_invoice_number(str(b))
    if fname in ("supplier_name", "customer_name"):
        na, nb = norm_company(str(a)) or "", norm_company(str(b)) or ""
        return bool(na and nb) and (na == nb or fuzz.ratio(na, nb) >= 92)
    return str(a) == str(b)


def _close(a: Decimal | None, b: Decimal | None) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= max(Decimal("0.02"), abs(b) * Decimal("0.00001"))


def combine(heur: InvoiceExtraction, llm: InvoiceExtraction | None) -> InvoiceExtraction:
    if llm is None:
        return heur
    out = InvoiceExtraction(method="ensemble")
    out.page_start = llm.page_start or heur.page_start
    out.page_end = llm.page_end or heur.page_end
    out.document_type = llm.document_type or heur.document_type
    out.record_type = heur.record_type
    out.source_ref = heur.source_ref
    out.warnings = list(dict.fromkeys(heur.warnings + llm.warnings))
    out.review_flags = list(heur.review_flags) + list(llm.review_flags)

    # --- non-amount fields -------------------------------------------------
    for fname in HEADER_FIELDS:
        if fname in AMOUNT_FIELDS:
            continue
        h, m = heur.fields.get(fname), llm.fields.get(fname)
        chosen = _pick(fname, h, m, out)
        if chosen is not None:
            out.fields[fname] = chosen

    # --- amounts: choose the arithmetically consistent combination -------
    _pick_amounts(heur, llm, out)

    # --- line items --------------------------------------------------------
    h_items, m_items = heur.line_items, llm.line_items
    ratio = getattr(llm, "items_grounded_ratio", 1.0)
    if m_items and ratio >= 0.8:
        if h_items and len(h_items) == len(m_items) and all(
            _close(a.amount, b.amount) for a, b in zip(h_items, m_items, strict=False) if a.amount is not None
        ):
            for a in h_items:  # agreement: keep the precise layout evidence, raise confidence
                a.confidence = min(0.99, a.confidence + 0.08)
            out.line_items = h_items
        else:
            out.line_items = m_items
            if h_items:
                out.warnings.append(
                    f"line items: AI found {len(m_items)} rows, layout parser {len(h_items)}; AI reading kept")
    else:
        out.line_items = h_items

    # an AI value that was withheld but replaced by a printed value is less severe
    for flag in out.review_flags:
        if flag.get("code") == "UNGROUNDED_VALUE" and flag.get("field") in out.fields:
            flag["severity"] = "warning"
            flag["message"] += " The value printed in the document (found by the layout parser) was used instead."
    return out


def _pick(fname: str, h: FieldResult | None, m: FieldResult | None, out: InvoiceExtraction) -> FieldResult | None:
    if h is None or not h.present:
        return m
    if m is None or not m.present:
        return h
    if same_value(fname, h.value, m.value):
        best = h if h.evidence and h.evidence.bbox else m
        return FieldResult(
            value=m.value if fname in ("supplier_name", "customer_name") else h.value,
            confidence=round(min(0.99, max(h.confidence, m.confidence) + 0.08), 3),
            source="consensus",
            evidence=best.evidence,
            raw=best.raw,
            notes=list(dict.fromkeys(h.notes + m.notes)),
        )
    gh = GROUND_RANK.get(getattr(h, "grounding", None), 2) + (0 if h.confidence >= 0.5 else -1)
    gm = GROUND_RANK.get(getattr(m, "grounding", None), 2)
    chosen, other = (m, h) if gm >= gh else (h, m)
    result = FieldResult(
        value=chosen.value,
        confidence=round(min(chosen.confidence, 0.65), 3),
        source=chosen.source,
        evidence=chosen.evidence,
        raw=chosen.raw,
        notes=chosen.notes + [f"other extractor read {other.value!s}"],
    )
    if fname in REQUIRED_FIELDS or fname in ("customer_name", "due_date", "currency"):
        out.review_flags.append({
            "code": "EXTRACTOR_DISAGREEMENT",
            "severity": "warning",
            "field": fname,
            "message": f"Extractors disagree on {fname.replace('_', ' ')}: AI read '{m.value!s}', "
                       f"layout parser read '{h.value!s}'. Kept '{chosen.value!s}'.",
            "expected": str(other.value),
            "actual": str(chosen.value),
        })
    return result


def _pick_amounts(heur: InvoiceExtraction, llm: InvoiceExtraction, out: InvoiceExtraction) -> None:
    options: dict[str, list[FieldResult | None]] = {}
    for f in AMOUNT_FIELDS:
        cands = [fr for fr in (heur.fields.get(f), llm.fields.get(f)) if fr is not None and fr.present]
        uniq: list[FieldResult] = []
        for c in cands:
            match = next((u for u in uniq if same_value(f, u.value, c.value)), None)
            if match is None:
                uniq.append(c)
            else:  # both extractors agree on this amount
                match.confidence = min(0.99, max(match.confidence, c.confidence) + 0.08)
                match.source = "consensus"
                if not (match.evidence and match.evidence.bbox) and c.evidence:
                    match.evidence = c.evidence
        options[f] = uniq or [None]

    items = llm.line_items if llm.line_items else heur.line_items
    line_sum = sum((i.amount for i in items if i.amount is not None), Decimal(0)) if items else None

    best = None
    for sub, tax, tot in product(options["subtotal"], options["tax"], options["total"]):
        score = sum(fr.confidence for fr in (sub, tax, tot) if fr is not None)
        sv, tv, Tv = (sub.value if sub else None), (tax.value if tax else None), (tot.value if tot else None)
        if sv is not None and tv is not None and Tv is not None and _close(sv + tv, Tv):
            score += 2.0
        elif sv is not None and Tv is not None and tv is None and _close(sv, Tv):
            score += 0.8
        if line_sum is not None and sv is not None and _close(line_sum, sv):
            score += 0.6
        if line_sum is not None and sv is None and tv is not None and Tv is not None and _close(line_sum + tv, Tv):
            score += 0.6
        if best is None or score > best[0]:
            best = (score, sub, tax, tot)
    assert best is not None
    _, sub, tax, tot = best
    for f, fr in (("subtotal", sub), ("tax", tax), ("total", tot)):
        if fr is None:
            continue
        if len(options[f]) > 1:
            other = next(o for o in options[f] if o is not fr)
            fr.notes.append(f"other extractor read {other.value!s}; chosen value is arithmetically consistent")
            fr.confidence = min(fr.confidence, 0.85)
            out.review_flags.append({
                "code": "EXTRACTOR_DISAGREEMENT", "severity": "warning", "field": f,
                "message": f"Extractors disagree on {f}: {fr.value!s} vs {other.value!s}; "
                           f"kept {fr.value!s} because it is consistent with the other amounts.",
                "expected": str(other.value), "actual": str(fr.value),
            })
        out.fields[f] = fr
