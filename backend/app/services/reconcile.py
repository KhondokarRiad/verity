"""Cross-document verification (PDF <-> PDF, PDF <-> Excel/CSV ledger).

Records are matched in three passes, each recorded in ``match_method``:

1. normalised invoice number (+ supplier check when both sides have one)
2. fuzzy invoice number (OCR / typing variants: "INV-0012" vs "INV0012", "O" vs "0")
3. supplier + invoice date + total (for records without a usable number)

Matched pairs are compared field by field with amount tolerance; unmatched
records are reported as missing on the other side.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz

from app.pipeline.extract.normalize import norm_company


@dataclass
class Rec:
    id: str
    document_id: str
    filename: str
    record_type: str
    source_ref: str | None
    page: int | None
    invoice_number: str | None
    number_norm: str | None
    invoice_date: Any
    supplier_name: str | None
    customer_name: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    currency: str | None
    line_count: int | None = None
    line_sum: Decimal | None = None

    @property
    def supplier_norm(self) -> str:
        return norm_company(self.supplier_name) or ""

    def summary(self) -> dict[str, Any]:
        return {
            "invoice_id": self.id, "document_id": self.document_id, "filename": self.filename,
            "record_type": self.record_type, "source_ref": self.source_ref, "page": self.page,
            "invoice_number": self.invoice_number,
            "invoice_date": self.invoice_date.isoformat() if self.invoice_date else None,
            "supplier_name": self.supplier_name, "total": _s(self.total), "currency": self.currency,
        }


def _s(v: Decimal | None) -> str | None:
    return None if v is None else format(v.quantize(Decimal("0.01")), "f")


def rec_from_invoice(inv, filename: str) -> Rec:
    items = list(getattr(inv, "line_items", []) or [])
    amounts = [li.amount for li in items if li.amount is not None]
    return Rec(
        id=str(inv.id), document_id=str(inv.document_id), filename=filename, record_type=inv.record_type,
        source_ref=inv.source_ref, page=inv.page_start, invoice_number=inv.invoice_number,
        number_norm=inv.invoice_number_norm, invoice_date=inv.invoice_date, supplier_name=inv.supplier_name,
        customer_name=inv.customer_name, subtotal=inv.subtotal, tax=inv.tax, total=inv.total, currency=inv.currency,
        line_count=len(items) if items else None,
        line_sum=sum(amounts, Decimal(0)) if amounts and len(amounts) == len(items) else None,
    )


def _amount_equal(a: Decimal | None, b: Decimal | None, tol_abs: Decimal, tol_rel: Decimal) -> bool:
    if a is None or b is None:
        return True
    return abs(a - b) <= max(tol_abs, abs(b) * tol_rel)


def _supplier_compatible(a: Rec, b: Rec) -> bool:
    if not a.supplier_norm or not b.supplier_norm:
        return True
    return fuzz.token_set_ratio(a.supplier_norm, b.supplier_norm) >= 85


def compare(a: Rec, b: Rec, tol_abs: Decimal = Decimal("0.01"), tol_rel: Decimal = Decimal(0)) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []

    def add(field: str, left: Any, right: Any, status: str, note: str | None = None) -> None:
        diffs.append({"field": field, "left": left, "right": right, "status": status, "note": note})

    for f in ("subtotal", "tax", "total"):
        la, rb = getattr(a, f), getattr(b, f)
        if la is None and rb is None:
            continue
        if la is None or rb is None:
            add(f, _s(la), _s(rb), "missing")
        elif _amount_equal(la, rb, tol_abs, tol_rel):
            add(f, _s(la), _s(rb), "match")
        else:
            add(f, _s(la), _s(rb), "mismatch", f"difference {_s(rb - la)}")
    if a.invoice_date or b.invoice_date:
        if a.invoice_date and b.invoice_date:
            same = a.invoice_date == b.invoice_date
            swapped = (not same and a.invoice_date.day == b.invoice_date.month and a.invoice_date.month == b.invoice_date.day
                       and a.invoice_date.year == b.invoice_date.year)
            add("invoice_date", a.invoice_date.isoformat(), b.invoice_date.isoformat(), "match" if same else "mismatch",
                "day and month swapped" if swapped else None)
        else:
            add("invoice_date", a.invoice_date.isoformat() if a.invoice_date else None,
                b.invoice_date.isoformat() if b.invoice_date else None, "missing")
    if a.currency and b.currency:
        add("currency", a.currency, b.currency, "match" if a.currency == b.currency else "mismatch")
    if a.supplier_name and b.supplier_name:
        score = fuzz.token_set_ratio(a.supplier_norm, b.supplier_norm)
        add("supplier_name", a.supplier_name, b.supplier_name, "match" if score >= 90 else "mismatch",
            None if score >= 99 else f"similarity {score:.0f}%")
    if a.customer_name and b.customer_name:
        score = fuzz.token_set_ratio(norm_company(a.customer_name) or "", norm_company(b.customer_name) or "")
        add("customer_name", a.customer_name, b.customer_name, "match" if score >= 90 else "mismatch")
    if a.line_count is not None and b.line_count is not None:
        add("line_items", a.line_count, b.line_count, "match" if a.line_count == b.line_count else "mismatch",
            "number of line items")
        if a.line_sum is not None and b.line_sum is not None and not _amount_equal(a.line_sum, b.line_sum, tol_abs, tol_rel):
            add("line_items_total", _s(a.line_sum), _s(b.line_sum), "mismatch", "sum of line amounts")
    return diffs


def reconcile(left: list[Rec], right: list[Rec], *, tol_abs: Decimal = Decimal("0.01"),
              tol_rel: Decimal = Decimal(0)) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    right_by_number: dict[str, list[Rec]] = {}
    for r in right:
        if r.number_norm:
            right_by_number.setdefault(r.number_norm, []).append(r)
    used: set[str] = set()
    pairs: list[tuple[Rec, Rec, str]] = []
    unmatched_left: list[Rec] = []

    # pass 1: exact normalised number
    for lrec in left:
        cands = [r for r in right_by_number.get(lrec.number_norm or "", []) if r.id not in used]
        cands = [r for r in cands if _supplier_compatible(lrec, r)] or cands
        if cands:
            best = min(cands, key=lambda r: abs((r.total or 0) - (lrec.total or 0)))
            used.add(best.id)
            pairs.append((lrec, best, "invoice_number"))
        else:
            unmatched_left.append(lrec)

    # pass 2: fuzzy number; pass 3: supplier + date + total
    still: list[Rec] = []
    for lrec in unmatched_left:
        best, best_score = None, 0.0
        for r in right:
            if r.id in used or not lrec.number_norm or not r.number_norm:
                continue
            score = fuzz.ratio(lrec.number_norm.translate(_CONFUSABLE), r.number_norm.translate(_CONFUSABLE))
            if score >= 90 and score > best_score and _supplier_compatible(lrec, r):
                best, best_score = r, score
        if best is not None:
            used.add(best.id)
            pairs.append((lrec, best, f"fuzzy_invoice_number ({best_score:.0f}%)"))
            continue
        for r in right:
            if r.id in used:
                continue
            if (lrec.total is not None and r.total is not None and _amount_equal(lrec.total, r.total, tol_abs, tol_rel)
                    and lrec.invoice_date and lrec.invoice_date == r.invoice_date and lrec.supplier_norm and
                    fuzz.token_set_ratio(lrec.supplier_norm, r.supplier_norm) >= 85):
                best = r
                break
        if best is not None:
            used.add(best.id)
            pairs.append((lrec, best, "supplier_date_amount"))
        else:
            still.append(lrec)

    rows: list[dict[str, Any]] = []
    for lrec, rrec, method in pairs:
        diffs = compare(lrec, rrec, tol_abs, tol_rel)
        bad = [d for d in diffs if d["status"] == "mismatch"]
        rows.append({
            "status": "mismatched" if bad else "matched",
            "match_method": method,
            "left": lrec.summary(), "right": rrec.summary(),
            "differences": diffs,
            "mismatched_fields": [d["field"] for d in bad],
        })
    for lrec in still:
        rows.append({"status": "missing_in_right", "match_method": None, "left": lrec.summary(), "right": None,
                     "differences": [], "mismatched_fields": []})
    for r in right:
        if r.id not in used:
            rows.append({"status": "missing_in_left", "match_method": None, "left": None, "right": r.summary(),
                         "differences": [], "mismatched_fields": []})

    order = {"mismatched": 0, "missing_in_right": 1, "missing_in_left": 2, "matched": 3}
    rows.sort(key=lambda x: (order[x["status"]], (x["left"] or x["right"] or {}).get("invoice_number") or ""))
    # Money is only added up within one currency: a GBP and an AUD invoice have no meaningful sum.
    by_cur: dict[str, dict[str, Decimal]] = {}
    for side, recs in (("left", left), ("right", right)):
        for r in recs:
            if r.total is not None:
                d = by_cur.setdefault(r.currency or "?", {"left": Decimal(0), "right": Decimal(0)})
                d[side] += r.total
    disputed: dict[str, Decimal] = {}
    for row in rows:  # amount in dispute = right - left on matched pairs whose totals differ
        lt_, rt_ = (row["left"] or {}).get("total"), (row["right"] or {}).get("total")
        if row["status"] == "mismatched" and "total" in row["mismatched_fields"] and lt_ and rt_:
            cur = (row["right"] or {}).get("currency") or (row["left"] or {}).get("currency") or "?"
            disputed[cur] = disputed.get(cur, Decimal(0)) + Decimal(rt_) - Decimal(lt_)
    single = next(iter(by_cur.values())) if len(by_cur) == 1 else None
    summary = {
        "left_records": len(left), "right_records": len(right),
        "matched": sum(1 for r in rows if r["status"] == "matched"),
        "mismatched": sum(1 for r in rows if r["status"] == "mismatched"),
        "missing_in_right": sum(1 for r in rows if r["status"] == "missing_in_right"),
        "missing_in_left": sum(1 for r in rows if r["status"] == "missing_in_left"),
        "totals_by_currency": {c: {"left": _s(v["left"]), "right": _s(v["right"]), "difference": _s(v["right"] - v["left"])}
                               for c, v in sorted(by_cur.items())},
        "disputed_by_currency": {c: _s(v) for c, v in sorted(disputed.items())},
        # single-currency convenience fields (null when several currencies are involved)
        "currency": next(iter(by_cur)) if single else None,
        "left_total": _s(single["left"]) if single else None,
        "right_total": _s(single["right"]) if single else None,
        "total_difference": _s(single["right"] - single["left"]) if single else None,
        "mismatches_by_field": _count_fields(rows),
    }
    summary["match_rate"] = round(summary["matched"] / max(1, max(len(left), len(right))), 4)
    return summary, rows


_CONFUSABLE = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2"})


def _count_fields(rows: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        for f in r["mismatched_fields"]:
            out[f] = out.get(f, 0) + 1
    return out
