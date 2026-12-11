"""Business rules, reconciliation and natural-language query parsing (pure functions, no I/O)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest

from app.search.query import parse_query
from app.services.reconcile import Rec, compare, reconcile
from app.validation.rules import InvoiceView, LineView, RuleConfig, needs_review, validate

CFG = RuleConfig(today=date(2026, 6, 30))


def good(**over) -> InvoiceView:
    v = InvoiceView(
        invoice_number="INV-1001", invoice_date=date(2026, 3, 14), due_date=date(2026, 4, 13),
        supplier_name="Acme Supplies Ltd", customer_name="Globex LLC", subtotal=D("1000.00"), tax=D("200.00"),
        total=D("1200.00"), currency="GBP",
        line_items=[LineView("Chairs", D("4"), D("150.00"), D("600.00")), LineView("Desks", D("2"), D("200.00"), D("400.00"))],
        field_meta={k: {"confidence": 0.95} for k in ("invoice_number", "invoice_date", "supplier_name", "total")},
    )
    for k, val in over.items():
        setattr(v, k, val)
    return v


def codes(view: InvoiceView, cfg: RuleConfig = CFG) -> set[str]:
    return {i.code for i in validate(view, cfg)}


def test_consistent_invoice_passes():
    issues = validate(good(), CFG)
    assert not needs_review(issues), [i.to_dict() for i in issues]


@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "supplier_name", "total"])
def test_missing_required_field_is_an_error(field):
    issues = validate(good(**{field: None}), CFG)
    hit = [i for i in issues if i.code == "MISSING_REQUIRED_FIELD" and i.field == field]
    assert hit and hit[0].severity == "error" and needs_review(issues)


def test_total_mismatch_reports_expected_value():
    issues = validate(good(total=D("1210.00")), CFG)
    [i] = [i for i in issues if i.code == "TOTAL_MISMATCH"]
    assert i.severity == "error" and i.expected == "1200.00" and i.actual == "1210.00"


def test_rounding_within_a_cent_is_tolerated():
    assert "TOTAL_MISMATCH" not in codes(good(total=D("1200.01")))


def test_small_errors_on_large_invoices_are_caught():
    # found by the evaluation: a relative tolerance let a 1.00 error through on a 1.2 M INR invoice
    big = good(subtotal=D("1088764.50"), tax=D("130651.74"), total=D("1219417.24"), currency="INR", line_items=[])
    assert "TOTAL_MISMATCH" in codes(big)
    assert "TOTAL_MISMATCH" not in codes(good(subtotal=D("1088764.50"), tax=D("130651.74"), total=D("1219416.25"),
                                              currency="INR", line_items=[]))


def test_round_off_to_a_whole_amount_is_information_not_an_error():
    issues = validate(good(subtotal=D("1088764.50"), tax=D("130651.74"), total=D("1219416.00"), currency="INR",
                           line_items=[]), CFG)
    [i] = [i for i in issues if i.code == "TOTAL_ROUNDED"]
    assert i.severity == "info" and i.expected == "1219416.24" and "TOTAL_MISMATCH" not in {x.code for x in issues}
    assert not needs_review(issues)
    # a whole-number total that is off by more than one unit is still a mismatch
    assert "TOTAL_MISMATCH" in codes(good(total=D("1202.00")))


def test_tolerance_follows_the_currency_minor_unit():
    yen = good(subtotal=D("10000"), tax=D("1000"), total=D("11001"), currency="JPY",
               line_items=[LineView("Service", D("3"), D("3333"), D("10000"))])
    assert codes(yen) & {"TOTAL_MISMATCH", "LINE_ITEM_MATH"} == set()  # 1 yen is rounding, 3 x 3333 = 9999 ~ 10000
    assert "TOTAL_MISMATCH" in codes(good(subtotal=D("10000"), tax=D("1000"), total=D("11005"), currency="JPY",
                                          line_items=[]))


def test_line_items_must_add_up_to_subtotal():
    assert "SUBTOTAL_MISMATCH" in codes(good(subtotal=D("1100.00"), total=D("1300.00")))


def test_line_item_arithmetic():
    lines = [LineView("Chairs", D("4"), D("150.00"), D("650.00")), LineView("Desks", D("2"), D("200.00"), D("350.00"))]
    assert "LINE_ITEM_MATH" in codes(good(line_items=lines))


def test_negative_or_absurd_amounts():
    assert "INVALID_AMOUNT" in codes(good(total=D("-5.00"), subtotal=None, tax=None, line_items=[]))


def test_unusual_tax_rate():
    assert "TAX_RATE_UNUSUAL" in codes(good(subtotal=D("1000.00"), tax=D("600.00"), total=D("1600.00"), line_items=[]))


def test_dates():
    assert "FUTURE_DATE" in codes(good(invoice_date=date(2027, 1, 5), due_date=None))
    assert "DUE_BEFORE_ISSUE" in codes(good(due_date=date(2026, 3, 1)))


def test_unknown_currency_code():
    assert "UNKNOWN_CURRENCY" in codes(good(currency="XYZ"))


def test_low_confidence_triggers_review():
    v = good(field_meta={"total": {"confidence": 0.3}, "invoice_number": {"confidence": 0.95}})
    assert "LOW_CONFIDENCE" in codes(v)


def test_extraction_flags_are_carried_into_validation():
    flag = {"code": "UNGROUNDED_VALUE", "severity": "error", "field": "total", "message": "withheld"}
    issues = validate(good(pre_flags=[flag]), CFG)
    assert any(i.code == "UNGROUNDED_VALUE" for i in issues) and needs_review(issues)


# --------------------------------------------------------------------------- reconciliation
def rec(n: str | None, total: str, *, supplier="Acme Supplies Ltd", day=14, cur="GBP", rid=None) -> Rec:
    norm = "".join(ch for ch in (n or "").upper() if ch.isalnum()) or None
    return Rec(id=rid or f"r-{n}-{total}", document_id="d", filename="f", record_type="invoice", source_ref=None,
               page=1, invoice_number=n, number_norm=norm, invoice_date=date(2026, 3, day), supplier_name=supplier,
               customer_name=None, subtotal=None, tax=None, total=D(total), currency=cur)


def test_compare_flags_amount_and_date_differences():
    diffs = {d["field"]: d for d in compare(rec("INV-1", "100.00"), rec("INV-1", "135.00", day=15))}
    assert diffs["total"]["status"] == "mismatch"
    assert diffs["invoice_date"]["status"] == "mismatch"


def test_reconcile_matches_exact_and_ocr_confused_numbers():
    left = [rec("INV-1001", "100.00"), rec("INV-1002", "250.00"), rec("INV-1003", "75.00"), rec("INV-1004", "60.00")]
    right = [rec("INV-1001", "100.00"), rec("INV-1O02", "250.00"),  # letter O instead of zero (OCR)
             rec("INV-1003", "80.00"), rec("INV-9999", "10.00")]
    summary, rows = reconcile(left, right)
    status = {(r["left"] or {}).get("invoice_number") or (r["right"] or {}).get("invoice_number"): r["status"] for r in rows}
    assert status["INV-1001"] == "matched"
    assert status["INV-1002"] == "matched"
    assert status["INV-1003"] == "mismatched"
    assert status["INV-1004"] == "missing_in_right"
    assert status["INV-9999"] == "missing_in_left"
    assert summary["matched"] == 2 and summary["mismatched"] == 1
    assert summary["missing_in_right"] == 1 and summary["missing_in_left"] == 1


def test_reconcile_falls_back_to_supplier_date_amount():
    summary, rows = reconcile([rec(None, "500.00")], [rec("X-77", "500.00")])
    assert summary["matched"] == 1, rows


def test_reconcile_never_adds_up_different_currencies():
    # found in the UI walkthrough: GBP, AUD, USD and EUR totals were summed into one "total difference"
    left = [rec("INV-1", "108.38", cur="GBP"), rec("INV-2", "1295.32", cur="AUD", supplier="Fernandez LLC")]
    right = [rec("INV-1", "143.38", cur="GBP"), rec("INV-2", "1330.32", cur="AUD", supplier="Fernandez LLC"),
             rec("INV-3", "50.00", cur="USD", supplier="Other Co")]
    s, _ = reconcile(left, right)
    assert s["disputed_by_currency"] == {"AUD": "35.00", "GBP": "35.00"}
    assert s["totals_by_currency"]["USD"] == {"left": "0.00", "right": "50.00", "difference": "50.00"}
    assert s["total_difference"] is None and s["currency"] is None  # no cross-currency sum
    one, _ = reconcile([rec("INV-1", "100.00")], [rec("INV-1", "90.00")])
    assert (one["currency"], one["total_difference"], one["disputed_by_currency"]) == ("GBP", "-10.00", {"GBP": "-10.00"})


# --------------------------------------------------------------------------- query understanding
TODAY = date(2026, 12, 11)


def test_query_amounts_status_and_text():
    pq = parse_query("acme invoices over 5k that need review", TODAY)
    assert pq.min_total == D("5000") and pq.status == "needs_review"
    assert "acme" in pq.text.lower()


def test_query_between_and_currency():
    pq = parse_query("EUR between 100 and 500", TODAY)
    assert (pq.min_total, pq.max_total, pq.currency) == (D("100"), D("500"), "EUR")


def test_query_relative_dates():
    pq = parse_query("hosting last month", TODAY)
    assert (pq.date_from, pq.date_to) == (date(2026, 11, 1), date(2026, 11, 30))
    pq = parse_query("invoices in 2025", TODAY)
    assert (pq.date_from, pq.date_to) == (date(2025, 1, 1), date(2025, 12, 31))


def test_query_issue_words():
    assert "DUPLICATE" in (parse_query("duplicates", TODAY).issue_code or "")
    assert parse_query("total mismatch", TODAY).issue_code == "TOTAL_MISMATCH"
