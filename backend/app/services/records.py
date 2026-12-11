"""Invoice persistence, validation, duplicate detection and automatic cross-checks."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.db.models import (
    Document,
    DocumentPage,
    Invoice,
    LineItem,
    ValidationIssue,
    utcnow,
)
from app.pipeline.extract.base import HEADER_FIELDS, InvoiceExtraction, serialize_value
from app.pipeline.extract.normalize import norm_company, norm_invoice_number
from app.services.reconcile import compare, rec_from_invoice
from app.validation.rules import (
    InvoiceView,
    Issue,
    LineView,
    RuleConfig,
    needs_review,
    validate,
)

REVIEW_STATES = ("approved", "rejected")


def rule_config() -> RuleConfig:
    s = get_settings()
    return RuleConfig(tolerance_abs=s.amount_tolerance_abs, tolerance_rel=s.amount_tolerance_rel,
                      low_confidence=s.low_confidence_threshold, max_tax_rate=s.max_reasonable_tax_rate)


# --------------------------------------------------------------------------- #
def persist_extraction(session: Session, doc: Document, ext: InvoiceExtraction, sequence: int) -> Invoice:
    inv = Invoice(
        id=uuid.uuid4(), document_id=doc.id, sequence=sequence, record_type=ext.record_type, created_at=utcnow(),
        source_ref=ext.source_ref, page_start=ext.page_start, page_end=ext.page_end,
        extraction_method=ext.method, confidence=ext.confidence,
        fields={k: v.to_meta() for k, v in ext.fields.items() if v.present},
        extraction_flags=list(ext.review_flags),
        extraction_meta={"warnings": ext.warnings[:50], "document_type": ext.document_type},
    )
    apply_field_values(inv)
    for pos, li in enumerate(ext.line_items):
        inv.line_items.append(LineItem(
            position=pos, description=li.description[:2000], quantity=li.quantity, unit_price=li.unit_price,
            amount=li.amount, confidence=li.confidence, evidence=li.evidence.to_dict() if li.evidence else None,
        ))
    session.add(inv)
    return inv


def apply_field_values(inv: Invoice) -> None:
    """Copy typed values from ``inv.fields`` (provenance JSON) into the indexed columns."""
    f = inv.fields or {}

    def val(name: str) -> Any:
        meta = f.get(name)
        return meta.get("value") if isinstance(meta, dict) else None

    inv.invoice_number = _str(val("invoice_number"), 100)
    inv.invoice_number_norm = norm_invoice_number(inv.invoice_number)
    inv.invoice_date = _date(val("invoice_date"))
    inv.due_date = _date(val("due_date"))
    inv.supplier_name = _str(val("supplier_name"), 300)
    inv.supplier_norm = (norm_company(inv.supplier_name) or None) if inv.supplier_name else None
    inv.customer_name = _str(val("customer_name"), 300)
    inv.subtotal = _dec(val("subtotal"))
    inv.tax = _dec(val("tax"))
    inv.total = _dec(val("total"))
    cur = _str(val("currency"), 3)
    inv.currency = cur.upper() if cur else None


def _str(v: Any, n: int) -> str | None:
    if v is None or v == "":
        return None
    return str(v)[:n]


def _date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    if isinstance(v, str) and v:
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def _dec(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- #
def build_view(inv: Invoice, pages: list[DocumentPage] | None = None) -> InvoiceView:
    meta = inv.extraction_meta or {}
    view = InvoiceView(
        invoice_number=inv.invoice_number, invoice_date=inv.invoice_date, due_date=inv.due_date,
        supplier_name=inv.supplier_name, customer_name=inv.customer_name, subtotal=inv.subtotal, tax=inv.tax,
        total=inv.total, currency=inv.currency, document_type=meta.get("document_type", "invoice"),
        record_type=inv.record_type,
        line_items=[LineView(li.description, li.quantity, li.unit_price, li.amount) for li in inv.line_items],
        field_meta=dict(inv.fields or {}), pre_flags=list(inv.extraction_flags or []),
    )
    if pages and inv.page_start is not None:
        lo, hi = inv.page_start, inv.page_end or inv.page_start
        mine = [p for p in pages if lo <= p.page_number <= hi]
        ocr = [p.ocr_confidence for p in mine if p.source == "ocr" and p.ocr_confidence is not None]
        view.ocr_confidence = sum(ocr) / len(ocr) if ocr else None
        view.failed_pages = sum(1 for p in mine if p.source == "failed")
    return view


def duplicate_issues(session: Session, inv: Invoice) -> list[Issue]:
    issues: list[Issue] = []
    inv.duplicate_of_id = None
    me = (inv.created_at, inv.sequence, str(inv.id))

    def older(o: Invoice) -> bool:
        return (o.created_at, o.sequence, str(o.id)) < me if o.document_id == inv.document_id else \
            (o.created_at, str(o.id)) < (inv.created_at, str(inv.id))

    # A byte-identical re-upload repeats every record of the original, whether or not the invoice number could be
    # read (a re-uploaded poor scan is exactly the case where it cannot).
    doc = session.get(Document, inv.document_id)
    if doc is not None and doc.sha256:
        twin = session.execute(
            select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id)
            .where(Document.sha256 == doc.sha256, Document.id != doc.id, Document.created_at < doc.created_at,
                   Invoice.sequence == inv.sequence, Invoice.record_type == inv.record_type,
                   Invoice.status != "rejected")
            .order_by(Document.created_at).limit(1)).first()
        if twin is not None:
            o, filename = twin
            inv.duplicate_of_id = o.id
            what = f"invoice {o.invoice_number}" if o.invoice_number else f"record {o.sequence + 1}"
            issues.append(Issue("DUPLICATE_INVOICE", "error",
                                f"This file is an exact copy of '{filename}', uploaded earlier; this record repeats "
                                f"{what} there. Paying it again would be a duplicate payment.", "invoice_number",
                                expected=str(o.id), actual=inv.invoice_number))
            return issues

    if inv.invoice_number_norm:
        q = (select(Invoice).where(Invoice.invoice_number_norm == inv.invoice_number_norm, Invoice.id != inv.id,
                                   Invoice.record_type == inv.record_type, Invoice.status != "rejected"))
        for o in session.scalars(q):
            if inv.supplier_norm and o.supplier_norm and fuzz.token_set_ratio(inv.supplier_norm, o.supplier_norm) < 88:
                continue  # same number from a different supplier is legitimate
            if not older(o):
                continue
            label = f"{o.invoice_number} ({o.supplier_name or 'unknown supplier'})"
            same_total = o.total is None or inv.total is None or abs(o.total - inv.total) <= Decimal("0.01")
            if same_total:
                inv.duplicate_of_id = o.id
                issues.append(Issue("DUPLICATE_INVOICE", "error",
                                    f"Invoice {label} was already received (document {_doc_label(session, o)}). "
                                    "Paying it again would be a duplicate payment.", "invoice_number",
                                    expected=str(o.id), actual=inv.invoice_number))
            else:
                issues.append(Issue("POSSIBLE_DUPLICATE", "warning",
                                    f"Invoice number {label} was already received with a different total "
                                    f"({o.total} vs {inv.total}); possibly a corrected re-issue.", "invoice_number",
                                    expected=str(o.total), actual=str(inv.total)))
            break
    if inv.duplicate_of_id is None and inv.supplier_norm and inv.total is not None and inv.invoice_date is not None:
        q = (select(Invoice).where(Invoice.supplier_norm == inv.supplier_norm, Invoice.total == inv.total,
                                   Invoice.invoice_date == inv.invoice_date, Invoice.id != inv.id,
                                   Invoice.record_type == inv.record_type, Invoice.status != "rejected",
                                   or_(Invoice.invoice_number_norm.is_(None),
                                       Invoice.invoice_number_norm != (inv.invoice_number_norm or ""))))
        for o in session.scalars(q):
            if older(o):
                issues.append(Issue("POSSIBLE_DUPLICATE", "warning",
                                    f"Same supplier, date and total as invoice {o.invoice_number or '(no number)'} "
                                    f"in document {_doc_label(session, o)}.", "total", actual=str(inv.total)))
                break
    return issues


def crosscheck_issues(session: Session, inv: Invoice) -> tuple[list[Issue], list[dict[str, Any]], list[Invoice]]:
    """Compare an invoice with its counterpart(s) of the other record type (document vs ledger)."""
    if not inv.invoice_number_norm:
        return [], [], []
    other_type = "ledger_entry" if inv.record_type == "invoice" else "invoice"
    q = (select(Invoice).options(selectinload(Invoice.line_items))
         .where(Invoice.invoice_number_norm == inv.invoice_number_norm, Invoice.record_type == other_type,
                Invoice.document_id != inv.document_id))
    issues: list[Issue] = []
    checks: list[dict[str, Any]] = []
    touched: list[Invoice] = []
    me = rec_from_invoice(inv, "")
    for o in session.scalars(q):
        if inv.supplier_norm and o.supplier_norm and fuzz.token_set_ratio(inv.supplier_norm, o.supplier_norm) < 85:
            continue
        diffs = compare(me, rec_from_invoice(o, ""))
        bad = [d for d in diffs if d["status"] == "mismatch" and d["field"] in
               ("total", "subtotal", "tax", "invoice_date", "currency")]
        doc_label = _doc_label(session, o)
        where = f"{doc_label}{(' ' + o.source_ref) if o.source_ref else ''}"
        checks.append({"invoice_id": str(o.id), "document_id": str(o.document_id), "where": where,
                       "record_type": o.record_type, "status": "mismatch" if bad else "match",
                       "fields": [d["field"] for d in bad],
                       "differences": [{"field": d["field"], "this": d["left"], "other": d["right"],
                                        "note": d.get("note")} for d in bad]})
        touched.append(o)
        for d in bad:
            issues.append(Issue("CROSS_DOC_MISMATCH", "warning",
                                f"{'Ledger' if other_type == 'ledger_entry' else 'Invoice document'} {where} records "
                                f"{d['field'].replace('_', ' ')} {d['right']}, this record shows {d['left']}"
                                f"{' (' + d['note'] + ')' if d.get('note') else ''}.",
                                d["field"], expected=str(d["right"]), actual=str(d["left"])))
    return issues, checks, touched


def _doc_label(session: Session, inv: Invoice) -> str:
    doc = session.get(Document, inv.document_id)
    return f"'{doc.filename}'" if doc else str(inv.document_id)


def revalidate(session: Session, inv: Invoice, *, pages: list[DocumentPage] | None = None, cascade: bool = True) -> list[Issue]:
    """Recompute all issues and the review status of one invoice."""
    if pages is None:
        pages = list(session.scalars(select(DocumentPage).where(DocumentPage.document_id == inv.document_id)))
    issues = validate(build_view(inv, pages), rule_config())
    issues += duplicate_issues(session, inv)
    x_issues, checks, touched = crosscheck_issues(session, inv)
    issues += x_issues
    meta = dict(inv.extraction_meta or {})
    meta["crosscheck"] = checks
    inv.extraction_meta = meta

    # replace stored issues (delete-orphan cascade removes the old rows)
    inv.issues = [ValidationIssue(document_id=inv.document_id, code=i.code, severity=i.severity, field=i.field,
                                  message=i.message[:2000], expected=(i.expected or None) and i.expected[:300],
                                  actual=(i.actual or None) and i.actual[:300]) for i in issues]
    inv.review_reasons = sorted({i.code for i in issues if i.severity in ("error", "warning")})
    if inv.status not in REVIEW_STATES:
        inv.status = "needs_review" if needs_review(issues) else "valid"
    session.info.setdefault("touched_documents", set()).add(inv.document_id)
    if cascade:
        for o in touched:  # keep the counterpart's cross-check in sync
            revalidate(session, o, cascade=False)
    return issues


def refresh_document_status(session: Session, doc: Document) -> None:
    invoices = list(session.scalars(select(Invoice).where(Invoice.document_id == doc.id)))
    doc.invoice_count = len(invoices)
    doc_level = session.scalar(select(func.count(ValidationIssue.id)).where(
        ValidationIssue.document_id == doc.id, ValidationIssue.invoice_id.is_(None),
        ValidationIssue.severity.in_(("error", "warning")))) or 0
    doc.issue_count = sum(len(i.review_reasons or []) for i in invoices) + doc_level
    if doc.status in ("queued", "processing", "failed"):
        return
    if any(i.status in ("needs_review",) for i in invoices) or not invoices:
        doc.status = "needs_review"
    else:
        doc.status = "completed"


def refresh_touched_documents(session: Session, skip: set[uuid.UUID] | None = None) -> None:
    """Refresh the status of every document whose records were revalidated in this session
    (a new upload can change the cross-check result of records in older documents)."""
    touched = session.info.pop("touched_documents", set())
    session.flush()
    for doc_id in touched - (skip or set()):
        doc = session.get(Document, doc_id)
        if doc is not None:
            refresh_document_status(session, doc)


def field_value_for_api(v: Any) -> Any:
    return serialize_value(v)


EDITABLE_FIELDS = HEADER_FIELDS
