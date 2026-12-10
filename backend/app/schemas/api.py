"""API request / response models. Money is serialised as exact decimal strings."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

T = TypeVar("T")


def _amount_str(d: Decimal) -> str:
    """Exact decimal string with at least two decimals (``1200`` -> ``"1200.00"``)."""
    q = d.quantize(Decimal("0.01"))
    return f"{q:f}" if q == d else f"{d.normalize():f}"


def _qty_str(d: Decimal) -> str:
    n = d.normalize()
    return f"{n:f}" if n != n.to_integral_value() else f"{n.to_integral_value():f}"


Amount = Annotated[Decimal, PlainSerializer(_amount_str, return_type=str, when_used="json")]
Quantity = Annotated[Decimal, PlainSerializer(_qty_str, return_type=str, when_used="json")]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PageOf(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


# --------------------------------------------------------------------------- auth
class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=1, max_length=256)


class UserOut(ORM):
    id: uuid.UUID
    email: str
    full_name: str
    role: str


class LoginOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_at: datetime
    user: UserOut


# --------------------------------------------------------------------------- documents
class DocumentOut(ORM):
    id: uuid.UUID
    filename: str
    file_type: str
    mime_type: str
    size_bytes: int
    sha256: str
    status: str
    stage: str
    progress: float
    page_count: int | None
    pages_processed: int
    ocr_page_count: int
    avg_ocr_confidence: float | None
    invoice_count: int
    issue_count: int
    error_code: str | None
    error_message: str | None
    extraction_mode: str | None
    processing_ms: int | None
    duplicate_of_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class DocumentDetailOut(DocumentOut):
    meta: dict[str, Any]
    uploaded_by_email: str | None = None
    document_issues: list[IssueOut] = []


class DocumentStatusOut(ORM):
    id: uuid.UUID
    status: str
    stage: str
    progress: float
    page_count: int | None
    pages_processed: int
    invoice_count: int
    issue_count: int
    error_code: str | None
    error_message: str | None
    updated_at: datetime


class UploadRejected(BaseModel):
    filename: str
    code: str
    message: str


class UploadOut(BaseModel):
    documents: list[DocumentOut]
    rejected: list[UploadRejected]


class PageOut(ORM):
    page_number: int
    source: str
    label: str | None
    width: float | None
    height: float | None
    ocr_confidence: float | None
    word_count: int
    duration_ms: int | None
    error: str | None
    meta: dict[str, Any]
    text: str | None = None


class EventOut(ORM):
    id: int
    stage: str
    level: str
    message: str
    duration_ms: int | None
    details: dict[str, Any]
    created_at: datetime


class JobOut(ORM):
    id: uuid.UUID
    kind: str
    document_id: uuid.UUID | None
    status: str
    priority: int
    attempts: int
    max_attempts: int
    run_after: datetime
    locked_by: str | None
    heartbeat_at: datetime | None
    last_error: str | None
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    filename: str | None = None


class HistoryOut(BaseModel):
    events: list[EventOut]
    jobs: list[JobOut]
    corrections: list[CorrectionOut]


# --------------------------------------------------------------------------- invoices
class IssueOut(ORM):
    id: int
    code: str
    severity: str
    field: str | None
    message: str
    expected: str | None
    actual: str | None


class LineItemOut(ORM):
    id: int
    position: int
    description: str
    quantity: Quantity | None
    unit_price: Amount | None
    amount: Amount | None
    confidence: float
    evidence: dict[str, Any] | None


class InvoiceSummaryOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    filename: str | None = None
    sequence: int
    record_type: str
    source_ref: str | None
    page_start: int | None
    page_end: int | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: Amount | None
    tax: Amount | None
    total: Amount | None
    currency: str | None
    confidence: float
    extraction_method: str
    status: str
    review_reasons: list[str]
    duplicate_of_id: uuid.UUID | None
    version: int
    created_at: datetime
    updated_at: datetime


class InvoiceOut(InvoiceSummaryOut):
    fields: dict[str, Any]
    extraction_flags: list[dict[str, Any]]
    extraction_meta: dict[str, Any]
    line_items: list[LineItemOut]
    issues: list[IssueOut]
    reviewed_by: str | None = None
    reviewed_at: datetime | None


class LineItemIn(BaseModel):
    description: str = Field(default="", max_length=2000)
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


EditableField = Literal["invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name",
                        "subtotal", "tax", "total", "currency"]


class InvoicePatch(BaseModel):
    version: int = Field(description="The invoice version you edited (optimistic locking).")
    fields: dict[EditableField, Any] = Field(default_factory=dict)
    line_items: list[LineItemIn] | None = Field(default=None, max_length=2000)
    comment: str | None = Field(default=None, max_length=2000)


class ReviewAction(BaseModel):
    version: int
    comment: str | None = Field(default=None, max_length=2000)


class CorrectionOut(ORM):
    id: int
    invoice_id: uuid.UUID | None
    user_email: str | None
    action: str
    field: str | None
    old_value: Any
    new_value: Any
    comment: str | None
    created_at: datetime


# --------------------------------------------------------------------------- search
class SearchHit(BaseModel):
    kind: Literal["invoice", "document"]
    invoice_id: uuid.UUID | None = None
    document_id: uuid.UUID
    filename: str
    title: str
    subtitle: str | None = None
    snippet: str | None = None
    page: int | None = None
    score: float
    matched_by: list[str]
    invoice: InvoiceSummaryOut | None = None


class SearchOut(BaseModel):
    query: str
    mode: str
    parsed: dict[str, Any]
    results: list[SearchHit]
    total: int
    took_ms: int


# --------------------------------------------------------------------------- reconciliation
class ReconcileIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    left_document_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    right_document_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    amount_tolerance: Decimal = Field(default=Decimal("0.01"), ge=0, le=1000)

    @field_validator("right_document_ids")
    @classmethod
    def _distinct(cls, v: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(v))


class ReconciliationOut(ORM):
    id: uuid.UUID
    name: str
    status: str
    left_document_ids: list[Any]
    right_document_ids: list[Any]
    summary: dict[str, Any]
    results: list[Any] | None = None
    created_at: datetime


DocumentDetailOut.model_rebuild()
HistoryOut.model_rebuild()
