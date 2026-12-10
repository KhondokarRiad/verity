"""Tesseract OCR with quality-adaptive retries.

Pass 1 runs on the *standard* preprocessed image. If the mean word confidence
is below ``min_conf_retry`` (or almost no text was found) an *aggressive*
preprocessing pass is tried, and if the page still looks unreadable, Tesseract
OSD is used to detect 90/180/270 degree rotation. The best-scoring attempt wins.

This module is imported inside OCR worker processes, so it keeps imports light.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from app.pipeline.layout import PageContent, Word, group_words_into_lines
from app.pipeline.preprocess import (
    Prepared,
    prepare,
    quality_metrics,
    rotate_orthogonal,
)

log = logging.getLogger(__name__)

# Tesseract is multi-threaded via OpenMP; we parallelise across pages instead,
# so limit each Tesseract process to one thread to avoid oversubscription.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

_configured_cmd: str | None = None


class OcrUnavailableError(RuntimeError):
    pass


def configure(cmd: str | None) -> None:
    global _configured_cmd
    import pytesseract

    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    _configured_cmd = cmd


def tesseract_available(cmd: str | None = None) -> bool:
    import pytesseract

    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:  # noqa: BLE001
        return False


@dataclass
class OcrAttempt:
    words: list[Word]
    mean_conf: float
    prepared: Prepared
    keys: list[tuple] = field(default_factory=list)
    rotation: int = 0
    psm: int = 3
    notes: list[str] = field(default_factory=list)

    @property
    def score(self) -> float:
        # favour confident *and* complete readings
        return self.mean_conf * min(1.0, len(self.words) / 40.0) ** 0.25


def _run_tesseract(img: np.ndarray, lang: str, psm: int) -> tuple[list[Word], float, list[tuple]]:
    import pytesseract
    from pytesseract import Output

    pil = Image.fromarray(img)
    data = pytesseract.image_to_data(
        pil, lang=lang, config=f"--oem 1 --psm {psm}", output_type=Output.DICT
    )
    words: list[Word] = []
    keys: list[tuple] = []
    total_w = 0.0
    weighted = 0.0
    for text, conf, left, top, width, height, blk, par, lno in zip(
        data["text"], data["conf"], data["left"], data["top"], data["width"], data["height"],
        data["block_num"], data["par_num"], data["line_num"], strict=False,
    ):
        text = (text or "").strip()
        try:
            c = float(conf)
        except (TypeError, ValueError):
            c = -1.0
        if not text or c < 0:
            continue
        # isolated low-confidence punctuation is almost always noise
        if c < 30 and not any(ch.isalnum() for ch in text):
            continue
        words.append(Word(text, float(left), float(top), float(left + width), float(top + height), c))
        keys.append((blk, par, lno))
        weight = max(len(text), 1)
        total_w += weight
        weighted += c * weight
    mean = weighted / total_w if total_w else 0.0
    words, keys = _postprocess_words(words, keys)
    return words, mean, keys


_DOLLAR_MISREAD = re.compile(r"^[S§](?=\d{1,3}(?:,\d{3})*\.\d{2}\b)")
_DECIMAL_FRAGMENT = re.compile(r"^[.,]\d{1,2}(?:\D{0,2})$")


def _postprocess_words(words: list[Word], keys: list[tuple]) -> tuple[list[Word], list[tuple]]:
    """Repair the most common, unambiguous OCR token errors on financial documents.

    * ``S1,234.56`` / ``§1,234.56`` -> ``$1,234.56`` (dollar sign read as a letter)
    * ``34.431 ,88`` -> ``34.431,88`` (decimal part split into its own token)
    Nothing else is rewritten: ambiguous repairs are left to the arithmetic checks.
    """
    out_w: list[Word] = []
    out_k: list[tuple] = []
    for w, k in zip(words, keys, strict=False):
        text = _DOLLAR_MISREAD.sub("$", w.text)
        if out_w and out_k[-1] == k and _DECIMAL_FRAGMENT.match(text):
            prev = out_w[-1]
            gap = w.x0 - prev.x1
            if prev.text[-1:].isdigit() and gap < 0.8 * max(prev.height, 1.0):
                out_w[-1] = Word(prev.text + text, prev.x0, min(prev.y0, w.y0), w.x1, max(prev.y1, w.y1),
                                 min(prev.conf, w.conf))
                continue
        out_w.append(Word(text, w.x0, w.y0, w.x1, w.y1, w.conf) if text != w.text else w)
        out_k.append(k)
    return out_w, out_k


def _attempt(gray: np.ndarray, variant: str, lang: str, psm: int, rotation: int = 0) -> OcrAttempt:
    prepared = prepare(rotate_orthogonal(gray, rotation), variant)
    words, mean, keys = _run_tesseract(prepared.image, lang, psm)
    return OcrAttempt(words, mean, prepared, keys, rotation, psm)


def _detect_rotation(gray: np.ndarray) -> int:
    import pytesseract

    try:
        osd = pytesseract.image_to_osd(Image.fromarray(gray), config="--psm 0")
    except Exception:  # noqa: BLE001 - OSD fails on pages with little text
        return 0
    for line in osd.splitlines():
        if line.startswith("Rotate:"):
            try:
                return int(line.split(":")[1].strip()) % 360
            except ValueError:
                return 0
    return 0


def ocr_image(
    gray: np.ndarray,
    page_number: int,
    *,
    lang: str = "eng",
    min_conf_retry: float = 72.0,
) -> PageContent:
    """OCR a grayscale page image into a :class:`PageContent`."""
    t0 = time.perf_counter()
    q = quality_metrics(gray)
    attempts = [_attempt(gray, "standard", lang, psm=3)]
    best = attempts[0]

    if best.mean_conf < min_conf_retry or len(best.words) < 8:
        attempts.append(_attempt(gray, "aggressive", lang, psm=3))
        attempts.append(_attempt(gray, "standard", lang, psm=11))
        best = max(attempts, key=lambda a: a.score)

    if best.mean_conf < 45 or len(best.words) < 5:
        rot = _detect_rotation(best.prepared.image if best.rotation == 0 else gray)
        if rot:
            rotated = _attempt(gray, "standard", lang, psm=3, rotation=rot)
            attempts.append(rotated)
            best = max(attempts, key=lambda a: a.score)

    img = best.prepared.image
    height, width = img.shape[:2]
    lines = group_words_into_lines(best.words, page_number, line_keys=best.keys or None)
    notes = list(best.prepared.notes)
    if best.rotation:
        notes.append(f"rotated {best.rotation} deg (OSD)")
    if len(attempts) > 1:
        notes.append(f"best of {len(attempts)} OCR attempts ({best.prepared.variant}, psm {best.psm})")
    return PageContent(
        number=page_number,
        width=float(width),
        height=float(height),
        source="ocr",
        lines=lines,
        ocr_confidence=round(best.mean_conf, 2),
        duration_ms=int((time.perf_counter() - t0) * 1000),
        meta={
            "variant": best.prepared.variant,
            "psm": best.psm,
            "rotation": best.rotation,
            "skew": best.prepared.skew,
            "scale": best.prepared.scale,
            "attempts": len(attempts),
            "quality": {k: round(v, 2) for k, v in q.items()},
            "notes": notes,
        },
    )
