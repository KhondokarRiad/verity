"""Durable, database-backed job queue.

Why not Redis/BullMQ: the queue lives in the same database as the documents, so
enqueueing is *transactional* with the upload (a job can never reference a file
that failed to commit, and vice versa), and one fewer service has to be operated.

* claim:     PostgreSQL ``SELECT ... FOR UPDATE SKIP LOCKED`` (many workers, no
             double-claims); SQLite serialises claims with ``BEGIN IMMEDIATE``.
* retries:   transient failures are retried with exponential backoff + jitter.
* dead jobs: permanent failures / exhausted retries end in ``failed`` and can be
             re-queued from the API ("reprocess failed jobs").
* recovery:  running jobs whose heartbeat is older than ``JOB_STALE_AFTER_S``
             (worker crashed / killed) are put back in the queue.
"""

from __future__ import annotations

import logging
import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Job
from app.db.session import session_scope

log = logging.getLogger(__name__)

PROCESS_DOCUMENT = "process_document"
EMBED_CHUNKS = "embed_chunks"  # deferred semantic indexing of long documents


def now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    kind: str
    document_id: uuid.UUID | None
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def enqueue(session: Session, *, kind: str, document_id: uuid.UUID | None, payload: dict[str, Any] | None = None,
            priority: int = 0, max_attempts: int | None = None) -> Job:
    job = Job(kind=kind, document_id=document_id, payload=payload or {}, priority=priority, status="queued",
              max_attempts=max_attempts or get_settings().job_max_attempts, run_after=now(), created_at=now())
    session.add(job)
    return job


def claim(worker_id: str, kinds: tuple[str, ...] = (PROCESS_DOCUMENT,)) -> ClaimedJob | None:
    with session_scope() as s:
        q = (select(Job).where(Job.status == "queued", Job.run_after <= now(), Job.kind.in_(kinds))
             .order_by(Job.priority.desc(), Job.created_at).limit(1))
        if s.bind is not None and s.bind.dialect.name == "postgresql":
            q = q.with_for_update(skip_locked=True)
        job = s.scalars(q).first()
        if job is None:
            return None
        t = now()
        job.status, job.locked_by, job.locked_at, job.heartbeat_at = "running", worker_id, t, t
        job.attempts += 1
        job.started_at = t
        return ClaimedJob(job.id, job.kind, job.document_id, dict(job.payload or {}), job.attempts, job.max_attempts)


def heartbeat(job_id: uuid.UUID, worker_id: str) -> None:
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == job_id, Job.locked_by == worker_id).values(heartbeat_at=now()))


def complete(job_id: uuid.UUID) -> None:
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == job_id).values(status="succeeded", finished_at=now(), locked_by=None))


def fail(job_id: uuid.UUID, *, error_code: str, message: str, retryable: bool) -> str:
    """Record a failure. Returns the new status: ``queued`` (retry) or ``failed``."""
    s_ = get_settings()
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            return "failed"
        job.last_error, job.error_code, job.locked_by = message[:4000], error_code, None
        if retryable and job.attempts < job.max_attempts:
            delay = s_.job_backoff_base_s * (2 ** (job.attempts - 1)) * (0.8 + 0.4 * random.random())
            job.status, job.run_after = "queued", now() + timedelta(seconds=delay)
        else:
            job.status, job.finished_at = "failed", now()
        return job.status


def recover_stale() -> int:
    """Re-queue jobs whose worker stopped heart-beating."""
    cutoff = now() - timedelta(seconds=get_settings().job_stale_after_s)
    with session_scope() as s:
        from app.db.models import Document, ProcessingEvent

        stale = list(s.scalars(select(Job).where(Job.status == "running", Job.heartbeat_at < cutoff)))
        for job in stale:
            log.warning("re-queueing stale job %s (worker %s)", job.id, job.locked_by)
            doc = s.get(Document, job.document_id) if job.document_id and job.kind == PROCESS_DOCUMENT else None
            if job.attempts >= job.max_attempts:
                job.status, job.finished_at = "failed", now()
                job.error_code, job.last_error = "WORKER_LOST", "worker stopped responding; retries exhausted"
                if doc is not None:
                    doc.status, doc.stage = "failed", "failed"
                    doc.error_code = "WORKER_LOST"
                    doc.error_message = "The worker processing this document stopped responding; retries exhausted."
            else:
                job.status, job.locked_by, job.run_after = "queued", None, now()
                if doc is not None:
                    doc.status, doc.stage = "queued", "retry_scheduled"
            if doc is not None:
                s.add(ProcessingEvent(document_id=doc.id, job_id=job.id, stage="recovered", level="warning",
                                      message=f"worker {job.locked_by} stopped responding; job "
                                              f"{'failed' if job.status == 'failed' else 're-queued'}", details={}))
        return len(stale)


def requeue_failed(session: Session, document_ids: list[uuid.UUID] | None = None) -> list[Job]:
    """Create fresh jobs for failed documents (used by the reprocess endpoints)."""
    from app.db.models import Document

    q = select(Document).where(Document.status == "failed")
    if document_ids:
        q = q.where(Document.id.in_(document_ids))
    jobs = []
    for doc in session.scalars(q):
        doc.status, doc.stage, doc.progress, doc.error_code, doc.error_message = "queued", "queued", 0.0, None, None
        jobs.append(enqueue(session, kind=PROCESS_DOCUMENT, document_id=doc.id, payload={"reprocess": True},
                            priority=1))
    return jobs
