"""Document upload, status, results, page images and reprocessing."""

from __future__ import annotations

import logging
import re
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import CurrentUser, admin, reviewer, viewer
from app.api.routes.stats import KINDS, window_start
from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailed, VerityError
from app.db.models import (
    Correction,
    Document,
    DocumentPage,
    Invoice,
    Job,
    ProcessingEvent,
    User,
    ValidationIssue,
)
from app.db.session import get_read_db, session_scope
from app.pipeline import image as image_mod
from app.pipeline import pdf as pdf_mod
from app.pipeline.detect import ALLOWED_EXTENSIONS, detect_file_type
from app.schemas.api import (
    CorrectionOut,
    DocumentDetailOut,
    DocumentOut,
    DocumentStatusOut,
    EventOut,
    HistoryOut,
    InvoiceOut,
    IssueOut,
    JobOut,
    PageOf,
    PageOut,
    UploadOut,
    UploadRejected,
)
from app.services.serialize import invoice_out, invoice_result_json
from app.services.storage import LocalStorage
from app.worker import queue

log = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])

_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f<>:\"/\\|?*]+")


def _storage() -> LocalStorage:
    return LocalStorage(get_settings().storage_dir)


def safe_filename(name: str | None) -> str:
    base = Path((name or "upload").replace("\\", "/")).name
    base = _UNSAFE_NAME.sub("_", base).strip(" .") or "upload"
    if len(base) > 200:
        stem, dot, ext = base.rpartition(".")
        base = (stem[: 190] + dot + ext[:9]) if dot else base[:200]
    return base


def _get_doc(db: Session, document_id: uuid.UUID) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found.")
    return doc


# --------------------------------------------------------------------------- upload
@router.post("", status_code=202, response_model=UploadOut,
             summary="Upload one or more documents (PDF, JPG, PNG, TIFF, XLSX, XLS, CSV) for background processing")
def upload_documents(files: list[UploadFile] = File(..., description="Files to process"),
                     user: CurrentUser = Depends(reviewer)) -> UploadOut:
    s = get_settings()
    if len(files) > s.max_files_per_upload:
        raise ValidationFailed(f"Too many files in one upload (max {s.max_files_per_upload}).")
    storage = _storage()
    accepted: list[dict[str, Any]] = []
    rejected: list[UploadRejected] = []
    for f in files:
        name = safe_filename(f.filename)
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            rejected.append(UploadRejected(filename=name, code="UNSUPPORTED_FILE_TYPE",
                                           message=f"'{ext or 'no extension'}' files are not supported. Allowed: "
                                                   + ", ".join(sorted(e.lstrip('.') for e in ALLOWED_EXTENSIONS))))
            continue
        try:
            key, size, sha = storage.save_stream(f.file, ext.lstrip("."), s.max_upload_bytes)
        except VerityError as exc:
            rejected.append(UploadRejected(filename=name, code=exc.code, message=exc.message))
            continue
        finally:
            f.file.close()
        item: dict[str, Any] = {"name": name, "key": key, "size": size, "sha": sha}
        try:
            det = detect_file_type(storage.path(key), name)
            item.update(file_type=det.file_type, mime=det.mime)
        except VerityError as exc:
            if exc.code in ("UNSUPPORTED_FILE_TYPE", "EMPTY_FILE"):
                storage.delete(key)
                rejected.append(UploadRejected(filename=name, code=exc.code, message=exc.message))
                continue
            # corrupted / encrypted: keep a failed record so it shows up in history and metrics
            item.update(file_type=_type_from_ext(ext), mime="application/octet-stream",
                        error=(exc.code, exc.message))
        accepted.append(item)

    if not accepted:
        raise ValidationFailed("None of the uploaded files could be accepted.",
                               details={"rejected": [r.model_dump() for r in rejected]})
    docs_out: list[DocumentOut] = []
    try:
        with session_scope() as db:
            for item in accepted:
                doc = Document(filename=item["name"], file_type=item["file_type"], mime_type=item["mime"],
                               size_bytes=item["size"], sha256=item["sha"], storage_key=item["key"],
                               status="queued", stage="queued", uploaded_by_id=user.id, meta={})
                db.add(doc)
                db.flush()
                if "error" in item:
                    code, msg = item["error"]
                    doc.status, doc.stage, doc.error_code, doc.error_message = "failed", "failed", code, msg
                    db.add(ProcessingEvent(document_id=doc.id, stage="failed", level="error",
                                           message=f"{code}: {msg}", details={}))
                else:
                    db.add(ProcessingEvent(document_id=doc.id, stage="uploaded", level="info",
                                           message=f"uploaded by {user.email} ({item['size']:,} bytes)",
                                           details={"size": item["size"], "sha256": item["sha"]}))
                    queue.enqueue(db, kind=queue.PROCESS_DOCUMENT, document_id=doc.id,
                                  max_attempts=s.job_max_attempts)
                db.flush()
                docs_out.append(DocumentOut.model_validate(doc))
    except Exception:
        for item in accepted:
            storage.delete(item["key"])
        raise
    return UploadOut(documents=docs_out, rejected=rejected)


def _type_from_ext(ext: str) -> str:
    return {".pdf": "pdf", ".xlsx": "xlsx", ".xlsm": "xlsx", ".xls": "xls", ".csv": "csv", ".tsv": "csv",
            ".txt": "csv"}.get(ext, "image")


# --------------------------------------------------------------------------- listing / status
@router.get("", response_model=PageOf[DocumentOut], summary="List documents")
def list_documents(
    status: str | None = Query(None, description="queued|processing|completed|needs_review|failed|active"),
    file_type: str | None = Query(None, description="pdf|image|xlsx|xls|csv"),
    kind: Literal["pdf", "image", "spreadsheet"] | None = Query(
        None, description="pdf|image|spreadsheet (xlsx, xls and csv), as on the dashboard"),
    days: int | None = Query(None, ge=1, le=3650, description="Uploaded in the last N calendar days, today included"),
    q: str | None = Query(None, max_length=200, description="Filename contains"),
    page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200),
    sort: Literal["newest", "oldest", "name", "status", "size"] = "newest",
    _: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db),
) -> PageOf[DocumentOut]:
    stmt = select(Document)
    if status == "active":
        stmt = stmt.where(Document.status.in_(("queued", "processing")))
    elif status:
        stmt = stmt.where(Document.status == status)
    if file_type:
        stmt = stmt.where(Document.file_type == file_type)
    if kind:
        stmt = stmt.where(Document.file_type.in_(KINDS[kind]))
    if days:
        stmt = stmt.where(Document.created_at >= window_start(days))
    if q:
        stmt = stmt.where(Document.filename.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {"newest": Document.created_at.desc(), "oldest": Document.created_at.asc(),
             "name": Document.filename.asc(), "status": Document.status.asc(), "size": Document.size_bytes.desc()}[sort]
    rows = db.scalars(stmt.order_by(order, Document.id).offset((page - 1) * page_size).limit(page_size)).all()
    return PageOf[DocumentOut](items=[DocumentOut.model_validate(d) for d in rows], total=total, page=page,
                               page_size=page_size)


@router.get("/status", response_model=list[DocumentStatusOut],
            summary="Processing status of several documents at once (for progress polling)")
def batch_status(ids: str = Query(..., description="Comma-separated document ids (max 200)"),
                 _: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db)) -> list[DocumentStatusOut]:
    try:
        wanted = [uuid.UUID(x) for x in ids.split(",") if x.strip()][:200]
    except ValueError as exc:
        raise ValidationFailed("ids must be comma-separated UUIDs") from exc
    rows = db.scalars(select(Document).where(Document.id.in_(wanted))).all() if wanted else []
    return [DocumentStatusOut.model_validate(d) for d in rows]


@router.get("/{document_id}", response_model=DocumentDetailOut, summary="Document metadata and document-level issues")
def get_document(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                 db: Session = Depends(get_read_db)) -> DocumentDetailOut:
    doc = _get_doc(db, document_id)
    out = DocumentDetailOut.model_validate(doc)
    if doc.uploaded_by_id:
        u = db.get(User, doc.uploaded_by_id)
        out.uploaded_by_email = u.email if u else None
    issues = db.scalars(select(ValidationIssue).where(ValidationIssue.document_id == doc.id,
                                                      ValidationIssue.invoice_id.is_(None))).all()
    out.document_issues = [IssueOut.model_validate(i) for i in issues]
    return out


@router.get("/{document_id}/status", response_model=DocumentStatusOut, summary="Processing status and progress")
def document_status(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                    db: Session = Depends(get_read_db)) -> DocumentStatusOut:
    return DocumentStatusOut.model_validate(_get_doc(db, document_id))


@router.get("/{document_id}/invoices", response_model=list[InvoiceOut],
            summary="Extracted records of a document, with provenance, line items and validation issues")
def document_invoices(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                      db: Session = Depends(get_read_db)) -> list[InvoiceOut]:
    doc = _get_doc(db, document_id)
    invs = db.scalars(select(Invoice).where(Invoice.document_id == doc.id).order_by(Invoice.sequence)
                      .options(selectinload(Invoice.line_items), selectinload(Invoice.issues))).all()
    return [invoice_out(db, inv, doc.filename) for inv in invs]


@router.get("/{document_id}/results", summary="Structured JSON extraction result (values, line items, issues)")
def document_results(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                     db: Session = Depends(get_read_db)) -> dict[str, Any]:
    doc = _get_doc(db, document_id)
    invs = db.scalars(select(Invoice).where(Invoice.document_id == doc.id).order_by(Invoice.sequence)
                      .options(selectinload(Invoice.line_items), selectinload(Invoice.issues))).all()
    doc_issues = db.scalars(select(ValidationIssue).where(ValidationIssue.document_id == doc.id,
                                                          ValidationIssue.invoice_id.is_(None))).all()
    return {
        "document": {"id": str(doc.id), "filename": doc.filename, "file_type": doc.file_type, "status": doc.status,
                     "page_count": doc.page_count, "processing_ms": doc.processing_ms,
                     "extraction_mode": doc.extraction_mode, "error_code": doc.error_code,
                     "error_message": doc.error_message,
                     "issues": [{"code": i.code, "severity": i.severity, "message": i.message} for i in doc_issues]},
        "records": [invoice_result_json(inv) for inv in invs],
    }


@router.get("/{document_id}/pages", response_model=list[PageOut], summary="Per-page extraction details (no text)")
def list_pages(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
               db: Session = Depends(get_read_db)) -> list[PageOut]:
    _get_doc(db, document_id)
    pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == document_id)
                       .order_by(DocumentPage.page_number)).all()
    out = []
    for p in pages:
        po = PageOut.model_validate(p)
        po.text = None
        out.append(po)
    return out


@router.get("/{document_id}/pages/{page_number}", response_model=PageOut, summary="One page with its extracted text")
def get_page(document_id: uuid.UUID, page_number: int, _: CurrentUser = Depends(viewer),
             db: Session = Depends(get_read_db)) -> PageOut:
    p = db.scalar(select(DocumentPage).where(DocumentPage.document_id == document_id,
                                            DocumentPage.page_number == page_number))
    if p is None:
        raise NotFoundError("Page not found.")
    return PageOut.model_validate(p)


class _PreviewCache:
    def __init__(self, size: int = 48) -> None:
        self.size = size
        self.data: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            v = self.data.get(key)
            if v is not None:
                self.data.move_to_end(key)
            return v

    def put(self, key, value: bytes) -> None:
        with self.lock:
            self.data[key] = value
            self.data.move_to_end(key)
            while len(self.data) > self.size:
                self.data.popitem(last=False)


_previews = _PreviewCache()


@router.get("/{document_id}/pages/{page_number}/image", summary="Page preview image (JPEG), aligned with evidence boxes",
            responses={200: {"content": {"image/jpeg": {}}}})
def page_image(document_id: uuid.UUID, page_number: int, request: Request,
               width: int = Query(1400, ge=200, le=2400), _: CurrentUser = Depends(viewer),
               db: Session = Depends(get_read_db)) -> Response:
    doc = _get_doc(db, document_id)
    if doc.file_type not in ("pdf", "image"):
        raise NotFoundError("Spreadsheets have no page images.", code="NO_PAGE_IMAGE")
    p = db.scalar(select(DocumentPage).where(DocumentPage.document_id == document_id,
                                            DocumentPage.page_number == page_number))
    meta = (p.meta or {}) if p else {}
    rotation, skew = int(meta.get("rotation") or 0), float(meta.get("skew") or 0.0)
    etag = f'"{doc.sha256[:16]}-{page_number}-{width}-{rotation}-{skew:.2f}"'
    headers = {"Cache-Control": "private, max-age=86400", "ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    key = (str(document_id), page_number, width)
    data = _previews.get(key)
    if data is None:
        path = _storage().path(doc.storage_key)
        renderer = pdf_mod.render_preview if doc.file_type == "pdf" else image_mod.render_preview
        try:
            data = renderer(path, page_number, max_width=width, rotation=rotation, skew=skew)
        except VerityError:
            raise
        except Exception as exc:
            raise NotFoundError(f"Page {page_number} cannot be rendered.", code="PAGE_RENDER_FAILED") from exc
        if not data:
            raise NotFoundError(f"Page {page_number} cannot be rendered.", code="PAGE_RENDER_FAILED")
        _previews.put(key, data)
    return Response(content=data, media_type="image/jpeg", headers=headers)


_sheet_cache: OrderedDict[str, list] = OrderedDict()
_sheet_lock = threading.Lock()


def _sheets_for(doc: Document) -> list:
    from app.pipeline.spreadsheet import read_spreadsheet

    key = f"{doc.id}:{doc.sha256}"
    with _sheet_lock:
        if key in _sheet_cache:
            _sheet_cache.move_to_end(key)
            return _sheet_cache[key]
    s = get_settings()
    sheets, _ = read_spreadsheet(_storage().path(doc.storage_key), doc.file_type, max_rows=s.max_spreadsheet_rows,
                                 max_uncompressed=s.max_zip_uncompressed_mb * 1024 * 1024)
    with _sheet_lock:
        _sheet_cache[key] = sheets
        while len(_sheet_cache) > 4:
            _sheet_cache.popitem(last=False)
    return sheets


@router.get("/{document_id}/pages/{page_number}/cells",
            summary="Spreadsheet page as a cell grid (a window of rows), for evidence highlighting")
def sheet_cells(document_id: uuid.UUID, page_number: int, start: int = Query(0, ge=0),
                limit: int = Query(200, ge=1, le=1000), _: CurrentUser = Depends(viewer),
                db: Session = Depends(get_read_db)) -> dict[str, Any]:
    doc = _get_doc(db, document_id)
    if doc.file_type not in ("xlsx", "xls", "csv"):
        raise NotFoundError("Only spreadsheets have cell grids.", code="NOT_A_SPREADSHEET")
    sheets = _sheets_for(doc)
    if not 1 <= page_number <= len(sheets):
        raise NotFoundError("Sheet not found.")
    sh = sheets[page_number - 1]
    rows = sh.rows[start:start + limit]
    return {"name": sh.name, "n_rows": sh.n_rows, "n_cols": sh.n_cols, "start": start, "truncated": sh.truncated,
            "rows": rows}


@router.get("/{document_id}/text", summary="Full extracted text, page by page")
def document_text(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                  db: Session = Depends(get_read_db)) -> dict[str, Any]:
    _get_doc(db, document_id)
    pages = db.execute(select(DocumentPage.page_number, DocumentPage.label, DocumentPage.source,
                              DocumentPage.ocr_confidence, DocumentPage.text)
                       .where(DocumentPage.document_id == document_id).order_by(DocumentPage.page_number)).all()
    return {"pages": [{"page": r[0], "label": r[1], "source": r[2], "ocr_confidence": r[3], "text": r[4]}
                      for r in pages]}


@router.get("/{document_id}/file", summary="Download the original file")
def download_file(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                  db: Session = Depends(get_read_db)) -> FileResponse:
    doc = _get_doc(db, document_id)
    path = _storage().path(doc.storage_key)
    if not path.exists():
        raise NotFoundError("The stored file is missing.", code="FILE_MISSING")
    return FileResponse(path, filename=doc.filename, media_type="application/octet-stream",
                        content_disposition_type="attachment",
                        headers={"Content-Security-Policy": "sandbox; default-src 'none'"})


@router.get("/{document_id}/history", response_model=HistoryOut,
            summary="Processing history: pipeline events, jobs (attempts, errors) and manual corrections")
def document_history(document_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                     db: Session = Depends(get_read_db)) -> HistoryOut:
    doc = _get_doc(db, document_id)
    events = db.scalars(select(ProcessingEvent).where(ProcessingEvent.document_id == doc.id)
                        .order_by(ProcessingEvent.created_at, ProcessingEvent.id).limit(2000)).all()
    jobs = db.scalars(select(Job).where(Job.document_id == doc.id).order_by(Job.created_at)).all()
    corr = db.scalars(select(Correction).where(Correction.document_id == doc.id)
                      .order_by(Correction.created_at, Correction.id)).all()
    return HistoryOut(events=[EventOut.model_validate(e) for e in events],
                      jobs=[JobOut.model_validate(j) for j in jobs],
                      corrections=[CorrectionOut.model_validate(c) for c in corr])


# --------------------------------------------------------------------------- actions
@router.post("/{document_id}/reprocess", status_code=202, response_model=DocumentOut,
             summary="Re-run the pipeline (e.g. after a failure or a configuration change)")
def reprocess_document(document_id: uuid.UUID, user: CurrentUser = Depends(reviewer)) -> DocumentOut:
    s = get_settings()
    with session_scope() as db:
        doc = _get_doc(db, document_id)
        active = db.scalar(select(func.count(Job.id)).where(Job.document_id == doc.id, Job.kind == queue.PROCESS_DOCUMENT,
                                                             Job.status.in_(("queued", "running"))))
        if active:
            raise ConflictError("This document is already queued or being processed.", code="ALREADY_QUEUED")
        doc.status, doc.stage, doc.progress = "queued", "queued", 0.0
        doc.error_code = doc.error_message = None
        db.add(ProcessingEvent(document_id=doc.id, stage="reprocess", level="info",
                               message=f"reprocessing requested by {user.email}", details={}))
        queue.enqueue(db, kind=queue.PROCESS_DOCUMENT, document_id=doc.id, priority=5,
                      max_attempts=s.job_max_attempts)
        db.flush()
        return DocumentOut.model_validate(doc)


@router.delete("/{document_id}", status_code=204, summary="Delete a document, its file and all derived data (admin)")
def delete_document(document_id: uuid.UUID, user: CurrentUser = Depends(admin)) -> Response:
    with session_scope() as db:
        doc = _get_doc(db, document_id)
        if doc.status == "processing":
            raise ConflictError("The document is being processed; try again when it finishes.")
        key = doc.storage_key
        # documents that pointed at this one as their duplicate lose the link (FK SET NULL)
        db.delete(doc)
    _storage().delete(key)
    from app.search.index import _VectorCache

    _VectorCache.invalidate()
    log.info("document %s deleted by %s", document_id, user.email)
    return Response(status_code=204)


def _unused(*_a: Any) -> None:  # pragma: no cover
    or_()
