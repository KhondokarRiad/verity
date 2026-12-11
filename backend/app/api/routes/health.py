"""Liveness / readiness probes and Prometheus metrics."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, generate_latest
from sqlalchemy import func, select, text

from app import __version__
from app.core.config import get_settings
from app.db.models import Document, Job
from app.db.session import read_scope
from app.search.embeddings import embedder_status

router = APIRouter(tags=["health"])

QUEUE_DEPTH = Gauge("verity_jobs", "Jobs by status", ["status"])
DOCS = Gauge("verity_documents", "Documents by status", ["status"])


@router.get("/", include_in_schema=False)
def root() -> dict[str, str]:
    return {"name": "Verity Document Intelligence API", "version": __version__, "docs": "/docs",
            "openapi": "/openapi.json", "health": "/api/v1/health"}


@router.get("/api/v1/health", summary="Liveness probe")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/api/v1/ready", summary="Readiness probe: database, OCR engine, search embedder")
def ready(response: Response) -> dict[str, Any]:
    from app.pipeline.runner import ocr_available

    checks: dict[str, Any] = {}
    ok = True
    try:
        with read_scope() as s:
            s.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"error: {exc.__class__.__name__}"
        ok = False
    checks["ocr"] = "ok" if ocr_available() else "unavailable (scanned documents will fail)"
    checks["search"] = embedder_status()
    checks["extraction_mode"] = get_settings().effective_extraction_mode
    if not ok:
        response.status_code = 503
    return {"status": "ready" if ok else "not_ready", "checks": checks}


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    if not get_settings().metrics_enabled:
        return Response(status_code=404)
    try:
        with read_scope() as s:
            for status, n in s.execute(select(Job.status, func.count()).group_by(Job.status)).all():
                QUEUE_DEPTH.labels(status).set(n)
            for status, n in s.execute(select(Document.status, func.count()).group_by(Document.status)).all():
                DOCS.labels(status).set(n)
    except Exception:  # noqa: BLE001 - metrics must render even when the database is down
        logging.getLogger(__name__).warning("metrics: database gauges unavailable")
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
