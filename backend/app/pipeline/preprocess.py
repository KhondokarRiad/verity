"""Image preprocessing for OCR (OpenCV).

The goal is to give Tesseract a clean, upright, adequately sized grayscale
image. Two strategies are provided:

* ``standard``   - grayscale, deskew, resolution normalisation, mild contrast
                   boost only when the image is low-contrast.
* ``aggressive`` - additionally denoises, flattens uneven illumination and
                   binarises adaptively. Used as a retry when the standard pass
                   yields low OCR confidence (phone photos, faxes, noisy scans).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np


@dataclass
class Prepared:
    image: np.ndarray
    variant: str
    skew: float = 0.0
    scale: float = 1.0
    notes: list[str] = field(default_factory=list)


def to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return img
    if img.shape[2] == 4:
        # composite transparent pixels onto white before converting
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        rgb = img[:, :, :3].astype(np.float32)
        img = (rgb * alpha + 255.0 * (1 - alpha)).astype(np.uint8)
    return cv2.cvtColor(img[:, :, :3], cv2.COLOR_RGB2GRAY)


def quality_metrics(gray: np.ndarray) -> dict[str, float]:
    small = _downscale(gray, 1000)
    return {
        "contrast": float(small.std()),
        "sharpness": float(cv2.Laplacian(small, cv2.CV_64F).var()),
        "brightness": float(small.mean()),
        "width": float(gray.shape[1]),
        "height": float(gray.shape[0]),
    }


def _downscale(gray: np.ndarray, max_width: int) -> np.ndarray:
    h, w = gray.shape[:2]
    if w <= max_width:
        return gray
    f = max_width / w
    return cv2.resize(gray, (max_width, max(1, int(h * f))), interpolation=cv2.INTER_AREA)


def estimate_skew(gray: np.ndarray, max_angle: float = 8.0) -> float:
    """Projection-profile skew estimate in degrees (positive = counter-clockwise)."""
    small = _downscale(gray, 900)
    _, binary = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if binary.mean() < 1.0:  # blank page
        return 0.0
    h, w = binary.shape
    center = (w / 2, h / 2)

    def score(angle: float) -> float:
        m = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(binary, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        profile = rot.sum(axis=1, dtype=np.float64)
        return float(np.sum(np.diff(profile) ** 2))

    coarse = np.arange(-max_angle, max_angle + 1e-6, 0.5)
    best = max(coarse, key=score)
    fine = np.arange(best - 0.5, best + 0.5 + 1e-6, 0.1)
    best = max(fine, key=score)
    return float(round(best, 2))


def rotate(gray: np.ndarray, angle: float) -> np.ndarray:
    """Rotate around the centre, keeping the canvas size (white background)."""
    if abs(angle) < 1e-3:
        return gray
    h, w = gray.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(
        gray, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=255
    )


def rotate_orthogonal(gray: np.ndarray, degrees: int) -> np.ndarray:
    degrees %= 360
    if degrees == 90:
        return cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE)
    if degrees == 180:
        return cv2.rotate(gray, cv2.ROTATE_180)
    if degrees == 270:
        return cv2.rotate(gray, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return gray


def normalize_resolution(gray: np.ndarray, min_width: int = 1600, max_width: int = 3400) -> tuple[np.ndarray, float]:
    """Upscale small images (tiny text kills OCR) and downscale huge ones."""
    h, w = gray.shape[:2]
    if w < min_width:
        f = min(min_width / w, 3.0)
        return cv2.resize(gray, (int(w * f), int(h * f)), interpolation=cv2.INTER_CUBIC), f
    if w > max_width:
        f = max_width / w
        return cv2.resize(gray, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA), f
    return gray, 1.0


def flatten_illumination(img: np.ndarray, threshold: float = 28.0) -> tuple[np.ndarray, bool]:
    """Divide out a smooth background estimate when lighting is uneven (phone photos,
    vignetting, shadows). Grayscale is preserved; only the paper tone is equalised."""
    small = _downscale(img, 600)
    k = max(15, small.shape[1] // 24) | 1
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    bg = cv2.medianBlur(bg, 21)
    spread = float(np.percentile(bg, 95) - np.percentile(bg, 5))
    if spread < threshold:
        return img, False
    full = cv2.resize(bg, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)
    return cv2.divide(img, np.maximum(full, 1), scale=255), True


def prepare(gray: np.ndarray, variant: str = "standard", *, deskew: bool = True) -> Prepared:
    notes: list[str] = []
    img, scale = normalize_resolution(gray)
    if scale != 1.0:
        notes.append(f"rescaled x{scale:.2f}")

    skew = estimate_skew(img) if deskew else 0.0
    if abs(skew) >= 0.3:
        img = rotate(img, skew)
        notes.append(f"deskewed {skew:+.1f} deg")
    else:
        skew = 0.0

    if variant == "standard":
        img, flattened = flatten_illumination(img)
        if flattened:
            notes.append("uneven lighting corrected")
        if img.std() < 45:  # washed-out / low-contrast scan
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            img = clahe.apply(img)
            notes.append("contrast enhanced")
        return Prepared(img, variant, skew, scale, notes)

    # aggressive: denoise + illumination flattening + adaptive binarisation
    img = cv2.medianBlur(img, 3)
    background = cv2.morphologyEx(img, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (31, 31)))
    flat = cv2.divide(img, background, scale=255)
    binary = cv2.adaptiveThreshold(
        flat, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 12
    )
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))
    notes.append("denoised + adaptive threshold")
    return Prepared(binary, variant, skew, scale, notes)
