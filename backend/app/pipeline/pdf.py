"""PDF processing: digital text fast-path + OCR fallback for scanned pages.

* Each page is first read through its text layer (milliseconds per page).
* Pages without a usable text layer (scans, or broken font encodings that
  produce gibberish) are rendered and OCR'd in parallel worker processes.
* Damaged files are opened in MuPDF's repair mode; individual broken pages are
  isolated (recorded as failed pages) instead of failing the whole document.
"""

from __future__ import annotations

import logging
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pymupdf

from app.core.errors import CorruptedFileError, EncryptedFileError, FileTooLargeError
from app.pipeline.layout import PageContent, Word, group_words_into_lines
from app.pipeline.ocr_pool import OcrOptions, failed_page, run_ocr

log = logging.getLogger(__name__)

pymupdf.TOOLS.mupdf_display_errors(False)


def open_pdf(path: Path | str, max_pages: int | None = None) -> pymupdf.Document:
    try:
        doc = pymupdf.open(str(path), filetype="pdf")
    except Exception as exc:  # FileDataError, RuntimeError, ...
        raise CorruptedFileError(f"PDF could not be opened: {exc}") from exc
    if doc.needs_pass and not doc.authenticate(""):
        doc.close()
        raise EncryptedFileError("The PDF is password protected.")
    if doc.page_count == 0:
        doc.close()
        raise CorruptedFileError("The PDF contains no readable pages.")
    if max_pages and doc.page_count > max_pages:
        n = doc.page_count
        doc.close()
        raise FileTooLargeError(f"PDF has {n} pages; the limit is {max_pages}.")
    return doc


def render_page_gray(page: pymupdf.Page, dpi: int) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8)
    if pix.stride != pix.width:
        arr = arr.reshape(pix.height, pix.stride)[:, : pix.width]
    else:
        arr = arr.reshape(pix.height, pix.width)
    return arr.copy()


def _text_is_usable(text: str, min_chars: int) -> bool:
    stripped = "".join(text.split())
    if len(stripped) < min_chars:
        return False
    bad = sum(1 for ch in stripped if ch == "�" or (ord(ch) < 32) or 0xE000 <= ord(ch) <= 0xF8FF)
    alnum = sum(1 for ch in stripped if ch.isalnum())
    # broken font encodings yield replacement / private-use glyphs, few letters
    return bad / len(stripped) < 0.1 and alnum / len(stripped) > 0.4


def extract_digital_page(page: pymupdf.Page, number: int, min_chars: int) -> PageContent | None:
    t0 = time.perf_counter()
    raw_words = page.get_text("words", sort=False)
    text = " ".join(w[4] for w in raw_words)
    if not _text_is_usable(text, min_chars):
        return None
    words = [
        Word(unicodedata.normalize("NFKC", w[4]), float(w[0]), float(w[1]), float(w[2]), float(w[3]), 100.0)
        for w in raw_words
    ]
    keys = [(w[5], w[6]) for w in raw_words]  # MuPDF (block, line) ids
    lines = group_words_into_lines(words, number, line_keys=keys)
    rect = page.rect
    return PageContent(
        number=number,
        width=float(rect.width),
        height=float(rect.height),
        source="text",
        lines=lines,
        duration_ms=int((time.perf_counter() - t0) * 1000),
        meta={"rotation": 0, "skew": 0.0},
    )


def process_pdf(
    path: Path,
    *,
    ocr_options: OcrOptions,
    ocr_workers: int,
    min_chars: int = 40,
    max_pages: int | None = None,
    ocr_available: bool = True,
    on_page: Callable[[PageContent], None] | None = None,
    on_total: Callable[[int], None] | None = None,
) -> tuple[list[PageContent], dict]:
    """Return (pages, metadata). Pages are ordered by page number."""
    doc = open_pdf(path, max_pages)
    meta = {
        "page_count": doc.page_count,
        "repaired": bool(getattr(doc, "is_repaired", False)),
        "pdf_metadata": {k: v for k, v in (doc.metadata or {}).items() if v},
    }
    if on_total:
        on_total(doc.page_count)
    pages: list[PageContent] = []
    need_ocr: list[int] = []
    try:
        for i in range(doc.page_count):
            n = i + 1
            try:
                pc = extract_digital_page(doc[i], n, min_chars)
            except Exception as exc:  # noqa: BLE001 - corrupt content stream on one page
                log.warning("page text extraction failed", extra={"page": n, "error": str(exc)})
                pc = None
            if pc is not None:
                pages.append(pc)
                if on_page:
                    on_page(pc)
            else:
                need_ocr.append(n)
    finally:
        doc.close()

    if need_ocr:
        if not ocr_available:
            for n in need_ocr:
                fp = failed_page(n, "Page has no text layer and the OCR engine is unavailable")
                pages.append(fp)
                if on_page:
                    on_page(fp)
        else:
            pages.extend(
                run_ocr("pdf", str(path), need_ocr, ocr_options, workers=ocr_workers, on_page=on_page)
            )
    pages.sort(key=lambda p: p.number)
    meta["ocr_pages"] = len(need_ocr)
    meta["text_pages"] = sum(1 for p in pages if p.source == "text")
    meta["failed_pages"] = [p.number for p in pages if p.source == "failed"]
    return pages, meta


def render_preview(path: Path, page_number: int, *, max_width: int = 1400,
                   rotation: int = 0, skew: float = 0.0) -> bytes:
    """Render a page as JPEG for the UI, applying the same geometric
    normalisation as OCR so evidence boxes line up."""
    from app.pipeline.image import encode_preview

    with open_pdf(path) as doc:
        if not 1 <= page_number <= doc.page_count:
            raise IndexError(page_number)
        page = doc[page_number - 1]
        zoom = max_width / max(page.rect.width, 1)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)
        arr = arr[:, : pix.width * pix.n].reshape(pix.height, pix.width, pix.n)
        return encode_preview(arr, rotation=rotation, skew=skew, max_width=max_width)
