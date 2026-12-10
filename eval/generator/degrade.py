"""Scan / photo / fax simulation to create realistic low-quality inputs."""

from __future__ import annotations

import io
import random

import cv2
import numpy as np
import pymupdf
from PIL import Image


def render_page_rgb(pdf_bytes: bytes, page_index: int, dpi: int) -> np.ndarray:
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        pix = doc[page_index].get_pixmap(dpi=dpi, alpha=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, : pix.width * 3]
        return arr.reshape(pix.height, pix.width, 3).copy()


def _rotate(img: np.ndarray, angle: float) -> np.ndarray:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    border = (255, 255, 255) if img.ndim == 3 else 255
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=border)


def scan(img: np.ndarray, rng: random.Random, level: str) -> np.ndarray:
    """level: clean | noisy | poor"""
    nrng = np.random.default_rng(rng.randint(0, 2**31))
    out = img.astype(np.float32)
    if level == "poor":
        h, w = img.shape[:2]
        small = cv2.resize(img, (int(w * 0.55), int(h * 0.55)), interpolation=cv2.INTER_AREA)
        out = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    angle = {"clean": rng.uniform(-0.8, 0.8), "noisy": rng.uniform(-2.5, 2.5), "poor": rng.uniform(-3.5, 3.5)}[level]
    # paper tone + contrast loss
    contrast = {"clean": 0.97, "noisy": 0.85, "poor": 0.72}[level]
    out = 255 - (255 - out) * contrast
    out = out * rng.uniform(0.92, 1.0) + rng.uniform(0, 12)
    sigma = {"clean": 3.0, "noisy": 9.0, "poor": 15.0}[level]
    out = out + nrng.normal(0, sigma, out.shape)
    if level in ("noisy", "poor"):
        h, w = out.shape[:2]
        grad = np.linspace(rng.uniform(-25, 0), rng.uniform(0, 25), w, dtype=np.float32)
        out = out + (grad[None, :, None] if out.ndim == 3 else grad[None, :])
    out = np.clip(out, 0, 255).astype(np.uint8)
    if level != "clean" and rng.random() < 0.6:
        k = 3 if level == "noisy" else 5
        out = cv2.GaussianBlur(out, (k, k), 0)
    if level == "poor":
        mask = nrng.random(out.shape[:2])
        out[mask < 0.003] = 0
        out[mask > 0.997] = 255
    return _rotate(out, angle)


def photo(img: np.ndarray, rng: random.Random) -> np.ndarray:
    """Phone-camera look: slight perspective, warm tint, vignetting."""
    h, w = img.shape[:2]
    d = 0.025
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([
        [w * rng.uniform(0, d), h * rng.uniform(0, d)], [w * (1 - rng.uniform(0, d)), h * rng.uniform(0, d)],
        [w * (1 - rng.uniform(0, d)), h * (1 - rng.uniform(0, d))], [w * rng.uniform(0, d), h * (1 - rng.uniform(0, d))],
    ])
    m = cv2.getPerspectiveTransform(src, dst)
    out = cv2.warpPerspective(img, m, (w, h), borderValue=(200, 200, 195))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    vign = 1 - 0.25 * (((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    out = out.astype(np.float32) * vign[..., None]
    out[..., 0] *= 1.02
    out[..., 2] *= 0.94
    return np.clip(out, 0, 255).astype(np.uint8)


def fax(img: np.ndarray, rng: random.Random) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if img.ndim == 3 else img
    gray = _rotate(gray, rng.uniform(-1.5, 1.5))
    noise = np.random.default_rng(rng.randint(0, 2**31)).normal(0, 18, gray.shape)
    g = np.clip(gray.astype(np.float32) + noise, 0, 255)
    return np.where(g > 150, 255, 0).astype(np.uint8)


def encode(img: np.ndarray, fmt: str, *, quality: int = 85, dpi: int = 200) -> bytes:
    pil = Image.fromarray(img)
    buf = io.BytesIO()
    if fmt == "jpeg":
        pil.convert("RGB").save(buf, "JPEG", quality=quality, dpi=(dpi, dpi))
    elif fmt == "png":
        pil.save(buf, "PNG", dpi=(dpi, dpi))
    elif fmt == "tiff_fax":
        pil.convert("1").save(buf, "TIFF", compression="group4", dpi=(dpi, dpi))
    elif fmt == "tiff":
        pil.save(buf, "TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
    else:
        raise ValueError(fmt)
    return buf.getvalue()


def multi_tiff(frames: list[np.ndarray], *, fax_mode: bool, dpi: int = 200) -> bytes:
    pils = [Image.fromarray(f).convert("1" if fax_mode else "L") for f in frames]
    buf = io.BytesIO()
    pils[0].save(buf, "TIFF", save_all=True, append_images=pils[1:],
                 compression="group4" if fax_mode else "tiff_lzw", dpi=(dpi, dpi))
    return buf.getvalue()


def images_to_pdf(images: list[np.ndarray], dpi: int) -> bytes:
    """Build an image-only ("scanned") PDF - no text layer."""
    doc = pymupdf.open()
    for img in images:
        h, w = img.shape[:2]
        page = doc.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
        page.insert_image(page.rect, stream=encode(img, "jpeg", quality=80, dpi=dpi))
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out
