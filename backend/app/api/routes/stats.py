"""Dashboard statistics, configuration metadata and the issue catalogue."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import __version__
from app.api.deps import CurrentUser, viewer
from app.core.config import get_settings
from app.db.models import Document, Invoice, Job, ValidationIssue, utcnow
from app.db.session import get_read_db
from app.pipeline.detect import ALLOWED_EXTENSIONS
from app.search.embeddings import embedder_status
from app.validation.rules import ISSUE_CATALOG, ISSUE_SEVERITY

router = APIRouter(tags=["stats"])

# The dashboard groups file types into three kinds a reader recognises.
KINDS: dict[str, tuple[str, ...]] = {"pdf": ("pdf",), "image": ("image",), "spreadsheet": ("xlsx", "xls", "csv")}
CONFIDENCE_BUCKETS = [("Under 50%", 0.0, 0.5), ("50–70%", 0.5, 0.7), ("70–85%", 0.7, 0.85),
                      ("85–95%", 0.85, 0.95), ("95% and over", 0.95, 1.01)]
ROW_CAP = 50_000  # the series and buckets are counted in Python so they work the same on SQLite and PostgreSQL


def _pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return int(round(v[lo] + (v[hi] - v[lo]) * (k - lo)))


def _kind(file_type: str) -> str:
    return next((k for k, types in KINDS.items() if file_type in types), file_type)


def _bucket_start(d: date, bucket: str) -> date:
    if bucket == "week":
        return d - timedelta(days=d.weekday())
    if bucket == "month":
        return d.replace(day=1)
    return d


def _next_bucket(d: date, bucket: str) -> date:
    if bucket == "week":
        return d + timedelta(days=7)
    if bucket == "month":
        return (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return d + timedelta(days=1)


def _day_start(d: date, like: datetime) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=like.tzinfo)


def window_start(days: int, now: datetime | None = None) -> datetime:
    """Start of the last `days` calendar days (UTC), today included: the dashboard's date-range filter."""
    now = now or utcnow()
    return _day_start(now.date() - timedelta(days=days - 1), now)


@router.get("/stats", summary="Dashboard statistics")
def stats(
    days: int | None = Query(None, ge=1, le=3650,
                             description="Only documents uploaded in the last N calendar days, today included. "
                                         "All time when omitted."),
    kind: Literal["pdf", "image", "spreadsheet"] | None = Query(
        None, description="Only one kind of file: pdf, image or spreadsheet (xlsx, xls and csv)"),
    _: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db),
) -> dict[str, Any]:
    """Every figure is scoped by `days` and `kind`, except `queue`, which is the live state of the job queue."""
    now = utcnow()
    today = now.date()
    since = window_start(days, now) if days else None
    doc_where: list[Any] = []
    if since is not None:
        doc_where.append(Document.created_at >= since)
    if kind:
        doc_where.append(Document.file_type.in_(KINDS[kind]))

    def records(*cols: Any) -> Any:
        """A select over records, scoped through their document."""
        return select(*cols).join(Document, Invoice.document_id == Document.id).where(*doc_where)

    doc_status = dict(db.execute(select(Document.status, func.count()).where(*doc_where)
                                 .group_by(Document.status)).all())
    doc_type = dict(db.execute(select(Document.file_type, func.count()).where(*doc_where)
                               .group_by(Document.file_type)).all())
    inv_status = dict(db.execute(records(Invoice.status, func.count()).group_by(Invoice.status)).all())
    rec_type = dict(db.execute(records(Invoice.record_type, func.count()).group_by(Invoice.record_type)).all())
    pages, ocr_pages = db.execute(select(func.coalesce(func.sum(Document.page_count), 0),
                                         func.coalesce(func.sum(Document.ocr_page_count), 0)).where(*doc_where)).one()
    issues = db.execute(select(ValidationIssue.code, ValidationIssue.severity, func.count())
                        .join(Invoice, ValidationIssue.invoice_id == Invoice.id)
                        .join(Document, Invoice.document_id == Document.id)
                        .where(*doc_where)
                        .group_by(ValidationIssue.code, ValidationIssue.severity)
                        .order_by(func.count().desc())).all()
    perf = db.execute(select(Document.processing_ms, Document.page_count, Document.completed_at)
                      .where(Document.processing_ms.is_not(None), *doc_where)
                      .order_by(Document.completed_at.desc()).limit(5000)).all()
    ms = [r[0] for r in perf]
    per_page = [r[0] / r[1] for r in perf if r[1]]
    # Kept for earlier clients: documents finished on each of the last 14 days.
    recent = now - timedelta(days=13)
    by_day: Counter[str] = Counter()
    pages_by_day: Counter[str] = Counter()
    for r in perf:
        if r[2] is not None and r[2] >= recent:
            d = r[2].date().isoformat()
            by_day[d] += 1
            pages_by_day[d] += r[1] or 0
    last14 = [(today - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    amounts = db.execute(records(Invoice.currency, func.count(), func.sum(Invoice.total))
                         .where(Invoice.record_type == "invoice", Invoice.status != "rejected")
                         .group_by(Invoice.currency).order_by(func.count().desc())).all()
    jobs = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    oldest = db.scalar(select(func.min(Job.created_at)).where(Job.status == "queued"))
    finished = sum(v for k, v in doc_status.items() if k in ("completed", "needs_review", "failed"))
    failed = doc_status.get("failed", 0)
    recent_failures = db.execute(select(Document.id, Document.filename, Document.error_code, Document.error_message,
                                        Document.completed_at).where(Document.status == "failed", *doc_where)
                                 .order_by(Document.completed_at.desc().nulls_last()).limit(5)).all()
    total_inv = sum(inv_status.values())

    # Uploads over time, split by kind of file; the bucket widens with the range so the chart stays readable.
    if since is not None:
        start = since.date()
    else:
        first = db.scalar(select(func.min(Document.created_at)).where(*doc_where))
        start = min(first.date(), today - timedelta(days=13)) if first else today - timedelta(days=13)
    span = (today - start).days + 1
    bucket = "day" if span <= 62 else "week" if span <= 450 else "month"
    starts: list[date] = []
    cur = _bucket_start(start, bucket)
    while cur <= today:
        starts.append(cur)
        cur = _next_bucket(cur, bucket)
    points = {s: {"documents": 0, "pages": 0, "records": 0, "by_kind": dict.fromkeys(KINDS, 0)} for s in starts}
    for created, ftype, npages in db.execute(select(Document.created_at, Document.file_type, Document.page_count)
                                             .where(*doc_where).order_by(Document.created_at.desc())
                                             .limit(ROW_CAP)).all():
        p = points.get(_bucket_start(created.date(), bucket))
        if p is not None:
            p["documents"] += 1
            p["pages"] += npages or 0
            k = _kind(ftype)
            p["by_kind"][k] = p["by_kind"].get(k, 0) + 1
    for (created,) in db.execute(records(Invoice.created_at).order_by(Invoice.created_at.desc()).limit(ROW_CAP)).all():
        p = points.get(_bucket_start(created.date(), bucket))
        if p is not None:
            p["records"] += 1

    previous = None
    if since is not None and days is not None:
        prev_where = [Document.created_at >= since - timedelta(days=days), Document.created_at < since]
        if kind:
            prev_where.append(Document.file_type.in_(KINDS[kind]))
        previous = {
            "days": days,
            "documents": db.scalar(select(func.count()).select_from(Document).where(*prev_where)) or 0,
            "records": db.scalar(select(func.count()).select_from(Invoice)
                                 .join(Document, Invoice.document_id == Document.id).where(*prev_where)) or 0,
        }

    conf = Counter()
    for (c,) in db.execute(records(Invoice.confidence).limit(ROW_CAP)).all():
        v = min(max(c or 0.0, 0.0), 1.0)
        conf[next(label for label, lo, hi in CONFIDENCE_BUCKETS if lo <= v < hi)] += 1

    suppliers = db.execute(records(func.max(Invoice.supplier_name), func.count(),
                                   func.count(func.distinct(Invoice.currency)), func.max(Invoice.currency),
                                   func.sum(Invoice.total))
                           .where(Invoice.record_type == "invoice", Invoice.status != "rejected",
                                  Invoice.supplier_norm.is_not(None))
                           .group_by(Invoice.supplier_norm)
                           .order_by(func.count().desc(), func.max(Invoice.supplier_name)).limit(8)).all()

    by_kind = Counter({k: 0 for k in KINDS})
    for t, n in doc_type.items():
        by_kind[_kind(t)] += n

    return {
        "scope": {"days": days, "kind": kind, "since": since.isoformat() if since else None},
        "documents": {
            "total": sum(doc_status.values()), "by_status": doc_status, "by_type": doc_type, "by_kind": dict(by_kind),
            "pages": int(pages or 0), "ocr_pages": int(ocr_pages or 0),
            "success_rate": round((finished - failed) / finished, 4) if finished else None,
            "failure_rate": round(failed / finished, 4) if finished else None,
        },
        "records": {
            "total": total_inv, "by_status": inv_status, "by_type": rec_type,
            "straight_through_rate": round(inv_status.get("valid", 0) / total_inv, 4) if total_inv else None,
            "by_confidence": [{"label": label, "min": lo, "max": min(hi, 1.0), "count": conf.get(label, 0)}
                              for label, lo, hi in CONFIDENCE_BUCKETS],
        },
        "issues": [{"code": c, "severity": s, "count": n, "description": ISSUE_CATALOG.get(c, "")}
                   for c, s, n in issues],
        "processing": {
            "documents_measured": len(ms), "avg_ms": int(sum(ms) / len(ms)) if ms else None,
            "p50_ms": _pct(ms, 0.5), "p95_ms": _pct(ms, 0.95),
            "avg_ms_per_page": int(sum(per_page) / len(per_page)) if per_page else None,
            "by_day": [{"day": d, "documents": by_day.get(d, 0), "pages": pages_by_day.get(d, 0)} for d in last14],
        },
        "series": {"bucket": bucket,
                   "points": [{"start": s.isoformat(), **points[s]} for s in starts]},
        "previous": previous,
        "amounts": [{"currency": c or "unknown", "count": n, "total": f"{t:.2f}" if t is not None else None}
                    for c, n, t in amounts],
        "suppliers": [{"name": name, "count": n,
                       "currency": cur if ncur == 1 else None,
                       "total": f"{tot:.2f}" if ncur == 1 and tot is not None else None}
                      for name, n, ncur, cur, tot in suppliers],
        "queue": {"by_status": jobs,
                  "oldest_queued_s": int((utcnow() - oldest).total_seconds()) if oldest else None},
        "recent_failures": [{"id": str(r[0]), "filename": r[1], "error_code": r[2], "error_message": r[3],
                             "at": r[4].isoformat() if r[4] else None} for r in recent_failures],
    }


@router.get("/meta", summary="Configuration visible to the UI: limits, extraction mode, issue catalogue")
def meta(_: CurrentUser = Depends(viewer)) -> dict[str, Any]:
    s = get_settings()
    return {
        "version": __version__,
        "extraction_mode": s.effective_extraction_mode,
        "llm": {"enabled": s.llm_enabled, "model": s.llm_model if s.llm_enabled else None,
                "server_side_refusal_fallback": s.llm_server_fallback if s.llm_enabled else None},
        "search": embedder_status(),
        "limits": {"max_upload_mb": s.max_upload_mb, "max_files_per_upload": s.max_files_per_upload,
                   "max_pdf_pages": s.max_pdf_pages,
                   "extensions": sorted(e.lstrip(".") for e in ALLOWED_EXTENSIONS)},
        "issue_catalog": [{"code": c, "description": d, "severity": ISSUE_SEVERITY.get(c)}
                          for c, d in ISSUE_CATALOG.items()],
    }
