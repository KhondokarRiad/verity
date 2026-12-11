"""Document processing pipeline, executed by a worker for one queued job.

Stages (each recorded as a processing event with its duration):

    reading -> extracting -> validating -> indexing -> done

Transactions are kept short on purpose: OCR, LLM calls and embedding run
outside any transaction, so the API stays responsive (important for SQLite,
where a write transaction blocks other writers).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.errors import (
    CorruptedFileError,
    NoContentError,
    NotFoundError,
    VerityError,
)
from app.db.models import (
    Document,
    DocumentPage,
    Invoice,
    ProcessingEvent,
    TextChunk,
    ValidationIssue,
)
from app.db.session import session_scope
from app.pipeline import image as image_mod
from app.pipeline import ocr as ocr_mod
from app.pipeline import pdf as pdf_mod
from app.pipeline.detect import detect_file_type
from app.pipeline.extract.service import ExtractionReport, ExtractionService
from app.pipeline.layout import PageContent
from app.pipeline.ocr_pool import OcrOptions
from app.pipeline.spreadsheet import read_spreadsheet
from app.search.index import build_chunks, replace_chunks
from app.services.records import (
    persist_extraction,
    refresh_document_status,
    refresh_touched_documents,
    revalidate,
)
from app.services.storage import LocalStorage
from app.worker import queue as queue_mod

log = logging.getLogger(__name__)

_ocr_lock = threading.Lock()
_ocr_ready: bool | None = None


def _json_safe(value):
    """Round-trip through JSON so library objects (Decimal, IFDRational, numpy scalars) cannot break storage."""
    def default(o):
        try:
            return float(o)
        except (TypeError, ValueError):
            return str(o)

    return json.loads(json.dumps(value, default=default))


def ocr_available() -> bool:
    global _ocr_ready
    with _ocr_lock:
        if _ocr_ready is None:
            s = get_settings()
            ocr_mod.configure(s.tesseract_cmd)
            _ocr_ready = ocr_mod.tesseract_available(s.tesseract_cmd)
            if not _ocr_ready:
                log.warning("Tesseract not available: scanned pages will be reported as unreadable")
        return _ocr_ready


def utcnow() -> datetime:
    return datetime.now(UTC)


class Progress:
    """Throttled progress / event writer."""

    def __init__(self, doc_id: uuid.UUID, job_id: uuid.UUID | None) -> None:
        self.doc_id = doc_id
        self.job_id = job_id
        self.total = 0
        self.done = 0
        self._last = 0.0
        self._stage_t0 = time.perf_counter()

    def event(self, stage: str, message: str, *, level: str = "info", details: dict[str, Any] | None = None,
              duration_ms: int | None = None) -> None:
        with session_scope() as s:
            s.add(ProcessingEvent(document_id=self.doc_id, job_id=self.job_id, stage=stage, level=level,
                                  message=message[:2000], details=details or {}, duration_ms=duration_ms))

    def step_done(self, step: str, next_stage: str, progress: float, message: str, **details: Any) -> None:
        """Record that ``step`` finished (with its duration) and move the document to ``next_stage``."""
        elapsed = int((time.perf_counter() - self._stage_t0) * 1000)
        self._stage_t0 = time.perf_counter()
        with session_scope() as s:
            doc = s.get(Document, self.doc_id)
            if doc is not None:
                doc.stage, doc.progress = next_stage, round(progress, 3)
            s.add(ProcessingEvent(document_id=self.doc_id, job_id=self.job_id, stage=step, level="info",
                                  message=message, details=details, duration_ms=elapsed))

    def on_total(self, n: int) -> None:
        self.total = n
        with session_scope() as s:
            doc = s.get(Document, self.doc_id)
            if doc is not None:
                doc.page_count = n

    def on_page(self, _page: PageContent) -> None:
        self.done += 1
        t = time.perf_counter()
        if t - self._last < 0.75 and self.done < self.total:
            return
        self._last = t
        frac = self.done / max(self.total, 1)
        with session_scope() as s:
            doc = s.get(Document, self.doc_id)
            if doc is not None:
                doc.pages_processed = self.done
                doc.progress = round(0.03 + 0.67 * frac, 3)


def _page_row(doc_id: uuid.UUID, p: PageContent) -> DocumentPage:
    return DocumentPage(
        document_id=doc_id, page_number=p.number, source=p.source, label=p.label, text=p.text[:1_000_000],
        width=p.width, height=p.height, ocr_confidence=p.ocr_confidence, word_count=p.word_count,
        duration_ms=p.duration_ms, error=p.error, meta=p.meta or {},
    )


def process_document(document_id: uuid.UUID, job_id: uuid.UUID | None = None, *, attempt: int = 1,
                     llm_client: Any | None = None) -> str:
    """Process one document end to end. Returns the final document status.

    Permanent input errors mark the document ``failed``; transient errors are
    re-raised so the job queue can retry them.
    """
    settings = get_settings()
    storage = LocalStorage(settings.storage_dir)
    t_start = time.perf_counter()
    progress = Progress(document_id, job_id)

    with session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            raise NotFoundError(f"document {document_id} not found")
        doc.status, doc.stage, doc.progress = "processing", "reading", 0.02
        doc.started_at, doc.completed_at = utcnow(), None
        doc.error_code = doc.error_message = None
        doc.pages_processed = 0
        # reprocessing: drop previous derived data (the audit trail in `corrections` is kept)
        s.execute(delete(TextChunk).where(TextChunk.document_id == document_id))
        s.execute(delete(ValidationIssue).where(ValidationIssue.document_id == document_id))
        s.execute(delete(Invoice).where(Invoice.document_id == document_id))
        s.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
        path = storage.path(doc.storage_key)
        filename, sha256 = doc.filename, doc.sha256
        s.add(ProcessingEvent(document_id=document_id, job_id=job_id, stage="started", level="info",
                              message=f"processing started (attempt {attempt})", details={"attempt": attempt}))

    try:
        status = _run(document_id, path, filename, sha256, settings, progress, llm_client)
    except VerityError as exc:
        if exc.retryable:
            raise
        mark_failed(document_id, job_id, exc.code, exc.message, details=exc.details)
        return "failed"
    total_ms = int((time.perf_counter() - t_start) * 1000)
    with session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is not None:
            doc.processing_ms = total_ms
    log.info("document %s processed in %d ms -> %s", document_id, total_ms, status)
    return status


def _run(document_id: uuid.UUID, path: Path, filename: str, sha256: str, settings, progress: Progress,
         llm_client: Any | None) -> str:
    detected = detect_file_type(path, filename)
    opts = OcrOptions(settings.tesseract_cmd, settings.ocr_lang, settings.ocr_dpi, settings.ocr_min_confidence_retry)
    has_ocr = ocr_available()
    image_mod.set_pixel_limit(settings.max_image_pixels)
    report = ExtractionReport(ExtractionService(settings, llm_client=llm_client).mode)
    sheets = None
    t0 = time.perf_counter()

    if detected.file_type == "pdf":
        pages, meta = pdf_mod.process_pdf(path, ocr_options=opts, ocr_workers=settings.ocr_workers,
                                          min_chars=settings.pdf_text_min_chars, max_pages=settings.max_pdf_pages,
                                          ocr_available=has_ocr, on_page=progress.on_page, on_total=progress.on_total)
    elif detected.file_type == "image":
        pages, meta = image_mod.process_image(path, ocr_options=opts, ocr_workers=settings.ocr_workers,
                                              ocr_available=has_ocr, on_page=progress.on_page,
                                              on_total=progress.on_total)
    else:
        sheets, meta = read_spreadsheet(path, detected.file_type, max_rows=settings.max_spreadsheet_rows,
                                        max_uncompressed=settings.max_zip_uncompressed_mb * 1024 * 1024)
        pages = []
    read_ms = int((time.perf_counter() - t0) * 1000)

    service = ExtractionService(settings, llm_client=llm_client)
    if sheets is not None:
        progress.step_done("read", "extracting", 0.6, f"read {len(sheets)} sheet(s)", sheets=meta.get("sheets"))
        extractions, pages = service.extract_sheets(sheets, name=filename, report=report)
    else:
        ocr_pages = [p for p in pages if p.source == "ocr"]
        failed = [p for p in pages if p.source == "failed"]
        progress.step_done("read", "extracting", 0.72,
                           f"read {len(pages)} page(s): {len(pages) - len(ocr_pages) - len(failed)} digital, "
                           f"{len(ocr_pages)} OCR, {len(failed)} unreadable", read_ms=read_ms)
        if pages and not any(p.lines for p in pages) and meta.get("repaired"):
            raise CorruptedFileError("The PDF is damaged (truncated or corrupted); no readable content could be "
                                     "recovered from it.", details={"pages": len(pages)})
        if pages and not any(p.lines for p in pages):
            raise NoContentError("No readable text was found in the document (all pages empty or unreadable).",
                                 details={"pages": len(pages), "ocr_available": has_ocr})
        by_no = {p.number: p for p in pages}

        def image_provider(page_no: int) -> bytes | None:
            p = by_no.get(page_no)
            m = (p.meta or {}) if p else {}
            renderer = pdf_mod.render_preview if detected.file_type == "pdf" else image_mod.render_preview
            return renderer(path, page_no, max_width=1568, rotation=int(m.get("rotation") or 0),
                            skew=float(m.get("skew") or 0.0))

        extractions = service.extract_pages(pages, name=filename, image_provider=image_provider, report=report)

    # ---- persist pages + doc metadata ------------------------------------
    ocr_conf = [p.ocr_confidence for p in pages if p.source == "ocr" and p.ocr_confidence is not None]
    with session_scope() as s:
        doc = s.get(Document, document_id)
        assert doc is not None
        doc.file_type, doc.mime_type = detected.file_type, detected.mime
        doc.page_count = len(pages)
        doc.pages_processed = len(pages)
        doc.ocr_page_count = len(ocr_conf)
        doc.avg_ocr_confidence = round(sum(ocr_conf) / len(ocr_conf), 2) if ocr_conf else None
        doc.extraction_mode = service.mode
        doc_meta = dict(doc.meta or {})
        doc_meta.update({"file": _json_safe({k: v for k, v in meta.items() if k != "sheets"}) | {"format": detected.format},
                         "sheets": meta.get("sheets"), "extension_mismatch": detected.extension_mismatch})
        doc.meta = doc_meta
        s.add_all([_page_row(document_id, p) for p in pages])
    progress.step_done("extract", "validating", 0.85,
                       f"extracted {len(extractions)} record(s) from {len(report.segments)} segment(s) "
                       f"({report.mode})", segments=len(report.segments), llm_calls=len(report.llm_calls))

    # ---- persist invoices + validate -------------------------------------
    with session_scope() as s:
        doc = s.get(Document, document_id)
        assert doc is not None
        page_rows = list(s.scalars(select(DocumentPage).where(DocumentPage.document_id == document_id)))
        invoices = [persist_extraction(s, doc, e, i) for i, e in enumerate(extractions)]
        s.flush()
        for inv in invoices:
            revalidate(s, inv, pages=page_rows)
        refresh_touched_documents(s, skip={document_id})  # earlier documents affected by cross-checks
        _document_issues(s, doc, page_rows, invoices, sha256)
        doc_meta = dict(doc.meta or {})
        doc_meta["extraction"] = report.to_dict()
        doc.meta = doc_meta
        invoice_snapshot = invoices
        page_texts = [(p.page_number, p.text) for p in page_rows]

    n_issues = sum(len(i.review_reasons or []) for i in invoice_snapshot)
    progress.step_done("validate", "indexing", 0.93, f"validated {len(invoice_snapshot)} record(s): {n_issues} "
                       "issue(s), duplicates and cross-document checks done")
    rows = build_chunks(document_id, filename, page_texts, invoice_snapshot, settings)

    progress.step_done("index", "finishing", 0.98, f"indexed {len(rows)} search chunk(s)")
    with session_scope() as s:
        replace_chunks(s, document_id, rows)
        deferred = sum(1 for r in rows if r.embedding is None)
        if deferred:
            queue_mod.enqueue(s, kind=queue_mod.EMBED_CHUNKS, document_id=document_id, priority=-10,
                              payload={"chunks": deferred})
        doc = s.get(Document, document_id)
        assert doc is not None
        doc.status = "completed"
        refresh_document_status(s, doc)
        doc.stage, doc.progress, doc.completed_at = "done", 1.0, utcnow()
        n_review = sum(1 for i in invoice_snapshot if i.status == "needs_review")
        s.add(ProcessingEvent(
            document_id=document_id, job_id=progress.job_id, stage="done", level="info",
            message=f"{len(invoice_snapshot)} record(s) extracted, {n_review} flagged for review",
            details={"records": len(invoice_snapshot), "needs_review": n_review, "chunks": len(rows),
                     "deferred_embeddings": deferred},
        ))
        return doc.status


def _document_issues(s, doc: Document, pages: list[DocumentPage], invoices: list[Invoice], sha256: str) -> None:
    def add(code: str, severity: str, message: str) -> None:
        s.add(ValidationIssue(document_id=doc.id, invoice_id=None, code=code, severity=severity, message=message))

    earlier = s.scalars(select(Document).where(Document.sha256 == sha256, Document.id != doc.id,
                                               Document.created_at < doc.created_at)
                        .order_by(Document.created_at).limit(1)).first()
    doc.duplicate_of_id = earlier.id if earlier else None
    if earlier:
        add("DUPLICATE_FILE", "warning", f"This exact file was already uploaded as '{earlier.filename}' "
                                         f"on {earlier.created_at:%Y-%m-%d %H:%M} UTC.")
    failed = [p.page_number for p in pages if p.source == "failed"]
    if failed:
        shown = ", ".join(map(str, failed[:20])) + ("..." if len(failed) > 20 else "")
        add("PARTIAL_DOCUMENT", "warning", f"{len(failed)} page(s) could not be read: {shown}.")
    if not invoices:
        add("NO_INVOICE_FOUND", "warning", "No invoice data was found in this document.")


def mark_failed(document_id: uuid.UUID, job_id: uuid.UUID | None, code: str, message: str,
                details: dict[str, Any] | None = None) -> None:
    with session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            return
        doc.status, doc.stage, doc.error_code, doc.error_message = "failed", "failed", code, message[:2000]
        doc.completed_at = utcnow()
        s.add(ProcessingEvent(document_id=document_id, job_id=job_id, stage="failed", level="error",
                              message=f"{code}: {message}"[:2000], details=details or {}))


def mark_retrying(document_id: uuid.UUID, job_id: uuid.UUID | None, code: str, message: str) -> None:
    with session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            return
        doc.status, doc.stage, doc.error_code, doc.error_message = "queued", "retry_scheduled", code, message[:2000]
        s.add(ProcessingEvent(document_id=document_id, job_id=job_id, stage="retry", level="warning",
                              message=f"{code}: {message} - retry scheduled"[:2000]))
