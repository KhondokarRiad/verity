"""Durable job queue: exclusivity, retries with backoff, crash recovery, failure handling, deferred indexing."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pymupdf
import pytest
from conftest import drain, process, upload
from sqlalchemy import update

API = "/api/v1"


def fast_forward(document_id: str | None = None) -> None:
    """Skip the retry backoff of queued jobs."""
    from app.db.models import Job
    from app.db.session import session_scope
    from app.worker import queue

    with session_scope() as s:
        q = update(Job).where(Job.status == "queued").values(run_after=queue.now() - timedelta(seconds=1))
        if document_id:
            q = q.where(Job.document_id == uuid.UUID(document_id))
        s.execute(q)


def doc(client, h, doc_id: str) -> dict:
    return client.get(f"{API}/documents/{doc_id}", headers=h).json()


def jobs_of(client, h, doc_id: str) -> list[dict]:
    return client.get(f"{API}/jobs", params={"document_id": doc_id}, headers=h).json()["items"]


# --------------------------------------------------------------------------- queue primitives
def test_claim_is_exclusive_and_retries_back_off(client):
    from app.db.models import Job
    from app.db.session import session_scope
    from app.worker import queue

    with session_scope() as s:
        job = queue.enqueue(s, kind="selftest", document_id=None, max_attempts=2)
        s.flush()
        jid = job.id
    first = queue.claim("w1", kinds=("selftest",))
    assert first is not None and first.id == jid and first.attempts == 1
    assert queue.claim("w2", kinds=("selftest",)) is None  # a running job is never handed out twice

    assert queue.fail(jid, error_code="LLM_UNAVAILABLE", message="upstream 529", retryable=True) == "queued"
    with session_scope() as s:
        j = s.get(Job, jid)
        assert j.run_after > queue.now() and j.error_code == "LLM_UNAVAILABLE"
    assert queue.claim("w1", kinds=("selftest",)) is None  # still backing off
    fast_forward()
    again = queue.claim("w1", kinds=("selftest",))
    assert again is not None and again.attempts == 2
    assert queue.fail(jid, error_code="LLM_UNAVAILABLE", message="upstream 529", retryable=True) == "failed"


def test_permanent_errors_are_not_retried(client):
    from app.db.session import session_scope
    from app.worker import queue

    with session_scope() as s:
        job = queue.enqueue(s, kind="selftest2", document_id=None)
        s.flush()
        jid = job.id
    assert queue.claim("w", kinds=("selftest2",)) is not None
    assert queue.fail(jid, error_code="CORRUPTED_FILE", message="bad", retryable=False) == "failed"


# --------------------------------------------------------------------------- worker behaviour
def test_crashed_worker_is_recovered(client, reviewer_h, corpus, settings):
    from app.db.models import Job
    from app.db.session import session_scope
    from app.worker import queue

    body = upload(client, reviewer_h, ("heldout_grid.pdf", corpus["heldout_grid.pdf"].read()))
    doc_id = body["documents"][0]["id"]
    claimed = queue.claim("worker-that-dies")  # claimed, then the process "dies" before finishing
    assert claimed is not None and str(claimed.document_id) == doc_id
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == claimed.id)
                  .values(heartbeat_at=queue.now() - timedelta(seconds=settings.job_stale_after_s + 60)))
    assert queue.recover_stale() == 1
    d = doc(client, reviewer_h, doc_id)
    assert d["status"] == "queued" and d["stage"] == "retry_scheduled"
    drain()
    assert doc(client, reviewer_h, doc_id)["status"] in ("completed", "needs_review")
    hist = client.get(f"{API}/documents/{doc_id}/history", headers=reviewer_h).json()
    assert "recovered" in {e["stage"] for e in hist["events"]}


def test_transient_error_is_retried_then_succeeds(client, reviewer_h, corpus, monkeypatch):
    from app.core.errors import TransientError
    from app.pipeline.extract import service

    real = service.ExtractionService.extract_pages
    calls = {"n": 0}

    def flaky(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TransientError("LLM service error 529", code="LLM_UNAVAILABLE")
        return real(self, *a, **k)

    monkeypatch.setattr(service.ExtractionService, "extract_pages", flaky)
    body = upload(client, reviewer_h, ("european.pdf", corpus["european.pdf"].read()))
    doc_id = body["documents"][0]["id"]
    drain()
    d = doc(client, reviewer_h, doc_id)
    assert (d["status"], d["stage"]) == ("queued", "retry_scheduled")
    [job] = jobs_of(client, reviewer_h, doc_id)
    assert job["status"] == "queued" and job["attempts"] == 1 and job["error_code"] == "LLM_UNAVAILABLE"
    fast_forward(doc_id)
    drain()
    assert doc(client, reviewer_h, doc_id)["status"] in ("completed", "needs_review")
    [job] = jobs_of(client, reviewer_h, doc_id)
    assert job["status"] == "succeeded" and job["attempts"] == 2


def test_unexpected_crash_gives_up_after_max_attempts(client, reviewer_h, corpus, monkeypatch, settings):
    from app.pipeline import runner

    def boom(*a, **k):
        raise RuntimeError("simulated bug")

    monkeypatch.setattr(runner, "_run", boom)
    body = upload(client, reviewer_h, ("invoice.xls", corpus["invoice.xls"].read()))
    doc_id = body["documents"][0]["id"]
    for _ in range(settings.job_max_attempts):
        drain()
        fast_forward(doc_id)
    d = doc(client, reviewer_h, doc_id)
    assert d["status"] == "failed" and d["error_code"] == "INTERNAL_ERROR"
    assert f"gave up after {settings.job_max_attempts} attempts" in d["error_message"]
    [job] = jobs_of(client, reviewer_h, doc_id)
    assert job["status"] == "failed" and job["attempts"] == settings.job_max_attempts

    # once the bug is fixed, failed documents can be re-queued in bulk
    monkeypatch.undo()
    r = client.post(f"{API}/jobs/reprocess-failed", headers=reviewer_h, json={"document_ids": [doc_id]})
    assert r.status_code == 202 and r.json()["requeued"] == 1
    drain()
    assert doc(client, reviewer_h, doc_id)["status"] in ("completed", "needs_review")


# --------------------------------------------------------------------------- failure scenarios
def test_broken_files_fail_gracefully(client, reviewer_h, corpus):
    docs = process(client, reviewer_h, *[(n, corpus[n].read()) for n in
                                         ("encrypted.pdf", "truncated.pdf", "damaged.xlsx", "blank_scan.pdf")])
    got = {d["filename"]: (d["status"], d["error_code"]) for d in docs}
    assert got == {
        "encrypted.pdf": ("failed", "ENCRYPTED_FILE"),
        "truncated.pdf": ("failed", "CORRUPTED_FILE"),
        "damaged.xlsx": ("failed", "CORRUPTED_FILE"),
        "blank_scan.pdf": ("failed", "NO_READABLE_CONTENT"),
    }
    assert all(d["error_message"] and len(d["error_message"]) > 20 for d in docs)
    for d in docs:  # permanent problems are not retried
        assert all(j["status"] == "failed" and j["attempts"] <= 1 for j in jobs_of(client, reviewer_h, d["id"]))


def test_document_without_invoice(client, reviewer_h):
    letter = pymupdf.open()
    letter.new_page().insert_text((72, 90), "Dear Ms. Patel,\n\nThank you for meeting with us on Tuesday.\n"
                                  "Our team will begin the office refurbishment next month.\n\nKind regards,\nJames",
                                  fontsize=11)
    [d] = process(client, reviewer_h, ("letter.pdf", letter.tobytes()))
    assert d["status"] == "needs_review" and d["invoice_count"] == 0
    assert "NO_INVOICE_FOUND" in {i["code"] for i in d["document_issues"]}
    assert d["issue_count"] == 1  # document-level issues count too


@pytest.mark.slow
def test_long_documents_index_in_the_background(client, reviewer_h, corpus, settings):
    from app.db.session import read_scope
    from app.search.index import pending_embeddings
    from app.worker import queue
    from app.worker.main import Worker

    old = settings.inline_embed_max_chunks
    settings.inline_embed_max_chunks = 1
    try:
        body = upload(client, reviewer_h, ("multipage.pdf", corpus["multipage.pdf"].read()))
        doc_id = body["documents"][0]["id"]
        job = queue.claim("pytest", kinds=(queue.PROCESS_DOCUMENT,))
        Worker(concurrency=1)._execute(job, "pytest")
        assert doc(client, reviewer_h, doc_id)["status"] in ("completed", "needs_review")  # usable immediately
        with read_scope() as s:
            assert pending_embeddings(s, uuid.UUID(doc_id)) > 0
        kinds = {j["kind"] for j in jobs_of(client, reviewer_h, doc_id)}
        assert kinds == {"process_document", "embed_chunks"}
        number = corpus["multipage.pdf"].spec.number
        hits = client.get(f"{API}/search", params={"q": number, "mode": "keyword"}, headers=reviewer_h).json()["results"]
        assert hits  # keyword search works before the vectors exist
        drain()
        with read_scope() as s:
            assert pending_embeddings(s, uuid.UUID(doc_id)) == 0
    finally:
        settings.inline_embed_max_chunks = old
