"""Search indexing: page text chunks + one summary chunk per invoice."""

from __future__ import annotations

import logging
import threading
from decimal import Decimal

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db.models import Document, DocumentPage, Invoice, TextChunk
from app.search.embeddings import get_embedder

log = logging.getLogger(__name__)


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):  # break on a line / word boundary when possible
            cut = text.rfind("\n", start + size // 2, end)
            if cut == -1:
                cut = text.rfind(" ", start + size // 2, end)
            end = cut if cut > start else end
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


def invoice_summary(inv: Invoice, filename: str) -> str:
    parts = [f"Invoice {inv.invoice_number or '(no number)'}"]
    if inv.supplier_name:
        parts.append(f"from {inv.supplier_name}")
    if inv.customer_name:
        parts.append(f"to {inv.customer_name}")
    if inv.invoice_date:
        parts.append(f"dated {inv.invoice_date.isoformat()} ({inv.invoice_date:%B %Y})")
    if inv.total is not None:
        parts.append(f"total {inv.currency or ''} {inv.total.quantize(Decimal('0.01'))}".replace("  ", " "))
    if inv.record_type == "ledger_entry":
        parts.append("ledger entry")
    items = ", ".join(li.description for li in inv.line_items[:25] if li.description)
    text = " ".join(parts) + "."
    if items:
        text += f" Items: {items}."
    return f"{text} File: {filename}"


def build_chunks(doc_id, filename: str, pages: list[tuple[int, str]], invoices: list[Invoice], settings) -> list[TextChunk]:
    """Chunk + embed outside any database transaction (embedding is the slow part)."""
    rows: list[TextChunk] = []

    def owner(page_no: int) -> object | None:
        for inv in invoices:
            if inv.record_type == "invoice" and inv.page_start and inv.page_start <= page_no <= (inv.page_end or inv.page_start):
                return inv.id
        return None

    for page_no, text in pages:
        for i, chunk in enumerate(chunk_text(text or "", settings.chunk_chars, settings.chunk_overlap)):
            rows.append(TextChunk(document_id=doc_id, invoice_id=owner(page_no), page_number=page_no,
                                  chunk_index=i, kind="page", text=chunk))
    for inv in invoices:
        rows.append(TextChunk(document_id=doc_id, invoice_id=inv.id, page_number=inv.page_start, chunk_index=0,
                              kind="summary", text=invoice_summary(inv, filename)))
    if rows:
        embedder = get_embedder(settings)
        for i in range(0, len(rows), 64):
            part = rows[i:i + 64]
            vecs = embedder.embed([r.text for r in part])
            for r, v in zip(part, vecs, strict=True):
                r.embedding = v.astype(np.float32)
    return rows


def replace_chunks(session: Session, doc_id, rows: list[TextChunk]) -> None:
    session.execute(delete(TextChunk).where(TextChunk.document_id == doc_id))
    session.add_all(rows)
    _VectorCache.invalidate()


def index_document(session: Session, doc: Document, settings) -> int:
    """(Re)build the search chunks of one document inside ``session``."""
    pages = [(p.page_number, p.text) for p in session.scalars(
        select(DocumentPage).where(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_number))]
    invoices = list(session.scalars(select(Invoice).where(Invoice.document_id == doc.id).order_by(Invoice.sequence)))
    rows = build_chunks(doc.id, doc.filename, pages, invoices, settings)
    replace_chunks(session, doc.id, rows)
    return len(rows)


def refresh_invoice_summary(session: Session, inv: Invoice, filename: str, settings) -> None:
    """Re-embed the summary chunk after a manual correction."""
    session.execute(delete(TextChunk).where(TextChunk.invoice_id == inv.id, TextChunk.kind == "summary"))
    text = invoice_summary(inv, filename)
    vec = get_embedder(settings).embed([text])[0].astype(np.float32)
    session.add(TextChunk(document_id=inv.document_id, invoice_id=inv.id, page_number=inv.page_start, chunk_index=0,
                          kind="summary", text=text, embedding=vec))
    _VectorCache.invalidate()


class _VectorCache:
    """In-process matrix of chunk embeddings for SQLite deployments (PostgreSQL uses HNSW)."""

    _lock = threading.Lock()
    _key: tuple | None = None
    _ids: np.ndarray | None = None
    _mat: np.ndarray | None = None

    @classmethod
    def invalidate(cls) -> None:
        with cls._lock:
            cls._key = None

    @classmethod
    def get(cls, session: Session) -> tuple[np.ndarray, np.ndarray]:
        key = tuple(session.execute(select(func.count(TextChunk.id), func.max(TextChunk.id))).one())
        with cls._lock:
            if cls._key == key and cls._ids is not None and cls._mat is not None:
                return cls._ids, cls._mat
        ids, vecs = [], []
        for cid, emb in session.execute(select(TextChunk.id, TextChunk.embedding).where(TextChunk.embedding.is_not(None))):
            ids.append(cid)
            vecs.append(np.asarray(emb, dtype=np.float32))
        mat = np.vstack(vecs) if vecs else np.zeros((0, 1), dtype=np.float32)
        arr = np.asarray(ids, dtype=np.int64)
        with cls._lock:
            cls._key, cls._ids, cls._mat = key, arr, mat
        return arr, mat
