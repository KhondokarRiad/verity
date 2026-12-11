"""File detection and the readers: digital PDF, OCR (scans, photos, fax TIFF) and spreadsheets."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.errors import CorruptedFileError, EmptyFileError, EncryptedFileError, UnsupportedFileError
from app.pipeline import detect
from app.pipeline.ocr_pool import OcrOptions
from app.pipeline.spreadsheet import read_spreadsheet


def _opts(settings) -> OcrOptions:
    return OcrOptions(settings.tesseract_cmd, settings.ocr_lang, settings.ocr_dpi, settings.ocr_min_confidence_retry)


def _text(pages) -> str:
    return "\n".join(line.text for p in pages for line in p.lines)


# --------------------------------------------------------------------------- detection
@pytest.mark.parametrize("name,fmt,kind", [("classic.pdf", "pdf", "pdf"), ("photo.jpg", "jpeg", "image"),
                                           ("fax.tif", "tiff", "image"), ("invoice.xlsx", "xlsx", "xlsx"),
                                           ("invoice.xls", "xls", "xls"), ("lines.csv", "csv", "csv")])
def test_detects_real_format(corpus, name, fmt, kind):
    t = detect.detect_file_type(corpus[name].path)
    assert (t.format, t.file_type, t.extension_mismatch) == (fmt, kind, False)


def test_detection_uses_content_not_extension(corpus, tmp_path):
    disguised = tmp_path / "statement.csv"  # really a PDF
    disguised.write_bytes(corpus["classic.pdf"].read())
    t = detect.detect_file_type(disguised)
    assert t.format == "pdf" and t.extension_mismatch


@pytest.mark.parametrize("name,exc", [("fake.pdf", UnsupportedFileError), ("empty.csv", EmptyFileError),
                                      ("damaged.xlsx", CorruptedFileError)])
def test_rejects_bad_files(corpus, name, exc):
    with pytest.raises(exc):
        detect.detect_file_type(corpus[name].path)


def test_rejects_other_office_archives(tmp_path):
    import zipfile

    p = tmp_path / "report.xlsx"
    with zipfile.ZipFile(p, "w") as z:  # a .docx renamed to .xlsx
        z.writestr("word/document.xml", "<w:document/>")
    with pytest.raises(UnsupportedFileError):
        detect.detect_file_type(p)


# --------------------------------------------------------------------------- PDF
def test_digital_pdf_is_read_without_ocr(corpus, settings):
    from app.pipeline.pdf import process_pdf

    pages, _meta = process_pdf(corpus["multipage.pdf"].path, ocr_options=_opts(settings), ocr_workers=1)
    assert len(pages) >= 2
    assert all(p.source == "text" for p in pages)
    spec = corpus["multipage.pdf"].spec
    assert spec.number in _text(pages)
    # every line carries geometry for evidence highlighting
    assert all(line.x0 >= 0 and line.y0 >= 0 for p in pages for line in p.lines)


def test_encrypted_pdf_raises(corpus, settings):
    from app.pipeline.pdf import process_pdf

    with pytest.raises(EncryptedFileError):
        process_pdf(corpus["encrypted.pdf"].path, ocr_options=_opts(settings), ocr_workers=1)


@pytest.mark.slow
def test_scanned_pdf_is_ocrd(corpus, settings):
    from app.pipeline.pdf import process_pdf

    pages, _ = process_pdf(corpus["scan_noisy.pdf"].path, ocr_options=_opts(settings), ocr_workers=2)
    assert pages[0].source == "ocr"
    assert pages[0].ocr_confidence and pages[0].ocr_confidence > 50
    text = _text(pages).upper()
    assert "INVOICE" in text
    digits = "".join(ch for ch in corpus["scan_noisy.pdf"].spec.number if ch.isdigit())
    assert digits in "".join(ch for ch in text if ch.isdigit())


@pytest.mark.slow
@pytest.mark.parametrize("name", ["photo.jpg", "fax.tif"])
def test_images_are_ocrd(corpus, settings, name):
    from app.pipeline.image import process_image

    pages, _meta = process_image(corpus[name].path, ocr_options=_opts(settings), ocr_workers=2)
    assert len(pages) == 1 and pages[0].source == "ocr"
    assert "INVOICE" in _text(pages).upper() or "RECHNUNG" in _text(pages).upper()


# --------------------------------------------------------------------------- spreadsheets
def test_xlsx_reads_every_sheet(corpus):
    sheets_, _meta = read_spreadsheet(corpus["invoice.xlsx"].path, "xlsx", max_rows=10_000, max_uncompressed=10**8)
    assert [s.name for s in sheets_] == ["Invoice", "Payment"]
    flat = " ".join(" ".join(r) for r in sheets_[0].rows)
    assert corpus["invoice.xlsx"].spec.number in flat


def test_xls_and_numeric_cells(corpus):
    sheets_, _ = read_spreadsheet(corpus["invoice.xls"].path, "xls", max_rows=10_000, max_uncompressed=10**8)
    flat = " ".join(" ".join(r) for r in sheets_[0].rows)
    assert corpus["invoice.xls"].spec.number in flat
    assert "1e" not in flat.lower()  # numbers are rendered plainly, not in scientific notation


def test_csv_sniffs_delimiter_and_decimal_comma(corpus):
    sheets_, meta = read_spreadsheet(corpus["lines.csv"].path, "csv", max_rows=10_000, max_uncompressed=10**8)
    assert sheets_[0].rows[0][:2] == ["invoice_number", "supplier"]
    assert meta.get("delimiter") == ";"


def test_csv_legacy_encoding(tmp_path):
    p = tmp_path / "export.csv"
    p.write_bytes("invoice_number,supplier,total\nA-1,Café Müller GmbH,12.50\nA-2,Société Générale,7.00\n".encode("cp1252"))
    sheets_, _ = read_spreadsheet(p, "csv", max_rows=100, max_uncompressed=10**8)
    assert "Café Müller GmbH" in sheets_[0].rows[1] and "Société Générale" in sheets_[0].rows[2]


def test_row_limit_truncates_and_reports(tmp_path):
    p = tmp_path / "big.csv"
    p.write_text("a,b\n" + "1,2\n" * 500, encoding="utf-8")
    sheets_, meta = read_spreadsheet(p, "csv", max_rows=100, max_uncompressed=10**8)
    assert sheets_[0].truncated and meta["sheets"][0]["truncated"]
    assert sheets_[0].n_rows <= 101


def test_paths(corpus):
    assert all(isinstance(d.path, Path) and d.path.exists() for d in corpus.values())
