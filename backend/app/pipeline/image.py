"""Raster image inputs: JPG, PNG and (multi-page) TIFF.

Handles EXIF orientation from phone cameras, 1-bit fax TIFFs, 16-bit and
CMYK images, transparency, decompression bombs and truncated files (partially
readable images are processed with a warning rather than rejected).
"""

from __future__ import annotations

import io
import logging
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFile, ImageOps, ImageSequence, UnidentifiedImageError

from app.core.errors import CorruptedFileError, FileTooLargeError
from app.pipeline.layout import PageContent
from app.pipeline.ocr_pool import OcrOptions, failed_page, run_ocr
from app.pipeline.preprocess import rotate, rotate_orthogonal

log = logging.getLogger(__name__)


def set_pixel_limit(max_pixels: int) -> None:
    Image.MAX_IMAGE_PIXELS = max_pixels


def _to_gray_array(frame: Image.Image) -> np.ndarray:
    frame = ImageOps.exif_transpose(frame) or frame
    if frame.mode in ("I;16", "I;16B", "I;16L", "I"):
        arr = np.asarray(frame, dtype=np.float32)
        lo, hi = float(arr.min()), float(arr.max())
        arr = (arr - lo) / max(hi - lo, 1.0) * 255.0
        return arr.astype(np.uint8)
    if frame.mode in ("RGBA", "LA", "P"):
        frame = frame.convert("RGBA")
        bg = Image.new("RGBA", frame.size, (255, 255, 255, 255))
        frame = Image.alpha_composite(bg, frame)
    return np.asarray(frame.convert("L"), dtype=np.uint8).copy()


def inspect_image(path: Path) -> dict:
    """Validate the image and count frames. Raises on unreadable input."""
    try:
        with Image.open(path) as im:
            n_frames = getattr(im, "n_frames", 1)
            info = {"format": im.format, "mode": im.mode, "size": list(im.size),
                    "frames": n_frames, "dpi": [round(float(x), 2) for x in im.info.get("dpi", ())] or None}
            im.load()  # forces full decode of the first frame (detects truncation)
            return info | {"truncated": False}
    except Image.DecompressionBombError as exc:
        raise FileTooLargeError(f"Image is too large to process safely: {exc}") from exc
    except (UnidentifiedImageError, SyntaxError) as exc:
        raise CorruptedFileError(f"Image could not be decoded: {exc}") from exc
    except OSError as exc:
        # truncated image: retry permissively so readable content is not lost
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        try:
            with Image.open(path) as im:
                im.load()
                return {"format": im.format, "mode": im.mode, "size": list(im.size),
                        "frames": getattr(im, "n_frames", 1), "dpi": None, "truncated": True}
        except Exception as exc2:
            raise CorruptedFileError(f"Image is corrupted: {exc}") from exc2
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = False


def load_frame_gray(path: str | Path, index: int) -> np.ndarray:
    ImageFile.LOAD_TRUNCATED_IMAGES = True  # inspect_image already vetted the file
    with Image.open(path) as im:
        for i, frame in enumerate(ImageSequence.Iterator(im)):
            if i == index:
                return _to_gray_array(frame.copy())
    raise IndexError(index)


def load_frame_rgb(path: str | Path, index: int) -> np.ndarray:
    ImageFile.LOAD_TRUNCATED_IMAGES = True
    with Image.open(path) as im:
        for i, frame in enumerate(ImageSequence.Iterator(im)):
            if i == index:
                frame = ImageOps.exif_transpose(frame.copy()) or frame
                return np.asarray(frame.convert("RGB")).copy()
    raise IndexError(index)


def process_image(
    path: Path,
    *,
    ocr_options: OcrOptions,
    ocr_workers: int,
    ocr_available: bool = True,
    on_page: Callable[[PageContent], None] | None = None,
    on_total: Callable[[int], None] | None = None,
) -> tuple[list[PageContent], dict]:
    info = inspect_image(path)
    n = int(info.get("frames") or 1)
    if on_total:
        on_total(n)
    if not ocr_available:
        pages = [failed_page(i + 1, "OCR engine unavailable") for i in range(n)]
        for p in pages:
            if on_page:
                on_page(p)
        return pages, info
    pages = run_ocr("image", str(path), range(1, n + 1), ocr_options, workers=ocr_workers, on_page=on_page)
    return pages, info


def encode_preview(arr: np.ndarray, *, rotation: int = 0, skew: float = 0.0, max_width: int = 1400) -> bytes:
    """JPEG-encode an RGB/gray page image with the OCR geometric normalisation."""
    if arr.ndim == 3 and arr.shape[2] == 1:
        arr = arr[:, :, 0]
    if rotation:
        arr = rotate_orthogonal(arr, rotation)
    h, w = arr.shape[:2]
    if w > max_width:
        f = max_width / w
        arr = cv2.resize(arr, (max_width, int(h * f)), interpolation=cv2.INTER_AREA)
    if skew:
        if arr.ndim == 2:
            arr = rotate(arr, skew)
        else:
            m = cv2.getRotationMatrix2D((arr.shape[1] / 2, arr.shape[0] / 2), skew, 1.0)
            arr = cv2.warpAffine(arr, m, (arr.shape[1], arr.shape[0]), borderValue=(255, 255, 255))
    img = Image.fromarray(arr)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=82, optimize=True)
    return buf.getvalue()


def render_preview(path: Path, page_number: int, *, max_width: int = 1400,
                   rotation: int = 0, skew: float = 0.0) -> bytes:
    arr = load_frame_rgb(path, page_number - 1)
    return encode_preview(arr, rotation=rotation, skew=skew, max_width=max_width)
