"""Extraction orchestration for one document.

pages --> segments (one per invoice) --> layout extractor (always, fast, offline)
                                     --> Claude extractor (when enabled, concurrently)
                                     --> grounding  --> ensemble --> InvoiceExtraction[]
sheets --> ledger / line-level tables --> ledger extractor
       --> form-like sheets          --> same page pipeline as PDFs
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from app.core.errors import LLMError
from app.pipeline.extract.base import InvoiceExtraction
from app.pipeline.extract.ensemble import combine, same_value
from app.pipeline.extract.grounding import Grounder, ground_extraction
from app.pipeline.extract.heuristic import HeuristicExtractor
from app.pipeline.extract.ledger import LedgerExtractor, detect_table
from app.pipeline.extract.llm import ClaudeExtractor, LLMCallInfo
from app.pipeline.extract.segment import segment_document
from app.pipeline.layout import PageContent
from app.pipeline.spreadsheet import SheetTable, sheet_to_page

log = logging.getLogger(__name__)

ImageProvider = Callable[[int], bytes | None]


@dataclass
class ExtractionReport:
    mode: str
    segments: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "segments": self.segments, "llm_calls": self.llm_calls, "warnings": self.warnings}


class ExtractionService:
    def __init__(self, settings, *, llm_client: Any | None = None) -> None:
        self.settings = settings
        self.mode = settings.effective_extraction_mode
        if llm_client is not None and settings.extraction_mode != "heuristic":
            self.mode = "hybrid" if settings.extraction_mode in ("auto", "hybrid") else settings.extraction_mode
        self.llm = ClaudeExtractor(settings, client=llm_client) if self.mode in ("llm", "hybrid") else None

    # ------------------------------------------------------------------ #
    def extract_pages(
        self,
        pages: list[PageContent],
        *,
        name: str | None = None,
        image_provider: ImageProvider | None = None,
        report: ExtractionReport | None = None,
    ) -> list[InvoiceExtraction]:
        report = report or ExtractionReport(self.mode)
        segments = segment_document(pages)
        work: list[tuple[list[PageContent], InvoiceExtraction]] = []
        for seg in segments:
            usable = [p for p in seg.pages if p.lines]
            report.segments.append({"pages": [seg.page_start, seg.page_end], "reason": seg.reason,
                                    "invoice_number_hint": seg.invoice_number})
            if not usable:
                report.warnings.append(f"pages {seg.page_start}-{seg.page_end}: no readable text")
                continue
            heur = HeuristicExtractor().extract(usable)
            heur.page_start, heur.page_end = seg.page_start, seg.page_end
            if not _looks_like_invoice(heur):
                report.warnings.append(f"pages {seg.page_start}-{seg.page_end}: no invoice fields found")
            work.append((usable, heur))
        # cover / terms / summary pages inside a batch: keep only when nothing else looks like an invoice
        if any(_looks_like_invoice(h) for _, h in work):
            work = [(u, h) for u, h in work if _looks_like_invoice(h)]
        else:
            # nothing readable as an invoice: keep a record for manual entry only when the text at least
            # talks like a financial document (e.g. a badly scanned invoice), not for letters or reports
            kept = [(u, h) for u, h in work if _invoice_vocabulary(u)]
            if len(kept) < len(work):
                report.warnings.append(f"{len(work) - len(kept)} segment(s) contain no invoice content")
            work = kept

        if self.llm is None or not work:
            return [h for _, h in work]

        def run(item: tuple[list[PageContent], InvoiceExtraction]):
            usable, _ = item
            images = self._images(usable, image_provider)
            return self.llm.extract(usable, name=name, images=images)

        workers = max(1, min(self.settings.llm_concurrency, len(work)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="llm") as pool:
            futures = [pool.submit(run, item) for item in work]
            outcomes = []
            for fut in futures:
                try:
                    outcomes.append(fut.result())
                except LLMError as exc:  # permanent: fall back to the layout parser for this segment
                    outcomes.append(exc)
                # TransientError propagates: the job is retried with backoff

        results: list[InvoiceExtraction] = []
        for (usable, heur), outcome in zip(work, outcomes, strict=True):
            if isinstance(outcome, LLMError):
                heur.warnings.append(f"AI extraction unavailable ({outcome.code}): {outcome.message}")
                heur.review_flags.append({"code": "AI_UNAVAILABLE", "severity": "info", "field": None,
                                          "message": f"AI extraction failed ({outcome.code}); "
                                                     "values come from the layout parser only."})
                report.llm_calls.append({"pages": [heur.page_start, heur.page_end], "error": outcome.code})
                results.append(heur)
                continue
            llm_invoices, info = outcome
            report.llm_calls.append({"pages": [heur.page_start, heur.page_end], **info.to_dict()})
            grounder = Grounder(usable)
            grounded = [ground_extraction(e, grounder) for e in llm_invoices]
            results.extend(self._merge(heur, grounded, info))
        return results

    def _merge(self, heur: InvoiceExtraction, grounded: list[InvoiceExtraction], info: LLMCallInfo) -> list[InvoiceExtraction]:
        if self.mode == "llm":
            out = grounded or [heur]
            for e in out:
                e.method = "llm" if e is not heur else e.method
            return out
        if not grounded:
            heur.warnings.append("AI found no invoice in this segment")
            return [heur]
        if len(grounded) == 1:
            return [combine(heur, grounded[0])]
        # the model split the segment into several invoices: pair the layout result with the matching one
        out: list[InvoiceExtraction] = []
        paired = False
        for g in grounded:
            if not paired and same_value("invoice_number", heur.get("invoice_number"), g.get("invoice_number")):
                out.append(combine(heur, g))
                paired = True
            else:
                out.append(g)
        return out

    def _images(self, pages: list[PageContent], provider: ImageProvider | None) -> list[tuple[int, bytes]]:
        s = self.settings
        if provider is None or len(pages) > s.llm_vision_max_pages:
            return []
        ocr = [p for p in pages if p.source == "ocr"]
        if not ocr or all((p.ocr_confidence or 0) >= s.llm_vision_ocr_threshold for p in ocr):
            return []
        out: list[tuple[int, bytes]] = []
        for p in ocr:
            try:
                img = provider(p.number)
            except Exception:  # noqa: BLE001 - images are an optional aid
                img = None
            if img:
                out.append((p.number, img))
        return out

    # ------------------------------------------------------------------ #
    def extract_sheets(
        self, sheets: list[SheetTable], *, name: str | None = None, report: ExtractionReport | None = None,
    ) -> tuple[list[InvoiceExtraction], list[PageContent]]:
        """Returns extractions plus one PageContent per sheet (for storage / search / preview)."""
        report = report or ExtractionReport(self.mode)
        results: list[InvoiceExtraction] = []
        pages: list[PageContent] = []
        form_pages: list[PageContent] = []
        for idx, sheet in enumerate(sheets):
            page = sheet_to_page(sheet, idx + 1)
            pages.append(page)
            if not page.lines:
                continue
            layout = detect_table(sheet)
            if layout is not None:
                found = LedgerExtractor().extract(sheet, layout, idx + 1)
                report.segments.append({"pages": [idx + 1, idx + 1], "reason": f"{layout.kind} table in sheet "
                                        f"'{sheet.name}' (header row {layout.header_row + 1})", "records": len(found)})
                results.extend(found)
            else:
                form_pages.append(page)
        for page in form_pages:
            found = self.extract_pages([page], name=name, report=report)
            for f in found:
                f.source_ref = page.label
            results.extend(found)
        if any(_looks_like_invoice(r) for r in results):
            dropped = [r for r in results if not _looks_like_invoice(r)]
            if dropped:
                report.warnings.append(f"{len(dropped)} sheet(s) without invoice data ignored")
            results = [r for r in results if _looks_like_invoice(r)]
        return results, pages


_INVOICE_WORDS = re.compile(
    r"(?i)\b(invoice|receipt|bill(?:ed)?\s+to|tax\s+invoice|credit\s+note|statement\s+of\s+account|rechnung|facture|"
    r"factura|fattura|amount\s+(?:due|payable)|balance\s+due|grand\s+total|sub\s*-?\s*total|total\s+due|vat|gst)\b")


def _invoice_vocabulary(pages: list[PageContent]) -> bool:
    return any(_INVOICE_WORDS.search(line.text) for p in pages for line in p.lines)


def _looks_like_invoice(ext: InvoiceExtraction) -> bool:
    keys = {k for k, v in ext.fields.items() if v.present and k != "currency"}
    return bool(keys & {"invoice_number", "total", "subtotal"}) or len(ext.line_items) > 0
