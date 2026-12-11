"""Background worker: ``python -m app.worker``.

Scale horizontally by starting more worker processes (or containers); each
claims jobs independently. ``WORKER_CONCURRENCY`` threads per process overlap
I/O-bound work (LLM calls, DB writes); OCR runs in a shared process pool.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time

from app.core.config import get_settings
from app.core.errors import VerityError
from app.core.logging import configure_logging, job_id_var
from app.pipeline.runner import mark_failed, mark_retrying, process_document
from app.search.index import embed_pending_chunks
from app.worker import queue

log = logging.getLogger("verity.worker")


class Worker:
    def __init__(self, concurrency: int | None = None, name: str | None = None) -> None:
        s = get_settings()
        self.concurrency = max(1, concurrency or s.worker_concurrency)
        self.name = name or f"{socket.gethostname()}-{os.getpid()}"
        self.stop = threading.Event()
        self.threads: list[threading.Thread] = []
        self.processed = 0
        self.last_activity = time.time()

    def start(self) -> None:
        # load the embedding model in the background so the first document is not slowed down
        threading.Thread(target=_warm_up, name="warmup", daemon=True).start()
        for i in range(self.concurrency):
            t = threading.Thread(target=self._loop, args=(f"{self.name}-{i}",), name=f"worker-{i}", daemon=True)
            t.start()
            self.threads.append(t)

    def shutdown(self, timeout: float = 30.0) -> None:
        self.stop.set()
        for t in self.threads:
            t.join(timeout=timeout)

    # ------------------------------------------------------------------ #
    def _loop(self, worker_id: str) -> None:
        s = get_settings()
        last_recover = 0.0
        while not self.stop.is_set():
            try:
                if time.time() - last_recover > 60:
                    queue.recover_stale()
                    last_recover = time.time()
                job = queue.claim(worker_id, kinds=(queue.PROCESS_DOCUMENT, queue.EMBED_CHUNKS))
            except Exception:
                log.exception("job claim failed")
                self.stop.wait(5)
                continue
            if job is None:
                self.stop.wait(s.worker_poll_interval_s)
                continue
            self._execute(job, worker_id)

    def _execute(self, job: queue.ClaimedJob, worker_id: str) -> None:
        token = job_id_var.set(str(job.id))
        beat_stop = threading.Event()

        def beat() -> None:
            while not beat_stop.wait(15):
                try:
                    queue.heartbeat(job.id, worker_id)
                except Exception:  # noqa: BLE001
                    log.warning("heartbeat failed for job %s", job.id)

        hb = threading.Thread(target=beat, daemon=True)
        hb.start()
        try:
            if job.kind == queue.EMBED_CHUNKS:
                if job.document_id is not None:
                    embed_pending_chunks(job.document_id, get_settings())
                queue.complete(job.id)
                return
            if job.kind != queue.PROCESS_DOCUMENT or job.document_id is None:
                queue.fail(job.id, error_code="UNKNOWN_JOB", message=f"unknown job kind {job.kind}", retryable=False)
                return
            status = process_document(job.document_id, job.id, attempt=job.attempts)
            if status == "failed":
                queue.fail(job.id, error_code="DOCUMENT_FAILED", message="document processing failed permanently",
                           retryable=False)
            else:
                queue.complete(job.id)
            self.processed += 1
        except VerityError as exc:
            self._handle_failure(job, exc.code, exc.message, exc.retryable)
        except Exception as exc:
            log.exception("job %s crashed", job.id)
            self._handle_failure(job, "INTERNAL_ERROR", f"{exc.__class__.__name__}: {exc}", True)
        finally:
            beat_stop.set()
            self.last_activity = time.time()
            job_id_var.reset(token)

    def _handle_failure(self, job: queue.ClaimedJob, code: str, message: str, retryable: bool) -> None:
        new_status = queue.fail(job.id, error_code=code, message=message, retryable=retryable)
        if job.document_id is None or job.kind != queue.PROCESS_DOCUMENT:
            return
        if new_status == "queued":
            mark_retrying(job.document_id, job.id, code, message)
        else:
            mark_failed(job.document_id, job.id, code,
                        message if not retryable else f"{message} (gave up after {job.attempts} attempts)")


def _warm_up() -> None:
    try:
        from app.search.embeddings import get_embedder

        get_embedder(get_settings()).embed(["warm-up"])
    except Exception:
        log.warning("embedding warm-up failed", exc_info=True)


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    from app.db.migrate import ensure_schema

    ensure_schema()
    worker = Worker()
    log.info("worker %s started with %d thread(s), OCR workers=%d, extraction=%s", worker.name, worker.concurrency,
             s.ocr_workers, s.effective_extraction_mode)
    stop = threading.Event()

    def _signal(*_):
        log.info("shutdown requested")
        stop.set()

    signal.signal(signal.SIGINT, _signal)
    signal.signal(signal.SIGTERM, _signal)
    worker.start()
    try:
        while not stop.wait(1.0):
            pass
    finally:
        worker.shutdown()
        log.info("worker stopped after %d job(s)", worker.processed)


if __name__ == "__main__":
    main()
