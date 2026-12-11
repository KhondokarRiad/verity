"""Extracted records: browse, inspect, correct, approve/reject, export."""

from __future__ import annotations

import csv
import io
import logging
import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import CurrentUser, reviewer, viewer
from app.api.routes.stats import KINDS, window_start
from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.db.models import (
    Correction,
    Document,
    Invoice,
    LineItem,
    ValidationIssue,
    utcnow,
)
from app.db.session import get_read_db, session_scope
from app.pipeline.extract.base import serialize_value
from app.schemas.api import (
    CorrectionOut,
    InvoiceOut,
    InvoicePatch,
    InvoiceSummaryOut,
    PageOf,
    ReviewAction,
)
from app.search.index import refresh_invoice_summary
from app.services.records import apply_field_values, refresh_touched_documents, revalidate
from app.services.serialize import invoice_out

log = logging.getLogger(__name__)
router = APIRouter(prefix="/invoices", tags=["invoices"])

SortKey = Literal["newest", "oldest", "date_desc", "date_asc", "total_desc", "total_asc", "supplier", "confidence"]


def _filters(stmt, *, status, record_type, currency, supplier, q, date_from, date_to, min_total, max_total, issue,
             document_id, severity, kind=None, days=None):
    if status == "open":
        stmt = stmt.where(Invoice.status.in_(("needs_review",)))
    elif status:
        stmt = stmt.where(Invoice.status == status)
    if record_type:
        stmt = stmt.where(Invoice.record_type == record_type)
    if currency:
        stmt = stmt.where(Invoice.currency == currency.upper())
    if supplier:
        stmt = stmt.where(Invoice.supplier_name.ilike(f"%{supplier}%"))
    if q:
        norm = re.sub(r"[^0-9A-Za-z]", "", q).upper()
        conds = [Invoice.supplier_name.ilike(f"%{q}%"), Invoice.customer_name.ilike(f"%{q}%"),
                 Invoice.invoice_number.ilike(f"%{q}%")]
        if norm:
            conds.append(Invoice.invoice_number_norm.like(f"%{norm}%"))
        stmt = stmt.where(or_(*conds))
    if date_from:
        stmt = stmt.where(Invoice.invoice_date >= date_from)
    if date_to:
        stmt = stmt.where(Invoice.invoice_date <= date_to)
    if min_total is not None:
        stmt = stmt.where(Invoice.total >= min_total)
    if max_total is not None:
        stmt = stmt.where(Invoice.total <= max_total)
    if issue:
        stmt = stmt.where(exists().where(and_(ValidationIssue.invoice_id == Invoice.id, ValidationIssue.code == issue)))
    if severity:
        stmt = stmt.where(exists().where(and_(ValidationIssue.invoice_id == Invoice.id,
                                              ValidationIssue.severity == severity)))
    if document_id:
        stmt = stmt.where(Invoice.document_id == document_id)
    if kind or days:
        docs = select(Document.id)
        if kind:
            docs = docs.where(Document.file_type.in_(KINDS[kind]))
        if days:
            docs = docs.where(Document.created_at >= window_start(days))
        stmt = stmt.where(Invoice.document_id.in_(docs))
    return stmt


_ORDER = {
    "newest": (Invoice.created_at.desc(),), "oldest": (Invoice.created_at.asc(),),
    "date_desc": (Invoice.invoice_date.desc().nulls_last(),), "date_asc": (Invoice.invoice_date.asc().nulls_last(),),
    "total_desc": (Invoice.total.desc().nulls_last(),), "total_asc": (Invoice.total.asc().nulls_last(),),
    "supplier": (Invoice.supplier_name.asc().nulls_last(),), "confidence": (Invoice.confidence.asc(),),
}


def _common(
    status: str | None = Query(None, description="valid|needs_review|approved|rejected|open"),
    record_type: str | None = Query(None, description="invoice|ledger_entry"),
    currency: str | None = Query(None, max_length=3),
    supplier: str | None = Query(None, max_length=200),
    q: str | None = Query(None, max_length=200, description="Invoice number, supplier or customer contains"),
    date_from: date | None = None, date_to: date | None = None,
    min_total: Decimal | None = None, max_total: Decimal | None = None,
    issue: str | None = Query(None, max_length=50, description="Validation issue code, e.g. TOTAL_MISMATCH"),
    severity: Literal["error", "warning", "info"] | None = None,
    document_id: uuid.UUID | None = None,
    kind: Literal["pdf", "image", "spreadsheet"] | None = Query(
        None, description="Only records from one kind of file: pdf, image or spreadsheet (xlsx, xls and csv)"),
    days: int | None = Query(None, ge=1, le=3650,
                             description="Only records from documents uploaded in the last N calendar days"),
) -> dict[str, Any]:
    return dict(status=status, record_type=record_type, currency=currency, supplier=supplier, q=q, date_from=date_from,
                date_to=date_to, min_total=min_total, max_total=max_total, issue=issue, document_id=document_id,
                severity=severity, kind=kind, days=days)


@router.get("", response_model=PageOf[InvoiceSummaryOut], summary="List / filter extracted records")
def list_invoices(filters: dict[str, Any] = Depends(_common), sort: SortKey = "newest",
                  page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200),
                  _: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db)) -> PageOf[InvoiceSummaryOut]:
    stmt = _filters(select(Invoice), **filters)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        _filters(select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id), **filters)
        .order_by(*_ORDER[sort], Invoice.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    items = []
    for inv, filename in rows:
        o = InvoiceSummaryOut.model_validate(inv)
        o.filename = filename
        items.append(o)
    return PageOf[InvoiceSummaryOut](items=items, total=total, page=page, page_size=page_size)


def _csv_cell(v: Any) -> Any:
    """Neutralise spreadsheet formula injection in text cells."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


@router.get("/export.csv", summary="Export filtered records as CSV (formula-injection safe)",
            responses={200: {"content": {"text/csv": {}}}})
def export_csv(filters: dict[str, Any] = Depends(_common), sort: SortKey = "newest",
               _: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db)) -> StreamingResponse:
    stmt = (_filters(select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id), **filters)
            .order_by(*_ORDER[sort], Invoice.id).limit(100_000))
    rows = db.execute(stmt).all()
    counts = dict(db.execute(select(LineItem.invoice_id, func.count(LineItem.id))
                             .where(LineItem.invoice_id.in_([r[0].id for r in rows])).group_by(LineItem.invoice_id))
                  .all()) if rows else {}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["record_id", "document", "record_type", "source_ref", "invoice_number", "invoice_date", "due_date",
                "supplier_name", "customer_name", "subtotal", "tax", "total", "currency", "line_items", "confidence",
                "status", "review_reasons", "extraction_method"])
    for inv, filename in rows:
        w.writerow([inv.id, _csv_cell(filename), inv.record_type, _csv_cell(inv.source_ref),
                    _csv_cell(inv.invoice_number), inv.invoice_date, inv.due_date, _csv_cell(inv.supplier_name),
                    _csv_cell(inv.customer_name), inv.subtotal, inv.tax, inv.total, inv.currency,
                    counts.get(inv.id, 0), round(inv.confidence, 3), inv.status, " ".join(inv.review_reasons or []),
                    inv.extraction_method])
    data = buf.getvalue().encode("utf-8-sig")
    return StreamingResponse(iter([data]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="verity-records.csv"'})


def _load(db: Session, invoice_id: uuid.UUID) -> Invoice:
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id)
                    .options(selectinload(Invoice.line_items), selectinload(Invoice.issues),
                             selectinload(Invoice.document)))
    if inv is None:
        raise NotFoundError("Record not found.")
    return inv


@router.get("/{invoice_id}", response_model=InvoiceOut,
            summary="One record with field provenance (confidence, evidence), line items and issues")
def get_invoice(invoice_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                db: Session = Depends(get_read_db)) -> InvoiceOut:
    return invoice_out(db, _load(db, invoice_id))


@router.get("/{invoice_id}/corrections", response_model=list[CorrectionOut], summary="Audit trail of manual changes")
def corrections(invoice_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                db: Session = Depends(get_read_db)) -> list[CorrectionOut]:
    rows = db.scalars(select(Correction).where(Correction.invoice_id == invoice_id)
                      .order_by(Correction.created_at, Correction.id)).all()
    return [CorrectionOut.model_validate(c) for c in rows]


# --------------------------------------------------------------------------- corrections
_MAX_AMOUNT = Decimal("1e13")


def parse_field(name: str, raw: Any) -> Any:
    """Validate a manually entered value. Returns the typed value, or None to clear the field."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if name in ("invoice_date", "due_date"):
        try:
            return date.fromisoformat(str(raw).strip()[:10])
        except ValueError as exc:
            raise ValidationFailed(f"{name}: expected a date as YYYY-MM-DD.", code="INVALID_VALUE") from exc
    if name in ("subtotal", "tax", "total"):
        try:
            d = Decimal(str(raw).strip().replace(",", ""))
        except InvalidOperation as exc:
            raise ValidationFailed(f"{name}: '{raw}' is not a number.", code="INVALID_VALUE") from exc
        if not d.is_finite() or abs(d) >= _MAX_AMOUNT:
            raise ValidationFailed(f"{name}: amount out of range.", code="INVALID_VALUE")
        return d
    if name == "currency":
        v = str(raw).strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", v):
            raise ValidationFailed("currency: expected a 3-letter ISO 4217 code such as USD or EUR.",
                                   code="INVALID_VALUE")
        return v
    v = re.sub(r"\s+", " ", str(raw)).strip()
    if len(v) > 300:
        raise ValidationFailed(f"{name}: value too long (max 300 characters).", code="INVALID_VALUE")
    return v


def _same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except InvalidOperation:
        return str(a) == str(b)


def _parse_amount(v: Any, label: str) -> Decimal | None:
    if v is None:
        return None
    if not isinstance(v, Decimal):
        v = parse_field("total", v)
    if v is not None and (not v.is_finite() or abs(v) >= _MAX_AMOUNT):
        raise ValidationFailed(f"{label}: amount out of range.", code="INVALID_VALUE")
    return v


def _check_version(inv: Invoice, version: int) -> None:
    if inv.version != version:
        raise ConflictError("This record was changed by someone else since you opened it. Reload to see the latest "
                            "values.", code="VERSION_CONFLICT", details={"current_version": inv.version})


def _related(db: Session, inv: Invoice) -> list[Invoice]:
    """Records whose duplicate status may depend on this one."""
    if not inv.invoice_number_norm:
        return []
    return list(db.scalars(select(Invoice).where(Invoice.invoice_number_norm == inv.invoice_number_norm,
                                                 Invoice.id != inv.id)))


def _finish(db: Session, inv: Invoice, old_norm: str | None = None) -> InvoiceOut:
    revalidate(db, inv)
    others = _related(db, inv)
    if old_norm and old_norm != inv.invoice_number_norm:
        others += list(db.scalars(select(Invoice).where(Invoice.invoice_number_norm == old_norm)))
    for o in others:
        revalidate(db, o, cascade=False)
    refresh_touched_documents(db)
    try:
        refresh_invoice_summary(db, inv, inv.document.filename, get_settings())
    except Exception:
        log.warning("search index refresh failed for record %s", inv.id, exc_info=True)
    db.refresh(inv)
    return invoice_out(db, inv)


@router.patch("/{invoice_id}", response_model=InvoiceOut,
              summary="Correct field values and/or line items (optimistic locking via `version`, fully audited)")
def update_invoice(invoice_id: uuid.UUID, body: InvoicePatch, user: CurrentUser = Depends(reviewer)) -> InvoiceOut:
    with session_scope() as db:
        inv = _load(db, invoice_id)
        _check_version(inv, body.version)
        if inv.status in ("approved", "rejected"):
            raise ConflictError(f"This record is {inv.status}; reopen it before editing.", code="RECORD_LOCKED")
        old_norm = inv.invoice_number_norm
        fields = dict(inv.fields or {})
        changed = 0
        now = utcnow()
        for name, raw in body.fields.items():
            new = parse_field(name, raw)
            old_meta = fields.get(name) if isinstance(fields.get(name), dict) else None
            old = old_meta.get("value") if old_meta else None
            if _same(old, serialize_value(new)):
                continue
            previous = {k: v for k, v in (old_meta or {}).items() if k != "previous"} or None
            fields[name] = {"value": serialize_value(new), "confidence": 1.0, "source": "manual",
                            "edited_by": user.email, "edited_at": now.isoformat(), "previous": previous}
            db.add(Correction(document_id=inv.document_id, invoice_id=inv.id, user_id=user.id, user_email=user.email,
                              action="edit", field=name, old_value=old, new_value=serialize_value(new),
                              comment=body.comment))
            changed += 1
        if body.line_items is not None:
            old_items = [{"description": li.description, "quantity": serialize_value(li.quantity),
                          "unit_price": serialize_value(li.unit_price), "amount": serialize_value(li.amount)}
                         for li in sorted(inv.line_items, key=lambda x: x.position)]
            new_items = []
            for i, li in enumerate(body.line_items):
                new_items.append({"description": re.sub(r"\s+", " ", li.description).strip(),
                                  "quantity": _parse_amount(li.quantity, f"line {i + 1} quantity"),
                                  "unit_price": _parse_amount(li.unit_price, f"line {i + 1} unit price"),
                                  "amount": _parse_amount(li.amount, f"line {i + 1} amount")})
            ser = [{k: serialize_value(v) for k, v in it.items()} for it in new_items]
            if ser != old_items:
                inv.line_items.clear()
                db.flush()
                for pos, it in enumerate(new_items):
                    inv.line_items.append(LineItem(position=pos, confidence=1.0,
                                                   evidence={"source": "manual"}, **it))
                db.add(Correction(document_id=inv.document_id, invoice_id=inv.id, user_id=user.id,
                                  user_email=user.email, action="edit", field="line_items", old_value=old_items,
                                  new_value=ser, comment=body.comment))
                changed += 1
        if not changed:
            return invoice_out(db, inv)
        inv.fields = fields
        apply_field_values(inv)
        inv.version += 1
        return _finish(db, inv, old_norm)


@router.post("/{invoice_id}/approve", response_model=InvoiceOut, summary="Approve a record after review")
def approve(invoice_id: uuid.UUID, body: ReviewAction, user: CurrentUser = Depends(reviewer)) -> InvoiceOut:
    with session_scope() as db:
        inv = _load(db, invoice_id)
        _check_version(inv, body.version)
        errors = [i for i in inv.issues if i.severity == "error"]
        if errors and not (body.comment or "").strip():
            raise ValidationFailed(f"This record still has {len(errors)} unresolved error(s) "
                                   f"({', '.join(sorted({e.code for e in errors}))}). Correct them, or add a comment "
                                   "explaining why it is approved anyway.", code="COMMENT_REQUIRED")
        return _review(db, inv, user, "approved", body.comment)


@router.post("/{invoice_id}/reject", response_model=InvoiceOut,
             summary="Reject a record (e.g. a duplicate or a non-invoice); excluded from duplicate checks")
def reject(invoice_id: uuid.UUID, body: ReviewAction, user: CurrentUser = Depends(reviewer)) -> InvoiceOut:
    with session_scope() as db:
        inv = _load(db, invoice_id)
        _check_version(inv, body.version)
        return _review(db, inv, user, "rejected", body.comment)


@router.post("/{invoice_id}/reopen", response_model=InvoiceOut, summary="Reopen an approved or rejected record")
def reopen(invoice_id: uuid.UUID, body: ReviewAction, user: CurrentUser = Depends(reviewer)) -> InvoiceOut:
    with session_scope() as db:
        inv = _load(db, invoice_id)
        _check_version(inv, body.version)
        if inv.status not in ("approved", "rejected"):
            raise ConflictError("Only approved or rejected records can be reopened.")
        return _review(db, inv, user, "reopened", body.comment)


def _review(db: Session, inv: Invoice, user: CurrentUser, action: str, comment: str | None) -> InvoiceOut:
    old = inv.status
    inv.status = "needs_review" if action == "reopened" else action
    inv.reviewed_by_id, inv.reviewed_at = (None, None) if action == "reopened" else (user.id, utcnow())
    inv.version += 1
    db.add(Correction(document_id=inv.document_id, invoice_id=inv.id, user_id=user.id, user_email=user.email,
                      action={"approved": "approve", "rejected": "reject"}.get(action, "reopen"), field="status",
                      old_value=old, new_value=inv.status, comment=(comment or None)))
    return _finish(db, inv)
