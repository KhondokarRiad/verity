"""Hybrid search: keyword (FTS5 / PostgreSQL tsvector) + semantic (embeddings),
fused with Reciprocal Rank Fusion, plus structured filters parsed from the query."""

from __future__ import annotations

import re
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import and_, exists, func, or_, select, text
from sqlalchemy.orm import Session

from app.db.models import Document, Invoice, TextChunk, ValidationIssue
from app.search.embeddings import get_embedder
from app.search.index import _VectorCache
from app.search.query import ParsedQuery, parse_query

RRF_K = 60


@dataclass
class ChunkHit:
    chunk_id: int
    document_id: uuid.UUID
    invoice_id: uuid.UUID | None
    page: int | None
    snippet: str
    score: float
    rank: int


@dataclass
class Agg:
    key: tuple[str, str]
    rrf: float = 0.0
    matched_by: set[str] = field(default_factory=set)
    snippet: str | None = None
    page: int | None = None
    document_id: uuid.UUID | None = None
    invoice_id: uuid.UUID | None = None


def _fts_query(q: str, mode: str) -> str:
    tokens = [t for t in re.findall(r"\w+", q.lower()) if len(t) > 1][:12]
    if not tokens:
        return ""
    quoted = [f'"{t}"' for t in tokens]
    quoted[-1] += "*"  # prefix match on the last token (search-as-you-type)
    return (" OR " if mode == "or" else " ").join(quoted)


def keyword_hits(session: Session, q: str, limit: int = 60) -> list[ChunkHit]:
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
    if not q.strip():
        return []
    if dialect == "postgresql":
        sql = text("""
            SELECT c.id, c.document_id, c.invoice_id, c.page_number,
                   ts_headline('simple', c.text, query, 'StartSel=«,StopSel=»,MaxWords=22,MinWords=8,MaxFragments=1') AS snip,
                   ts_rank_cd(c.tsv, query) AS rank
            FROM text_chunks c, websearch_to_tsquery('simple', :q) query
            WHERE c.tsv @@ query ORDER BY rank DESC LIMIT :k""")
        rows = session.execute(sql, {"q": q, "k": limit}).all()
    else:
        rows = []
        for mode in ("and", "or"):
            fq = _fts_query(q, mode)
            if not fq:
                return []
            sql = text("""
                SELECT c.id, c.document_id, c.invoice_id, c.page_number,
                       snippet(text_chunks_fts, 0, '«', '»', '…', 14) AS snip, bm25(text_chunks_fts) AS rank
                FROM text_chunks_fts JOIN text_chunks c ON c.id = text_chunks_fts.rowid
                WHERE text_chunks_fts MATCH :q ORDER BY rank LIMIT :k""")
            rows = session.execute(sql, {"q": fq, "k": limit}).all()
            if rows:
                break
    out = []
    for i, r in enumerate(rows):
        out.append(ChunkHit(r[0], _uuid(r[1]), _uuid(r[2]), r[3], r[4] or "", float(r[5] or 0), i))
    return out


def semantic_hits(session: Session, q: str, settings, limit: int = 60, min_score: float = 0.35) -> list[ChunkHit]:
    if not q.strip():
        return []
    qv = get_embedder(settings).embed([q], query=True)[0].astype(np.float32)
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
    if dialect == "postgresql":
        dist = TextChunk.embedding.cosine_distance(qv.tolist())  # type: ignore[attr-defined]
        rows = session.execute(select(TextChunk.id, TextChunk.document_id, TextChunk.invoice_id, TextChunk.page_number,
                                      TextChunk.text, (1 - dist).label("score"))
                               .where(TextChunk.embedding.is_not(None))  # page vectors of long documents may be pending
                               .order_by(dist).limit(limit)).all()
        scored = [(r[0], r[1], r[2], r[3], r[4], float(r[5])) for r in rows]
    else:
        ids, mat = _VectorCache.get(session)
        if len(ids) == 0 or mat.shape[1] != qv.shape[0]:
            return []
        sims = mat @ qv
        top = np.argsort(-sims)[:limit]
        chosen = {int(ids[i]): float(sims[i]) for i in top}
        rows = session.execute(select(TextChunk.id, TextChunk.document_id, TextChunk.invoice_id, TextChunk.page_number,
                                      TextChunk.text).where(TextChunk.id.in_(list(chosen)))).all()
        scored = sorted([(r[0], r[1], r[2], r[3], r[4], chosen[r[0]]) for r in rows], key=lambda x: -x[5])
    out = []
    for i, (cid, did, iid, page, txt, score) in enumerate(scored):
        if score < min_score:
            continue
        out.append(ChunkHit(cid, _uuid(did), _uuid(iid), page, _plain_snippet(txt, q), score, i))
    return out


def _plain_snippet(txt: str, q: str, width: int = 180) -> str:
    words = [w for w in re.findall(r"\w+", q.lower()) if len(w) > 2]
    low = txt.lower()
    pos = min((low.find(w) for w in words if low.find(w) >= 0), default=0)
    start = max(0, pos - width // 3)
    snip = txt[start:start + width].replace("\n", " ")
    return ("…" if start else "") + snip + ("…" if start + width < len(txt) else "")


def _uuid(v: Any) -> uuid.UUID | None:
    if v is None:
        return None
    return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))


def apply_invoice_filters(stmt, pq: ParsedQuery):
    conds = []
    if pq.min_total is not None:
        conds.append(Invoice.total >= pq.min_total)
    if pq.max_total is not None:
        conds.append(Invoice.total <= pq.max_total)
    if pq.currency:
        conds.append(Invoice.currency == pq.currency)
    if pq.date_from:
        conds.append(Invoice.invoice_date >= pq.date_from)
    if pq.date_to:
        conds.append(Invoice.invoice_date <= pq.date_to)
    if pq.status:
        conds.append(Invoice.status == pq.status)
    if pq.record_type:
        conds.append(Invoice.record_type == pq.record_type)
    if pq.issue_code:
        codes = [pq.issue_code] + (["SUBTOTAL_MISMATCH"] if pq.issue_code == "TOTAL_MISMATCH" else []) + \
                (["POSSIBLE_DUPLICATE"] if pq.issue_code == "DUPLICATE_INVOICE" else [])
        conds.append(exists().where(and_(ValidationIssue.invoice_id == Invoice.id, ValidationIssue.code.in_(codes))))
    return stmt.where(*conds) if conds else stmt


def search(session: Session, q: str, settings, *, mode: str = "hybrid", limit: int = 30) -> dict[str, Any]:
    t0 = time.perf_counter()
    pq = parse_query(q)
    has_filters = bool(pq.filters())
    text_q = pq.text

    kw: list[ChunkHit] = keyword_hits(session, text_q) if mode in ("hybrid", "keyword") and text_q else []
    sem: list[ChunkHit] = semantic_hits(session, text_q, settings) if mode in ("hybrid", "semantic") and text_q else []

    # direct field matches (invoice number / party names) rank first among keyword results
    field_hits: list[Invoice] = []
    if text_q and mode in ("hybrid", "keyword"):
        like = f"%{text_q[:100]}%"
        norm = re.sub(r"[^0-9A-Za-z]", "", text_q).upper()
        conds = [Invoice.supplier_name.ilike(like), Invoice.customer_name.ilike(like)]
        if len(norm) >= 3:
            conds.append(Invoice.invoice_number_norm.like(f"%{norm}%"))
        field_hits = list(session.scalars(apply_invoice_filters(select(Invoice).where(or_(*conds)), pq).limit(50)))

    aggs: dict[tuple[str, str], Agg] = {}

    def bump(key: tuple[str, str], rank: int, source: str, doc_id, inv_id, snippet: str | None, page: int | None,
             weight: float = 1.0) -> None:
        a = aggs.setdefault(key, Agg(key, document_id=doc_id, invoice_id=inv_id))
        a.rrf += weight / (RRF_K + rank + 1)
        a.matched_by.add(source)
        if snippet and (a.snippet is None or source == "keyword"):
            a.snippet, a.page = snippet, page

    for i, inv in enumerate(field_hits):
        bump(("invoice", str(inv.id)), i, "field", inv.document_id, inv.id, None, inv.page_start, weight=1.5)
    for source, hits in (("keyword", kw), ("semantic", sem)):
        seen: set[tuple[str, str]] = set()
        for h in hits:
            key = ("invoice", str(h.invoice_id)) if h.invoice_id else ("document", str(h.document_id))
            if key in seen:  # rank by the best chunk of each record
                continue
            seen.add(key)
            bump(key, len(seen) - 1, source, h.document_id, h.invoice_id, h.snippet, h.page)

    # filter-only query ("invoices over 5000 in EUR that need review")
    if not text_q and has_filters:
        stmt = apply_invoice_filters(select(Invoice), pq).order_by(Invoice.invoice_date.desc().nulls_last()).limit(200)
        for i, inv in enumerate(session.scalars(stmt)):
            bump(("invoice", str(inv.id)), i, "filter", inv.document_id, inv.id, None, inv.page_start)

    # load records, apply structured filters to invoice hits
    inv_ids = [uuid.UUID(k[1]) for k in aggs if k[0] == "invoice"]
    invoices = {}
    if inv_ids:
        stmt = apply_invoice_filters(select(Invoice).where(Invoice.id.in_(inv_ids)), pq)
        invoices = {inv.id: inv for inv in session.scalars(stmt)}
    doc_ids = {a.document_id for a in aggs.values() if a.document_id}
    docs = {d.id: d for d in session.scalars(select(Document).where(Document.id.in_(doc_ids)))} if doc_ids else {}

    results: list[dict[str, Any]] = []
    for a in sorted(aggs.values(), key=lambda x: -x.rrf):
        doc = docs.get(a.document_id)
        if doc is None:
            continue
        if a.key[0] == "invoice":
            inv = invoices.get(a.invoice_id)
            if inv is None:
                continue  # filtered out
            title = f"{inv.invoice_number or 'No number'} · {inv.supplier_name or 'Unknown supplier'}"
            amount = f"{inv.currency or ''} {inv.total:,.2f}".strip() if inv.total is not None else "no total"
            subtitle = " · ".join(x for x in [inv.invoice_date.isoformat() if inv.invoice_date else None, amount,
                                              inv.status.replace("_", " ")] if x)
            results.append({"kind": "invoice", "invoice_id": inv.id, "document_id": doc.id, "filename": doc.filename,
                            "title": title, "subtitle": subtitle, "snippet": a.snippet, "page": a.page,
                            "score": round(a.rrf, 5), "matched_by": sorted(a.matched_by), "invoice": inv})
        else:
            if has_filters:
                continue  # structured filters only apply to invoices
            results.append({"kind": "document", "invoice_id": None, "document_id": doc.id, "filename": doc.filename,
                            "title": doc.filename, "subtitle": f"{doc.file_type.upper()} · {doc.status.replace('_', ' ')}",
                            "snippet": a.snippet, "page": a.page, "score": round(a.rrf, 5),
                            "matched_by": sorted(a.matched_by), "invoice": None})
        if len(results) >= limit:
            break
    for r in results:
        if r["invoice"] is not None:
            r["invoice"].filename = docs[r["document_id"]].filename  # type: ignore[attr-defined]
    return {
        "query": q, "mode": mode,
        "parsed": {"text": text_q, "filters": pq.filters(), "chips": pq.chips},
        "results": results, "total": len(results), "took_ms": int((time.perf_counter() - t0) * 1000),
    }


def facet_counts(session: Session) -> dict[str, Any]:
    by_status = dict(session.execute(select(Invoice.status, func.count()).group_by(Invoice.status)).all())
    by_currency = dict(session.execute(select(Invoice.currency, func.count()).group_by(Invoice.currency)).all())
    return {"status": by_status, "currency": {k or "unknown": v for k, v in by_currency.items()}}


def _unused() -> None:  # pragma: no cover - keeps defaultdict import for type checkers
    defaultdict(list)
