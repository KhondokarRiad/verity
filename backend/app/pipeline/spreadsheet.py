"""Spreadsheet inputs: XLSX (openpyxl, streaming), XLS (pandas + xlrd) and CSV
(pandas with encoding and delimiter sniffing).

Every sheet becomes a :class:`SheetTable` (raw string grid) and a page in the
unified layout model, with one segment per non-empty cell carrying its cell
reference (``Sheet!B7``) so extracted values can be traced to exact cells.
"""

from __future__ import annotations

import csv
import io
import logging
import math
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.core.errors import (
    CorruptedFileError,
    EmptyFileError,
    EncryptedFileError,
    FileTooLargeError,
)
from app.pipeline.layout import Line, PageContent, Segment, Word

log = logging.getLogger(__name__)

CELL_W, CELL_H = 120.0, 24.0


@dataclass
class SheetTable:
    name: str
    index: int
    rows: list[list[str]]
    truncated: bool = False

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.rows), default=0)


def col_letter(idx: int) -> str:
    s = ""
    idx += 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def cell_to_str(v: object) -> str:
    """Render a cell value as text without float noise (1234.5000000001)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time(0) else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return ""
        try:
            d = Decimal(repr(v)).quantize(Decimal("0.000001")).normalize()
        except InvalidOperation:
            return str(v)
        s = format(d, "f")
        return s
    if isinstance(v, int):
        return str(v)
    return str(v).strip()


def _trim(rows: list[list[str]]) -> list[list[str]]:
    # drop trailing empty cells / rows (Excel "used range" is often inflated)
    out = [r[: max((i + 1 for i, c in enumerate(r) if c), default=0)] for r in rows]
    while out and not any(out[-1]):
        out.pop()
    return out


def _check_zip_bomb(path: Path, max_uncompressed: int) -> None:
    try:
        with zipfile.ZipFile(path) as zf:
            total = sum(i.file_size for i in zf.infolist())
            packed = sum(i.compress_size for i in zf.infolist()) or 1
    except zipfile.BadZipFile as exc:
        raise CorruptedFileError(f"Spreadsheet archive is corrupted: {exc}") from exc
    if total > max_uncompressed or total / packed > 200:
        raise FileTooLargeError("Spreadsheet expands to an unsafe size (possible zip bomb).")


def read_xlsx(path: Path, *, max_rows: int, max_uncompressed: int) -> list[SheetTable]:
    import openpyxl

    _check_zip_bomb(path, max_uncompressed)
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except zipfile.BadZipFile as exc:
        raise CorruptedFileError(f"Spreadsheet archive is corrupted: {exc}") from exc
    except Exception as exc:
        raise CorruptedFileError(f"Spreadsheet could not be parsed: {exc}") from exc
    sheets: list[SheetTable] = []
    try:
        for idx, ws in enumerate(wb.worksheets):
            rows: list[list[str]] = []
            truncated = False
            for r in ws.iter_rows(values_only=True):
                if len(rows) >= max_rows:
                    truncated = True
                    break
                rows.append([cell_to_str(v) for v in r])
            sheets.append(SheetTable(ws.title, idx, _trim(rows), truncated))
    finally:
        wb.close()
    return sheets


def read_xls(path: Path, *, max_rows: int) -> list[SheetTable]:
    import pandas as pd

    try:
        frames = pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine="xlrd")
    except Exception as exc:
        msg = str(exc).lower()
        if "encrypt" in msg or "password" in msg:
            raise EncryptedFileError("The XLS workbook is password protected.") from exc
        raise CorruptedFileError(f"XLS workbook could not be parsed: {exc}") from exc
    sheets = []
    for idx, (name, df) in enumerate(frames.items()):
        truncated = len(df) > max_rows
        df = df.head(max_rows)
        rows = [[cell_to_str(None if _is_na(v) else v) for v in row] for row in df.itertuples(index=False)]
        sheets.append(SheetTable(str(name), idx, _trim(rows), truncated))
    return sheets


def _is_na(v: object) -> bool:
    try:
        return v is None or (isinstance(v, float) and math.isnan(v)) or str(v) in ("NaT", "nan")
    except Exception:  # noqa: BLE001
        return False


def sniff_encoding(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    from charset_normalizer import from_bytes

    best = from_bytes(raw[:1_000_000]).best()
    guess = best.encoding.lower().replace("-", "_") if best else None
    # Legacy exports are overwhelmingly Windows-1252 (Excel "CSV" on Western-locale Windows). Short samples
    # are easily mistaken for DOS / Mac code pages ("Café" -> "Cafķ"), so prefer cp1252 when it decodes cleanly.
    try:
        raw.decode("cp1252")
        cp1252_ok = True
    except UnicodeDecodeError:  # bytes 0x81, 0x8D, 0x8F, 0x90, 0x9D are undefined in cp1252
        cp1252_ok = False
    if cp1252_ok and (guess is None or guess in _DOS_MAC_CODEPAGES):
        return "cp1252"
    return guess or "latin_1"


_DOS_MAC_CODEPAGES = {"cp437", "cp737", "cp775", "cp850", "cp852", "cp855", "cp857", "cp858", "cp860", "cp861",
                      "cp862", "cp863", "cp864", "cp865", "cp866", "cp869", "mac_roman", "mac_latin2", "mac_iceland",
                      "mac_turkish", "mac_greek", "mac_cyrillic", "latin_1", "iso8859_1"}


def sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        lines = [ln for ln in sample.splitlines()[:20] if ln.strip()]
        counts = {d: sum(ln.count(d) for ln in lines) for d in ",;\t|"}
        return max(counts, key=counts.get) if any(counts.values()) else ","


def read_csv(path: Path, *, max_rows: int) -> tuple[list[SheetTable], dict]:
    import pandas as pd

    raw = path.read_bytes()
    if not raw.strip():
        raise EmptyFileError("The CSV file is empty.")
    encoding = sniff_encoding(raw[:200_000])
    try:
        text = raw.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        encoding = "cp1252"
        text = raw.decode(encoding, errors="replace")
    if text.count("\x00") > 0 or text.count("�") > max(10, len(text) * 0.01):
        raise CorruptedFileError("CSV content is not valid text (binary or badly encoded data).")
    delimiter = sniff_delimiter(text[:20000])
    bad_lines: list[int] = []

    def _bad(line: list[str]) -> list[str] | None:
        bad_lines.append(1)
        return None

    try:
        df = pd.read_csv(
            io.StringIO(text), sep=delimiter, header=None, dtype=str, keep_default_na=False,
            engine="python", on_bad_lines=_bad, skip_blank_lines=True, nrows=max_rows + 1,
        )
    except pd.errors.EmptyDataError as exc:
        raise EmptyFileError("The CSV file has no data.") from exc
    except Exception as exc:
        raise CorruptedFileError(f"CSV could not be parsed: {exc}") from exc
    truncated = len(df) > max_rows
    df = df.head(max_rows)
    rows = [[str(v).strip() for v in row] for row in df.itertuples(index=False)]
    meta = {"encoding": encoding, "delimiter": delimiter, "skipped_malformed_rows": len(bad_lines)}
    return [SheetTable(path.stem, 0, _trim(rows), truncated)], meta


def read_spreadsheet(path: Path | str, file_type: str, *, max_rows: int, max_uncompressed: int) -> tuple[list[SheetTable], dict]:
    path = Path(path)
    if file_type == "xlsx":
        sheets, meta = read_xlsx(path, max_rows=max_rows, max_uncompressed=max_uncompressed), {}
    elif file_type == "xls":
        sheets, meta = read_xls(path, max_rows=max_rows), {}
    elif file_type == "csv":
        sheets, meta = read_csv(path, max_rows=max_rows)
    else:  # pragma: no cover - guarded by detection
        raise CorruptedFileError(f"Not a spreadsheet: {file_type}")
    if not any(s.rows for s in sheets):
        raise EmptyFileError("The spreadsheet contains no data.")
    meta["sheets"] = [{"name": s.name, "rows": s.n_rows, "cols": s.n_cols, "truncated": s.truncated} for s in sheets]
    return sheets, meta


def sheet_to_page(sheet: SheetTable, page_number: int) -> PageContent:
    lines: list[Line] = []
    for r, row in enumerate(sheet.rows):
        segs = []
        for c, value in enumerate(row):
            if not value:
                continue
            x0, y0 = c * CELL_W, r * CELL_H
            words = [Word(value, x0, y0, x0 + CELL_W - 8, y0 + CELL_H - 6, 100.0)]
            segs.append(Segment(words, cell_ref=f"{sheet.name}!{col_letter(c)}{r + 1}"))
        if segs:
            lines.append(Line(segments=segs, page=page_number, index=len(lines)))
    return PageContent(
        number=page_number,
        width=max(sheet.n_cols, 1) * CELL_W,
        height=max(sheet.n_rows, 1) * CELL_H,
        source="sheet",
        lines=lines,
        label=sheet.name,
        meta={"rows": sheet.n_rows, "cols": sheet.n_cols, "truncated": sheet.truncated},
    )
