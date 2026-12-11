"""Extraction result model.

Every field carries its value *and* its provenance: a confidence score, the
extractor that produced it and evidence (page, normalised bounding box,
source text or spreadsheet cell). Missing information stays ``None`` — the
system never fills a gap with a guessed value.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

HEADER_FIELDS = (
    "invoice_number",
    "invoice_date",
    "due_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
)
REQUIRED_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "total")
AMOUNT_FIELDS = ("subtotal", "tax", "total")
DATE_FIELDS = ("invoice_date", "due_date")


@dataclass
class Evidence:
    page: int | None = None
    bbox: list[float] | None = None  # normalised [x0, y0, x1, y1]
    text: str | None = None
    cell: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class FieldResult:
    value: Any = None
    confidence: float = 0.0
    source: str = "heuristic"  # heuristic|llm|ensemble|ledger|manual
    evidence: Evidence | None = None
    raw: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def present(self) -> bool:
        return self.value is not None and self.value != ""

    def to_meta(self) -> dict[str, Any]:
        """JSON-safe provenance record stored in ``invoices.fields``."""
        return {
            "value": serialize_value(self.value),
            "confidence": round(float(self.confidence), 3),
            "source": self.source,
            "evidence": self.evidence.to_dict() if self.evidence else None,
            "raw": self.raw,
            "notes": self.notes,
            "grounding": getattr(self, "grounding", None),
        }


@dataclass
class LineItemResult:
    description: str = ""
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None
    confidence: float = 0.0
    evidence: Evidence | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "quantity": serialize_value(self.quantity),
            "unit_price": serialize_value(self.unit_price),
            "amount": serialize_value(self.amount),
            "confidence": round(self.confidence, 3),
            "evidence": self.evidence.to_dict() if self.evidence else None,
        }


@dataclass
class InvoiceExtraction:
    fields: dict[str, FieldResult] = field(default_factory=dict)
    line_items: list[LineItemResult] = field(default_factory=list)
    method: str = "heuristic"
    record_type: str = "invoice"  # invoice|ledger_entry
    page_start: int | None = None
    page_end: int | None = None
    source_ref: str | None = None
    document_type: str = "invoice"
    warnings: list[str] = field(default_factory=list)
    review_flags: list[dict[str, Any]] = field(default_factory=list)  # pre-validation flags

    def get(self, name: str) -> Any:
        f = self.fields.get(name)
        return f.value if f else None

    def field(self, name: str) -> FieldResult:
        if name not in self.fields:
            self.fields[name] = FieldResult()
        return self.fields[name]

    @property
    def confidence(self) -> float:
        """Overall confidence: mean over required fields (missing = 0)."""
        scores = [self.fields[f].confidence if f in self.fields and self.fields[f].present else 0.0
                  for f in REQUIRED_FIELDS]
        return round(sum(scores) / len(scores), 3)

    def to_json(self) -> dict[str, Any]:
        return {
            "fields": {k: v.to_meta() for k, v in self.fields.items()},
            "line_items": [li.to_dict() for li in self.line_items],
            "method": self.method,
            "record_type": self.record_type,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "source_ref": self.source_ref,
            "confidence": self.confidence,
            "warnings": self.warnings,
        }


def serialize_value(v: Any) -> Any:
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, date):
        return v.isoformat()
    return v
