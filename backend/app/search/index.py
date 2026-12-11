"""Search indexing: page text chunks + one summary chunk per invoice."""

from __future__ import annotations

import logging
import threading
from decimal import Decimal

import numpy as np
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db.models import Document, DocumentPage, Invoice, TextChunk
from app.search.embeddings import get_embedder

log = logging.getLogger(__name__)
EMBED_MAX_CHARS = 1000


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
    # Short documents are fully searchable when processing ends. For long ones the vectors are added by a
    # background job (record summaries first), so a 1,000-invoice file is reviewable as soon as it is validated;
    # keyword search works immediately either way.
    limit = settings.inline_embed_max_chunks
    summaries = [r for r in rows if r.kind == "summary"]
    if len(rows) <= limit:
        _embed(rows, settings)
    elif len(summaries) <= limit:
        _embed(summaries, settings)
    return rows


def embedding_text(text: str) -> str:
    """What the embedding model sees: column padding and runs of spaces cost tokens but carry no meaning."""
    return " ".join(text.split())[:EMBED_MAX_CHARS]


def _embed(rows: list[TextChunk], settings, batch: int = 32) -> None:
    if not rows:
        return
    embedder = get_embedder(settings)
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        vecs = embedder.embed([embedding_text(r.text) for r in part])
        for r, v in zip(part, vecs, strict=True):
            r.embedding = v.astype(np.float32)


def pending_embeddings(session: Session, doc_id) -> int:
    return session.scalar(select(func.count(TextChunk.id)).where(TextChunk.document_id == doc_id,
                                                                  TextChunk.embedding.is_(None))) or 0


def embed_pending_chunks(doc_id, settings, batch: int = 16) -> int:
    """Background job for long documents: add vectors to chunks stored without one.

    Keyword search works as soon as a document is processed; this only completes semantic search.
    Small batches keep the shared embedding model available to documents being processed.
    """
    from app.db.session import read_scope, session_scope

    done = 0
    for kind in ("summary", "page"):  # one summary per record: the most useful vectors come first
        last_id = 0
        while True:
            with read_scope() as s:
                rows = s.execute(select(TextChunk.id, TextChunk.text)
                                 .where(TextChunk.document_id == doc_id, TextChunk.kind == kind,
                                        TextChunk.embedding.is_(None), TextChunk.id > last_id)
                                 .order_by(TextChunk.id).limit(batch)).all()
            if not rows:
                break
            vecs = get_embedder(settings).embed([embedding_text(t) for _, t in rows])
            with session_scope() as s:
                for (cid, _), v in zip(rows, vecs, strict=True):
                    s.execute(update(TextChunk).where(TextChunk.id == cid).values(embedding=v.astype(np.float32)))
            done += len(rows)
            last_id = rows[-1][0]
    if done:
        _VectorCache.invalidate()
    return done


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
        # count(embedding) counts vectors, so chunks embedded later by a background job (possibly in
        # another process) invalidate the cache too; max(id) catches re-indexed documents.
        key = tuple(session.execute(select(func.count(TextChunk.embedding), func.max(TextChunk.id))).one())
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
