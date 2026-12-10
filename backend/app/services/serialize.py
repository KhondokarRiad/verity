"""Shared response builders for invoices / extraction results."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Invoice, User
from app.pipeline.extract.base import REQUIRED_FIELDS
from app.schemas.api import InvoiceOut, _amount_str, _qty_str


def invoice_out(db: Session, inv: Invoice, filename: str | None = None) -> InvoiceOut:
    out = InvoiceOut.model_validate(inv)
    out.filename = filename or (inv.document.filename if inv.document else None)
    if inv.reviewed_by_id:
        u = db.get(User, inv.reviewed_by_id)
        out.reviewed_by = u.email if u else None
    return out


def _amt(d: Decimal | None) -> str | None:
    return None if d is None else _amount_str(d)


def invoice_result_json(inv: Invoice) -> dict[str, Any]:
    """The clean, structured extraction result for one record (missing values are null, never guessed)."""
    fields = inv.fields or {}
    present = {k for k, v in fields.items() if isinstance(v, dict) and v.get("value") not in (None, "")}
    return {
        "id": str(inv.id),
        "record_type": inv.record_type,
        "source": {"pages": [inv.page_start, inv.page_end] if inv.page_start else None, "ref": inv.source_ref},
        "invoice_number": inv.invoice_number,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "due_date": inv.due_date.isoformat() if inv.due_date else None,
        "supplier_name": inv.supplier_name,
        "customer_name": inv.customer_name,
        "subtotal": _amt(inv.subtotal),
        "tax": _amt(inv.tax),
        "total": _amt(inv.total),
        "currency": inv.currency,
        "line_items": [
            {"description": li.description, "quantity": None if li.quantity is None else _qty_str(li.quantity),
             "unit_price": _amt(li.unit_price), "amount": _amt(li.amount)}
            for li in sorted(inv.line_items, key=lambda x: x.position)
        ],
        "confidence": round(inv.confidence, 3),
        "field_confidence": {k: round(float(v.get("confidence") or 0), 3) for k, v in fields.items()
                             if isinstance(v, dict) and k in present},
        "missing_fields": [f for f in REQUIRED_FIELDS if f not in present],
        "extraction_method": inv.extraction_method,
        "status": inv.status,
        "needs_review": inv.status == "needs_review",
        "review_reasons": inv.review_reasons,
        "issues": [{"code": i.code, "severity": i.severity, "field": i.field, "message": i.message,
                    "expected": i.expected, "actual": i.actual} for i in inv.issues],
    }
