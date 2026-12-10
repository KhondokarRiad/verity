"""Cross-verification: reconcile the records of one set of documents against another
(PDF vs PDF, PDF vs Excel ledger, ...)."""

from __future__ import annotations

import csv
import io
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import CurrentUser, reviewer, viewer
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.db.models import Document, Invoice, Reconciliation
from app.db.session import get_read_db, session_scope
from app.schemas.api import PageOf, ReconcileIn, ReconciliationOut
from app.services.reconcile import rec_from_invoice, reconcile

router = APIRouter(prefix="/reconciliations", tags=["cross-verification"])


def _records(db: Session, ids: list[uuid.UUID]) -> tuple[list[Any], list[Document]]:
    docs = list(db.scalars(select(Document).where(Document.id.in_(ids))))
    missing = set(ids) - {d.id for d in docs}
    if missing:
        raise NotFoundError(f"Unknown document id(s): {', '.join(map(str, missing))}")
    busy = [d.filename for d in docs if d.status in ("queued", "processing")]
    if busy:
        raise ConflictError(f"Still processing: {', '.join(busy[:5])}. Try again when processing finishes.",
                            code="DOCUMENTS_NOT_READY")
    names = {d.id: d.filename for d in docs}
    invs = db.scalars(select(Invoice).where(Invoice.document_id.in_(ids), Invoice.status != "rejected")
                      .options(selectinload(Invoice.line_items)).order_by(Invoice.document_id, Invoice.sequence))
    return [rec_from_invoice(i, names[i.document_id]) for i in invs], docs


@router.post("", response_model=ReconciliationOut, status_code=201,
             summary="Reconcile records of the left documents against the right documents")
def create_reconciliation(body: ReconcileIn, user: CurrentUser = Depends(reviewer)) -> ReconciliationOut:
    if set(body.left_document_ids) & set(body.right_document_ids):
        raise ValidationFailed("A document cannot be on both sides of a reconciliation.")
    with session_scope() as db:
        left, ldocs = _records(db, body.left_document_ids)
        right, rdocs = _records(db, body.right_document_ids)
        summary, rows = reconcile(left, right, tol_abs=body.amount_tolerance)
        summary["left_documents"] = [{"id": str(d.id), "filename": d.filename, "file_type": d.file_type} for d in ldocs]
        summary["right_documents"] = [{"id": str(d.id), "filename": d.filename, "file_type": d.file_type}
                                      for d in rdocs]
        name = body.name or f"{_label(ldocs)} vs {_label(rdocs)}"
        rec = Reconciliation(name=name[:200], status="completed",
                             left_document_ids=[str(i) for i in body.left_document_ids],
                             right_document_ids=[str(i) for i in body.right_document_ids], summary=summary,
                             results=rows, created_by_id=user.id)
        db.add(rec)
        db.flush()
        return ReconciliationOut.model_validate(rec)


def _label(docs: list[Document]) -> str:
    if len(docs) == 1:
        return docs[0].filename
    return f"{len(docs)} documents"


@router.get("", response_model=PageOf[ReconciliationOut], summary="List reconciliations")
def list_reconciliations(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
                         _: CurrentUser = Depends(viewer),
                         db: Session = Depends(get_read_db)) -> PageOf[ReconciliationOut]:
    total = db.scalar(select(func.count(Reconciliation.id))) or 0
    rows = db.scalars(select(Reconciliation).order_by(Reconciliation.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for r in rows:
        o = ReconciliationOut.model_validate(r)
        o.results = None
        items.append(o)
    return PageOf[ReconciliationOut](items=items, total=total, page=page, page_size=page_size)


@router.get("/{rec_id}", response_model=ReconciliationOut, summary="One reconciliation with row-level results")
def get_reconciliation(rec_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                       db: Session = Depends(get_read_db)) -> ReconciliationOut:
    rec = db.get(Reconciliation, rec_id)
    if rec is None:
        raise NotFoundError("Reconciliation not found.")
    return ReconciliationOut.model_validate(rec)


@router.get("/{rec_id}/export.csv", summary="Export reconciliation rows as CSV",
            responses={200: {"content": {"text/csv": {}}}})
def export_reconciliation(rec_id: uuid.UUID, _: CurrentUser = Depends(viewer),
                          db: Session = Depends(get_read_db)) -> StreamingResponse:
    rec = db.get(Reconciliation, rec_id)
    if rec is None:
        raise NotFoundError("Reconciliation not found.")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["status", "match_method", "left_document", "left_invoice_number", "left_total", "right_document",
                "right_invoice_number", "right_total", "mismatched_fields", "differences"])

    def cell(v: Any) -> Any:
        return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

    for row in rec.results or []:
        lft, rgt = row.get("left") or {}, row.get("right") or {}
        diffs = "; ".join(f"{d.get('field')}: {d.get('left')} vs {d.get('right')}" for d in row.get("differences", [])
                          if d.get("status") != "match")
        w.writerow([row.get("status"), row.get("match_method"), cell(_where(lft)),
                    cell(lft.get("invoice_number")), lft.get("total"), cell(_where(rgt)),
                    cell(rgt.get("invoice_number")), rgt.get("total"), " ".join(row.get("mismatched_fields", [])),
                    cell(diffs)])
    return StreamingResponse(iter([buf.getvalue().encode("utf-8-sig")]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="reconciliation-{rec.id}.csv"'})


def _where(r: dict[str, Any]) -> str | None:
    if not r:
        return None
    ref = r.get("source_ref") or (f"p.{r['page']}" if r.get("page") else None)
    return f"{r.get('filename')} {ref}" if ref else r.get("filename")
