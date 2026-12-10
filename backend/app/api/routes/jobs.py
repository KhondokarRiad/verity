"""Background job inspection and failed-job reprocessing."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, reviewer, viewer
from app.core.errors import NotFoundError
from app.db.models import Document, Job, ProcessingEvent
from app.db.session import get_read_db, session_scope
from app.schemas.api import JobOut, PageOf
from app.worker import queue

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=PageOf[JobOut], summary="List background jobs")
def list_jobs(status: str | None = Query(None, description="queued|running|succeeded|failed"),
              page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
              _: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db)) -> PageOf[JobOut]:
    stmt = select(Job)
    if status:
        stmt = stmt.where(Job.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(select(Job, Document.filename).outerjoin(Document, Document.id == Job.document_id)
                      .where(*([Job.status == status] if status else []))
                      .order_by(Job.created_at.desc(), Job.id).offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for job, filename in rows:
        o = JobOut.model_validate(job)
        o.filename = filename
        items.append(o)
    return PageOf[JobOut](items=items, total=total, page=page, page_size=page_size)


@router.get("/{job_id}", response_model=JobOut, summary="One job")
def get_job(job_id: uuid.UUID, _: CurrentUser = Depends(viewer), db: Session = Depends(get_read_db)) -> JobOut:
    job = db.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job not found.")
    out = JobOut.model_validate(job)
    if job.document_id:
        doc = db.get(Document, job.document_id)
        out.filename = doc.filename if doc else None
    return out


class ReprocessFailedIn(BaseModel):
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=1000,
                                                 description="Limit to these documents (default: all failed)")


class ReprocessFailedOut(BaseModel):
    requeued: int
    document_ids: list[uuid.UUID]


@router.post("/reprocess-failed", response_model=ReprocessFailedOut, status_code=202,
             summary="Re-queue every failed document (or the given ones)")
def reprocess_failed(body: ReprocessFailedIn | None = None, user: CurrentUser = Depends(reviewer)) -> ReprocessFailedOut:
    with session_scope() as db:
        jobs = queue.requeue_failed(db, body.document_ids if body else None)
        for j in jobs:
            db.add(ProcessingEvent(document_id=j.document_id, stage="reprocess", level="info",
                                   message=f"failed document re-queued by {user.email}", details={}))
        ids = [j.document_id for j in jobs if j.document_id]
    return ReprocessFailedOut(requeued=len(ids), document_ids=ids)
