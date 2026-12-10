"""Dashboard statistics, configuration metadata and the issue catalogue."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends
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


def _pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return int(round(v[lo] + (v[hi] - v[lo]) * (k - lo)))


@router.get("/stats", summary="Dashboard statistics")
def stats(_: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db)) -> dict[str, Any]:
    doc_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    doc_type = dict(db.execute(select(Document.file_type, func.count()).group_by(Document.file_type)).all())
    inv_status = dict(db.execute(select(Invoice.status, func.count()).group_by(Invoice.status)).all())
    rec_type = dict(db.execute(select(Invoice.record_type, func.count()).group_by(Invoice.record_type)).all())
    pages, ocr_pages = db.execute(select(func.coalesce(func.sum(Document.page_count), 0),
                                         func.coalesce(func.sum(Document.ocr_page_count), 0))).one()
    issues = db.execute(select(ValidationIssue.code, ValidationIssue.severity, func.count())
                        .where(ValidationIssue.invoice_id.is_not(None))
                        .group_by(ValidationIssue.code, ValidationIssue.severity)
                        .order_by(func.count().desc())).all()
    perf = db.execute(select(Document.processing_ms, Document.page_count, Document.completed_at)
                      .where(Document.processing_ms.is_not(None)).order_by(Document.completed_at.desc())
                      .limit(5000)).all()
    ms = [r[0] for r in perf]
    per_page = [r[0] / r[1] for r in perf if r[1]]
    since = utcnow() - timedelta(days=13)
    by_day: Counter[str] = Counter()
    pages_by_day: Counter[str] = Counter()
    for r in perf:
        if r[2] is not None and r[2] >= since:
            d = r[2].date().isoformat()
            by_day[d] += 1
            pages_by_day[d] += r[1] or 0
    today = utcnow().date()
    days = [(today - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    amounts = db.execute(select(Invoice.currency, func.count(), func.sum(Invoice.total))
                         .where(Invoice.record_type == "invoice", Invoice.status != "rejected")
                         .group_by(Invoice.currency).order_by(func.count().desc())).all()
    jobs = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    oldest = db.scalar(select(func.min(Job.created_at)).where(Job.status == "queued"))
    finished = sum(v for k, v in doc_status.items() if k in ("completed", "needs_review", "failed"))
    failed = doc_status.get("failed", 0)
    recent_failures = db.execute(select(Document.id, Document.filename, Document.error_code, Document.error_message,
                                        Document.completed_at).where(Document.status == "failed")
                                 .order_by(Document.completed_at.desc().nulls_last()).limit(5)).all()
    total_inv = sum(inv_status.values())
    return {
        "documents": {
            "total": sum(doc_status.values()), "by_status": doc_status, "by_type": doc_type,
            "pages": int(pages or 0), "ocr_pages": int(ocr_pages or 0),
            "success_rate": round((finished - failed) / finished, 4) if finished else None,
            "failure_rate": round(failed / finished, 4) if finished else None,
        },
        "records": {
            "total": total_inv, "by_status": inv_status, "by_type": rec_type,
            "straight_through_rate": round(inv_status.get("valid", 0) / total_inv, 4) if total_inv else None,
        },
        "issues": [{"code": c, "severity": s, "count": n, "description": ISSUE_CATALOG.get(c, "")}
                   for c, s, n in issues],
        "processing": {
            "documents_measured": len(ms), "avg_ms": int(sum(ms) / len(ms)) if ms else None,
            "p50_ms": _pct(ms, 0.5), "p95_ms": _pct(ms, 0.95),
            "avg_ms_per_page": int(sum(per_page) / len(per_page)) if per_page else None,
            "by_day": [{"day": d, "documents": by_day.get(d, 0), "pages": pages_by_day.get(d, 0)} for d in days],
        },
        "amounts": [{"currency": c or "unknown", "count": n, "total": f"{t:.2f}" if t is not None else None}
                    for c, n, t in amounts],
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
