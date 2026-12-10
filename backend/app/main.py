"""FastAPI application: ``uvicorn app.main:app``."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api.middleware import VerityMiddleware
from app.api.routes import (
    auth,
    documents,
    health,
    invoices,
    jobs,
    reconciliations,
    search,
    stats,
    users,
)
from app.core.config import get_settings
from app.core.errors import VerityError
from app.core.logging import configure_logging, request_id_var

log = logging.getLogger("verity.api")

API_DESCRIPTION = """
**Verity** turns invoices, receipts, scans, photos and spreadsheets into validated, searchable records.

* Upload documents (`POST /api/v1/documents`) - processing runs in the background; poll `/status`.
* Inspect extracted records with field-level provenance (confidence + evidence on the page).
* Review validation issues, correct values (audited, optimistic locking), approve or reject.
* Hybrid keyword + semantic search with natural-language filters.
* Cross-verify documents against each other (PDF vs PDF, PDF vs Excel ledger).

Authenticate with `POST /api/v1/auth/login`, then send `Authorization: Bearer <token>`
(browsers use the httpOnly session cookie set by the same call).
"""


def _error(status: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "request_id": request_id_var.get()}}
    if details:
        body["error"]["details"] = details
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse(status_code=status, content=body, headers=headers)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    from app.db.migrate import ensure_schema
    from app.services.users import seed_users

    ensure_schema()
    seed_users()
    worker = None
    if s.embedded_worker:
        from app.worker.main import Worker

        worker = Worker()
        worker.start()
        app.state.worker = worker
        log.info("embedded worker started (%d thread(s))", worker.concurrency)
    log.info("Verity API %s ready (extraction mode: %s, database: %s)", __version__, s.effective_extraction_mode,
             "sqlite" if s.is_sqlite else "postgresql")
    try:
        yield
    finally:
        if worker is not None:
            worker.shutdown(timeout=10)


def create_app() -> FastAPI:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    app = FastAPI(title="Verity Document Intelligence API", version=__version__, description=API_DESCRIPTION,
                  lifespan=lifespan, docs_url="/docs", redoc_url="/redoc", openapi_url="/openapi.json")

    @app.exception_handler(VerityError)
    async def _verity_error(_: Request, exc: VerityError) -> JSONResponse:
        if exc.http_status >= 500:
            log.error("%s: %s", exc.code, exc.message)
        return _error(exc.http_status, exc.code, exc.message, exc.details or None)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"field": ".".join(str(p) for p in e.get("loc", ()) if p != "body"), "message": e.get("msg")}
                  for e in exc.errors()][:20]
        return _error(422, "VALIDATION_ERROR", "The request is invalid.", {"errors": errors})

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 413: "REQUEST_TOO_LARGE"}.get(exc.status_code, "HTTP_ERROR")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return _error(500, "INTERNAL_ERROR", "An unexpected error occurred. It has been logged.")

    # middleware order: the last added runs first
    app.add_middleware(GZipMiddleware, minimum_size=2048)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
                       expose_headers=["X-Request-ID", "Retry-After"], max_age=600)
    app.add_middleware(VerityMiddleware)

    api = "/api/v1"
    for r in (auth.router, documents.router, invoices.router, jobs.router, search.router, reconciliations.router,
              stats.router, users.router):
        app.include_router(r, prefix=api)
    app.include_router(health.router)
    return app


app = create_app()
