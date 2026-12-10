"""Parallel OCR across pages using a persistent process pool.

Workers receive only *(path, page indices)* — never pixel buffers — and open
the file themselves, so inter-process traffic stays tiny even for 1000-page
scans. A crashed worker (BrokenProcessPool) transparently recreates the pool.
"""

from __future__ import annotations

import atexit
import logging
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass

from app.pipeline.layout import PageContent

log = logging.getLogger(__name__)

_pool: ProcessPoolExecutor | None = None
_pool_size = 0
_lock = threading.Lock()


@dataclass(frozen=True)
class OcrOptions:
    tesseract_cmd: str | None
    lang: str = "eng"
    dpi: int = 300
    min_conf_retry: float = 72.0


def _get_pool(size: int) -> ProcessPoolExecutor:
    global _pool, _pool_size
    with _lock:
        if _pool is None or _pool_size != size:
            if _pool is not None:
                _pool.shutdown(wait=False, cancel_futures=True)
            _pool = ProcessPoolExecutor(max_workers=size)
            _pool_size = size
        return _pool


def _reset_pool() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None


@atexit.register
def _shutdown() -> None:  # pragma: no cover
    _reset_pool()


def failed_page(number: int, error: str) -> PageContent:
    return PageContent(number=number, width=0, height=0, source="failed", error=error[:500])


# --- task executed inside worker processes ---------------------------------
def ocr_task(kind: str, path: str, numbers: list[int], opts: OcrOptions) -> list[PageContent]:
    from app.pipeline import ocr

    ocr.configure(opts.tesseract_cmd)
    out: list[PageContent] = []
    if kind == "pdf":
        import pymupdf

        from app.pipeline.pdf import render_page_gray

        with pymupdf.open(path) as doc:
            for n in numbers:
                try:
                    gray = render_page_gray(doc[n - 1], opts.dpi)
                    out.append(ocr.ocr_image(gray, n, lang=opts.lang, min_conf_retry=opts.min_conf_retry))
                except Exception as exc:  # noqa: BLE001 - isolate per-page failures
                    out.append(failed_page(n, f"OCR failed: {exc}"))
    else:
        from app.pipeline.image import load_frame_gray

        for n in numbers:
            try:
                gray = load_frame_gray(path, n - 1)
                out.append(ocr.ocr_image(gray, n, lang=opts.lang, min_conf_retry=opts.min_conf_retry))
            except Exception as exc:  # noqa: BLE001
                out.append(failed_page(n, f"OCR failed: {exc}"))
    return out


def run_ocr(
    kind: str,
    path: str,
    numbers: Iterable[int],
    opts: OcrOptions,
    *,
    workers: int,
    on_page: Callable[[PageContent], None] | None = None,
) -> list[PageContent]:
    """OCR the given 1-based page numbers, in parallel when worthwhile."""
    numbers = list(numbers)
    if not numbers:
        return []
    results: list[PageContent] = []

    def _emit(pages: list[PageContent]) -> None:
        for p in pages:
            results.append(p)
            if on_page:
                on_page(p)

    if workers <= 1 or len(numbers) <= 2:
        for n in numbers:
            _emit(ocr_task(kind, path, [n], opts))
        return sorted(results, key=lambda p: p.number)

    # small batches keep all workers busy and give smooth progress updates
    batch = 1 if len(numbers) <= workers * 4 else 2
    batches = [numbers[i : i + batch] for i in range(0, len(numbers), batch)]
    t0 = time.perf_counter()
    for attempt in range(2):
        pool = _get_pool(min(workers, len(batches)) if attempt == 0 else workers)
        try:
            futures: dict[Future, list[int]] = {
                pool.submit(ocr_task, kind, path, b, opts): b for b in batches
            }
            for fut in as_completed(futures):
                _emit(fut.result())
            break
        except BrokenProcessPool:
            log.warning("OCR pool broke; recreating and retrying remaining pages")
            _reset_pool()
            done = {p.number for p in results}
            batches = [[n] for n in numbers if n not in done]
            if attempt == 1:
                _emit([failed_page(n, "OCR worker crashed") for b in batches for n in b])
    log.info("ocr finished", extra={"pages": len(numbers), "seconds": round(time.perf_counter() - t0, 2)})
    return sorted(results, key=lambda p: p.number)
