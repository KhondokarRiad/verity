"""Field extraction: layout heuristics, segmentation, spreadsheets, and the Claude path (with a fake client)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.pipeline.extract.service import ExtractionService
from app.pipeline.ocr_pool import OcrOptions
from app.pipeline.pdf import process_pdf
from app.pipeline.spreadsheet import read_spreadsheet


def pdf_pages(settings, doc):
    opts = OcrOptions(settings.tesseract_cmd, settings.ocr_lang, settings.ocr_dpi, settings.ocr_min_confidence_retry)
    pages, _ = process_pdf(doc.path, ocr_options=opts, ocr_workers=1)
    return pages


def val(ext, name):
    fr = ext.fields.get(name)
    return None if fr is None else fr.value


def norm(s) -> str:
    return " ".join(str(s or "").replace(",", " ").replace(".", " ").split()).casefold()


# --------------------------------------------------------------------------- layout heuristics
@pytest.mark.parametrize("name", ["classic.pdf", "modern.pdf", "european.pdf", "india.pdf", "multipage.pdf"])
def test_heuristic_extracts_header_fields(settings, corpus, name):
    doc = corpus[name]
    [ext] = ExtractionService(settings).extract_pages(pdf_pages(settings, doc), name=name)
    lab = doc.label
    assert val(ext, "invoice_number") == lab["invoice_number"]
    assert val(ext, "invoice_date") == date.fromisoformat(lab["invoice_date"])
    assert val(ext, "total") == Decimal(lab["total"])
    assert val(ext, "currency") == lab["currency"]
    assert norm(val(ext, "supplier_name")) == norm(lab["supplier_name"])
    if lab["subtotal"]:
        assert val(ext, "subtotal") == Decimal(lab["subtotal"])
    # evidence links every value back to the page
    ev = ext.fields["total"].evidence
    assert ev is not None and ev.page and ev.bbox and len(ev.bbox) == 4


def test_line_items_and_multipage_continuity(settings, corpus):
    doc = corpus["multipage.pdf"]
    [ext] = ExtractionService(settings).extract_pages(pdf_pages(settings, doc), name="multipage.pdf")
    amounts = [li.amount for li in ext.line_items]
    expected = [Decimal(i["amount"]) for i in doc.label["line_items"]]
    assert amounts == expected  # 40 items spread over several pages, in order
    assert ext.page_start == 1 and ext.page_end and ext.page_end > 1


def test_printed_wrong_total_is_reported_not_corrected(settings, corpus):
    doc = corpus["wrong_total.pdf"]
    [ext] = ExtractionService(settings).extract_pages(pdf_pages(settings, doc), name="wrong_total.pdf")
    assert val(ext, "total") == doc.spec.total  # what the document says, even though it is wrong
    assert val(ext, "subtotal") + (val(ext, "tax") or 0) != val(ext, "total")


def test_multi_invoice_pdf_is_segmented(settings, corpus):
    doc = corpus["batch.pdf"]
    exts = ExtractionService(settings).extract_pages(pdf_pages(settings, doc), name="batch.pdf")
    assert [val(e, "invoice_number") for e in exts] == [s.number for s in doc.specs]
    assert [(e.page_start, e.page_end) for e in exts] == [(1, 1), (2, 2), (3, 3)]


def test_missing_values_are_not_invented(settings, corpus):
    doc = corpus["european.pdf"]  # this layout prints no due date
    [ext] = ExtractionService(settings).extract_pages(pdf_pages(settings, doc), name="european.pdf")
    assert val(ext, "due_date") is None


# --------------------------------------------------------------------------- spreadsheets
def test_ledger_rows_become_records_with_cell_evidence(settings, corpus):
    doc = corpus["ledger.xlsx"]
    sheets, _ = read_spreadsheet(doc.path, "xlsx", max_rows=10_000, max_uncompressed=10**8)
    exts, pages = ExtractionService(settings).extract_sheets(sheets, name="ledger.xlsx")
    ledger = [e for e in exts if e.record_type == "ledger_entry"]
    assert [val(e, "invoice_number") for e in ledger] == [s.number for s in doc.specs]
    assert val(ledger[1], "total") == doc.specs[1].total + Decimal("35.00")
    cell = ledger[0].fields["total"].evidence.cell
    assert cell and cell.startswith("Q1!")
    assert len(pages) == len(sheets)


def test_line_level_csv_groups_invoices(settings, corpus):
    doc = corpus["lines.csv"]
    sheets, _ = read_spreadsheet(doc.path, "csv", max_rows=10_000, max_uncompressed=10**8)
    exts, _ = ExtractionService(settings).extract_sheets(sheets, name="lines.csv")
    assert [val(e, "invoice_number") for e in exts] == [s.number for s in doc.specs]
    for e, s in zip(exts, doc.specs, strict=True):
        assert len(e.line_items) == len(s.items)
        assert val(e, "total") == s.total  # decimal comma parsed correctly


def test_spreadsheet_invoice_layout(settings, corpus):
    doc = corpus["invoice.xlsx"]
    sheets, _ = read_spreadsheet(doc.path, "xlsx", max_rows=10_000, max_uncompressed=10**8)
    exts, _ = ExtractionService(settings).extract_sheets(sheets, name="invoice.xlsx")
    inv = [e for e in exts if val(e, "invoice_number")]
    assert val(inv[0], "invoice_number") == doc.spec.number
    assert val(inv[0], "total") == doc.spec.total


# --------------------------------------------------------------------------- Claude path (fake client)
class _Stream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.msg


class FakeClaude:
    """Mimics client.beta.messages.stream(...) of the Anthropic SDK."""

    def __init__(self, payload=None, *, stop_reason="end_turn", error: Exception | None = None):
        self.calls: list[dict] = []
        self.payload, self.stop_reason, self.error = payload, stop_reason, error
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        msg = SimpleNamespace(
            stop_reason=self.stop_reason, model="claude-opus-5-5",
            usage=SimpleNamespace(input_tokens=1200, output_tokens=300, iterations=None),
            content=[SimpleNamespace(type="thinking", thinking=""),
                     SimpleNamespace(type="text", text=json.dumps(self.payload or {"invoices": []}))],
        )
        return _Stream(msg)


def claude_payload(spec_label: dict, **overrides) -> dict:
    keys = ("invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name",
            "subtotal", "tax", "total", "currency")
    inv = {k: {"value": spec_label[k], "evidence_quote": spec_label[k], "page": 1} for k in keys}
    for k, v in overrides.items():
        inv[k] = {"value": v, "evidence_quote": v, "page": 1}
    inv.update({
        "document_type": "invoice", "page_start": 1, "page_end": 1, "date_ambiguous": False,
        "currency_inferred": False, "tax_lines": [], "notes": [],
        "line_items": [{"description": i["description"], "quantity": i["quantity"], "unit_price": i["unit_price"],
                        "amount": i["amount"], "page": 1} for i in spec_label["line_items"]],
    })
    return {"invoices": [inv]}


@pytest.fixture
def hybrid(settings):
    return settings.model_copy(update={"extraction_mode": "hybrid"})


def test_claude_request_shape(hybrid, settings, corpus):
    doc = corpus["classic.pdf"]
    fake = FakeClaude(claude_payload(doc.label))
    ExtractionService(hybrid, llm_client=fake).extract_pages(pdf_pages(settings, doc), name="classic.pdf")
    [call] = fake.calls
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["output_config"]["effort"] in ("low", "medium", "high", "xhigh", "max")
    assert "thinking" not in call and "temperature" not in call  # adaptive thinking is the model default
    assert call["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in call["betas"]
    assert doc.spec.number in json.dumps(call["messages"])  # the document text is sent


def test_claude_values_are_grounded_and_merged(hybrid, settings, corpus):
    doc = corpus["classic.pdf"]
    fake = FakeClaude(claude_payload(doc.label))
    [ext] = ExtractionService(hybrid, llm_client=fake).extract_pages(pdf_pages(settings, doc), name="classic.pdf")
    assert val(ext, "invoice_number") == doc.spec.number
    assert val(ext, "total") == doc.spec.total
    assert ext.fields["total"].confidence >= 0.9  # both extractors agree
    assert not [f for f in ext.review_flags if f["code"] == "UNGROUNDED_VALUE"]


def test_hallucinated_value_is_withheld(hybrid, settings, corpus):
    doc = corpus["classic.pdf"]
    fake = FakeClaude(claude_payload(doc.label, customer_name="Totally Invented Holdings Ltd", total="99999.99"))
    [ext] = ExtractionService(hybrid, llm_client=fake).extract_pages(pdf_pages(settings, doc), name="classic.pdf")
    flagged = {f["field"] for f in ext.review_flags if f["code"] == "UNGROUNDED_VALUE"}
    assert {"customer_name", "total"} <= flagged
    assert val(ext, "customer_name") != "Totally Invented Holdings Ltd"
    assert val(ext, "total") == doc.spec.total  # the printed value survives, the invented one does not


@pytest.mark.parametrize("stop_reason,code", [("refusal", "LLM_REFUSAL"), ("max_tokens", "LLM_TRUNCATED")])
def test_permanent_llm_failures_fall_back_to_layout_parser(hybrid, settings, corpus, stop_reason, code):
    doc = corpus["modern.pdf"]
    fake = FakeClaude(claude_payload(doc.label), stop_reason=stop_reason)
    [ext] = ExtractionService(hybrid, llm_client=fake).extract_pages(pdf_pages(settings, doc), name="modern.pdf")
    assert val(ext, "invoice_number") == doc.spec.number  # heuristic result kept
    assert any(code in w for w in ext.warnings)


def test_transient_llm_failure_is_retryable(hybrid, settings, corpus):
    import anthropic
    import httpx

    from app.core.errors import TransientError

    doc = corpus["modern.pdf"]
    err = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    fake = FakeClaude(error=err)
    with pytest.raises(TransientError) as exc:
        ExtractionService(hybrid, llm_client=fake).extract_pages(pdf_pages(settings, doc), name="modern.pdf")
    assert exc.value.retryable


def test_invalid_model_json_falls_back(hybrid, settings, corpus):
    doc = corpus["modern.pdf"]
    fake = FakeClaude({"not": "the schema"})
    [ext] = ExtractionService(hybrid, llm_client=fake).extract_pages(pdf_pages(settings, doc), name="modern.pdf")
    assert val(ext, "total") == doc.spec.total
    assert any("LLM_BAD_OUTPUT" in w for w in ext.warnings)


# --------------------------------------------------------------------------- OCR repairs of amounts
def _page(text: str, source: str = "ocr"):
    from app.pipeline.layout import PageContent, lines_from_text

    return PageContent(number=1, width=612, height=792, source=source, lines=lines_from_text(text), ocr_confidence=60.0)


def test_amounts_broken_apart_by_a_poor_scan_are_rebuilt():
    from app.pipeline.extract.heuristic import _spaced_amounts

    assert [v for v, _ in _spaced_amounts("“18, 453, 93.")] == [Decimal("18453.93")]
    assert [v for v, _ in _spaced_amounts("6.    185,15 €")] == [Decimal("6185.15")]
    for text in ("1,344.66", "083.271.36-", "12 05 2024", "Qty 4 85.08 340.32"):
        assert _spaced_amounts(text) == [], text  # intact amounts, dates and table rows are left alone


def test_poor_scan_amounts_are_repaired_only_with_supporting_arithmetic():
    from app.pipeline.extract.heuristic import HeuristicExtractor

    # found in the evaluation: a poor scan broke every separator and lost the tax's first digit
    text = ("INVOICE\nInvoice No: INV-1001\nDate: 18-May-2025\n\n"
            "Subtotal -    “18, 453, 93.\nVAT (20%) -    a 690. 79.\"\nTotal (GBP)    £22, 144, 72.\n")
    ext = HeuristicExtractor().extract([_page(text)])
    got = {k: ext.fields[k].value for k in ("subtotal", "tax", "total")}
    assert got == {"subtotal": Decimal("18453.93"), "tax": Decimal("3690.79"), "total": Decimal("22144.72")}
    for k in got:  # every repair is explained, which raises OCR_CORRECTED and sends the record to review
        assert any("OCR correction" in n for n in ext.fields[k].notes), k

    # the same characters on a digital page are taken as printed: repairs are for OCR only
    ext = HeuristicExtractor().extract([_page(text, source="text")])
    assert ext.fields["total"].value != Decimal("22144.72")
