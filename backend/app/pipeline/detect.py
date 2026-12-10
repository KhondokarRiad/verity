"""Content-based file type detection (magic bytes), never trusting extensions.

Supported: PDF, PNG, JPEG, TIFF, XLSX, XLS and CSV/TSV text. Uploads whose
content does not match a supported signature are rejected before they are
stored, which also blocks disguised executables and archives.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import (
    CorruptedFileError,
    EmptyFileError,
    EncryptedFileError,
    UnsupportedFileError,
)

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# UTF-16LE directory entry name used by MS-OFFCRYPTO password-protected OOXML files
ENCRYPTED_PACKAGE_MARK = "EncryptedPackage".encode("utf-16-le")

MIME = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "tiff": "image/tiff",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv",
}

FILE_TYPE = {  # detected format -> pipeline family
    "pdf": "pdf",
    "png": "image",
    "jpeg": "image",
    "tiff": "image",
    "xlsx": "xlsx",
    "xls": "xls",
    "csv": "csv",
}

TEXT_EXTENSIONS = {".csv", ".tsv", ".txt"}
ALLOWED_EXTENSIONS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".txt",
}


@dataclass(frozen=True)
class DetectedType:
    format: str  # pdf|png|jpeg|tiff|xlsx|xls|csv
    file_type: str  # pdf|image|xlsx|xls|csv
    mime: str
    extension_mismatch: bool = False


def _looks_like_text(sample: bytes) -> bool:
    if not sample:
        return False
    if b"\x00" in sample:
        # allow UTF-16 encoded CSV (BOM + interleaved NULs)
        return sample[:2] in (b"\xff\xfe", b"\xfe\xff")
    printable = sum(1 for b in sample if b in (9, 10, 13) or 32 <= b < 127 or b >= 128)
    return printable / len(sample) > 0.97


def sniff_bytes(head: bytes, ext: str = "") -> str | None:
    """Return the detected format for the first bytes of a file, or None."""
    if head.startswith(b"%PDF-") or b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "tiff"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(OLE2_MAGIC):
        return "ole2"
    if ext.lower() in TEXT_EXTENSIONS and _looks_like_text(head[:8192]):
        return "csv"
    return None


def detect_file_type(path: Path, original_name: str = "") -> DetectedType:
    """Detect the real format of ``path`` (raises on unsupported/broken input)."""
    size = path.stat().st_size
    if size == 0:
        raise EmptyFileError("The uploaded file is empty (0 bytes).")
    ext = Path(original_name or path.name).suffix.lower()
    with path.open("rb") as fh:
        head = fh.read(16384)

    fmt = sniff_bytes(head, ext)
    if fmt == "zip":
        fmt = _classify_zip(path)
    elif fmt == "ole2":
        fmt = _classify_ole2(path)

    if fmt is None:
        raise UnsupportedFileError(
            f"Unsupported or unrecognised file content for '{original_name or path.name}'. "
            "Supported: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV."
        )

    expected_ext = {
        "pdf": {".pdf"},
        "png": {".png"},
        "jpeg": {".jpg", ".jpeg"},
        "tiff": {".tif", ".tiff"},
        "xlsx": {".xlsx", ".xlsm"},
        "xls": {".xls"},
        "csv": TEXT_EXTENSIONS,
    }[fmt]
    mismatch = bool(ext) and ext not in expected_ext
    return DetectedType(fmt, FILE_TYPE[fmt], MIME[fmt], mismatch)


def _classify_zip(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except zipfile.BadZipFile as exc:
        raise CorruptedFileError(f"Spreadsheet archive is corrupted: {exc}") from exc
    if "xl/workbook.xml" in names or any(n.startswith("xl/") for n in names):
        return "xlsx"
    return None  # docx/pptx/arbitrary zip archives are not accepted


def _classify_ole2(path: Path) -> str | None:
    data = path.read_bytes()
    if ENCRYPTED_PACKAGE_MARK in data:
        raise EncryptedFileError("The spreadsheet is password protected (encrypted OOXML package).")
    marks = ("Workbook".encode("utf-16-le"), "Book".encode("utf-16-le"))
    if any(m in data for m in marks):
        return "xls"
    return None  # e.g. legacy .doc / .ppt
