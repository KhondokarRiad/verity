"""Shared test fixtures.

The suite runs against an isolated data directory (SQLite + file storage) and processes jobs
synchronously with the real worker code (`drain()`), so tests are deterministic. Documents are
generated on the fly with the same labelled generator used by the evaluation (eval/generator).
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
_TMP = Path(tempfile.mkdtemp(prefix="verity-tests-"))
os.environ.update({
    "DATA_DIR": str(_TMP / "data"),
    "DATABASE_URL": "",
    "ENVIRONMENT": "test",
    "EXTRACTION_MODE": "heuristic",
    "EMBEDDED_WORKER": "false",
    "LOG_JSON": "false",
    "LOG_LEVEL": "WARNING",
    "ANTHROPIC_API_KEY": "",
    "RATE_LIMIT_PER_MINUTE": "100000",
    "UPLOAD_RATE_LIMIT_PER_MINUTE": "100000",
    "LOGIN_RATE_LIMIT_PER_MINUTE": "100000",
})
for p in (str(BACKEND), str(ROOT / "eval")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402
from generator import degrade, sheets  # noqa: E402
from generator.spec import InvoiceSpec, make_invoice  # noqa: E402
from generator.templates import printed_label, render_pdf  # noqa: E402

ADMIN = ("admin@verity.local", "ChangeMe!2024")
REVIEWER = ("reviewer@verity.local", "Review!2024")
VIEWER = ("viewer@verity.local", "Viewer!2024")


@dataclass
class Doc:
    path: Path
    specs: list[InvoiceSpec]

    @property
    def spec(self) -> InvoiceSpec:
        return self.specs[0]

    @property
    def label(self) -> dict:
        return printed_label(self.specs[0])

    def read(self) -> bytes:
        return self.path.read_bytes()


def _scan(pdf: bytes, level: str, seed: int) -> bytes:
    import random

    rng = random.Random(seed)
    with __import__("pymupdf").open(stream=pdf, filetype="pdf") as d:
        n = d.page_count
    imgs = [degrade.scan(degrade.render_page_rgb(pdf, i, 200), rng, level) for i in range(n)]
    return degrade.images_to_pdf(imgs, 200)


@pytest.fixture(scope="session")
def corpus(tmp_path_factory) -> dict[str, Doc]:
    """A small labelled corpus covering every input type and the failure modes."""
    import random

    import pymupdf

    d = tmp_path_factory.mktemp("corpus")
    out: dict[str, Doc] = {}

    def put(name: str, data: bytes, specs: list[InvoiceSpec]) -> None:
        (d / name).write_bytes(data)
        out[name] = Doc(d / name, specs)

    classic = make_invoice(101, "classic", currency="USD")
    put("classic.pdf", render_pdf(classic, 1), [classic])
    modern = make_invoice(102, "modern", currency="GBP")
    put("modern.pdf", render_pdf(modern, 2), [modern])
    euro = make_invoice(103, "european", currency="EUR")
    put("european.pdf", render_pdf(euro, 3), [euro])
    india = make_invoice(104, "india_gst", currency="INR")
    put("india.pdf", render_pdf(india, 4), [india])
    longinv = make_invoice(107, "multipage", currency="USD", n_items=40)
    put("multipage.pdf", render_pdf(longinv, 7), [longinv])
    wrong = make_invoice(108, "classic", currency="USD", inject_error=True)
    put("wrong_total.pdf", render_pdf(wrong, 8), [wrong])
    heldout = make_invoice(120, "h2_grid", currency="GBP")
    put("heldout_grid.pdf", render_pdf(heldout, 20), [heldout])

    scan = make_invoice(109, "classic", currency="USD")
    put("scan_noisy.pdf", _scan(render_pdf(scan, 9), "noisy", 9), [scan])
    photo = make_invoice(110, "modern", currency="AUD")
    img = degrade.photo(degrade.render_page_rgb(render_pdf(photo, 10), 0, 170), random.Random(10))
    put("photo.jpg", degrade.encode(img, "jpeg", quality=85, dpi=170), [photo])
    fax = make_invoice(111, "european", currency="EUR")
    frames = [degrade.fax(degrade.render_page_rgb(render_pdf(fax, 11), 0, 200), random.Random(11))]
    put("fax.tif", degrade.multi_tiff(frames, fax_mode=True), [fax])

    x1 = make_invoice(112, "classic", currency="USD")
    put("invoice.xlsx", sheets.invoice_xlsx(x1), [x1])
    x2 = make_invoice(113, "classic", currency="GBP")
    put("invoice.xls", sheets.invoice_xls(x2), [x2])
    lines = [make_invoice(s, "classic", currency="EUR") for s in (114, 115, 116)]
    put("lines.csv", sheets.lines_csv(lines, delimiter=";", decimal_comma=True), lines)
    ledger_rows = [sheets.ledger_row(classic), sheets.ledger_row(modern, total_override=modern.total + Decimal("35.00")),
                   sheets.ledger_row(euro)]
    put("ledger.xlsx", sheets.ledger_xlsx({"Q1": ledger_rows[:2], "Q2": ledger_rows[2:]}), [classic, modern, euro])
    batch = [make_invoice(s, t) for s, t in ((117, "classic"), (118, "european"), (119, "modern"))]
    merged = pymupdf.open()
    for i, s in enumerate(batch):
        with pymupdf.open(stream=render_pdf(s, 30 + i), filetype="pdf") as part:
            merged.insert_pdf(part)
    put("batch.pdf", merged.tobytes(), batch)
    merged.close()

    with pymupdf.open(stream=render_pdf(make_invoice(121, "classic"), 21), filetype="pdf") as doc:
        put("encrypted.pdf", doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u"), [])
    full = render_pdf(make_invoice(122, "classic"), 22)
    put("truncated.pdf", full[: len(full) // 3], [])
    xl = sheets.invoice_xlsx(make_invoice(123, "classic"))
    put("damaged.xlsx", xl[:200] + bytes(64) + xl[264: len(xl) // 2], [])
    put("fake.pdf", b"MZ\x90\x00" + bytes(range(256)) * 8, [])
    put("empty.csv", b"", [])
    blank = degrade.images_to_pdf([__import__("numpy").full((1100, 850), 250, dtype="uint8")], 100)
    put("blank_scan.pdf", blank, [])
    return out


# ---------------------------------------------------------------------- app / API helpers
@pytest.fixture(scope="session")
def settings():
    from app.core.config import get_settings

    return get_settings()


@pytest.fixture(scope="session")
def client(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


def login(client, creds: tuple[str, str]) -> dict[str, str]:
    """Bearer-token login. The session cookie is dropped so tests stay stateless (cookie auth has its own tests)."""
    r = client.post("/api/v1/auth/login", json={"email": creds[0], "password": creds[1]},
                    headers={"Origin": "http://testserver"})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin_h(client) -> dict[str, str]:
    return login(client, ADMIN)


@pytest.fixture(scope="session")
def reviewer_h(client) -> dict[str, str]:
    return login(client, REVIEWER)


@pytest.fixture(scope="session")
def viewer_h(client) -> dict[str, str]:
    return login(client, VIEWER)


def drain(limit: int = 500) -> int:
    """Run queued jobs synchronously with the production worker code."""
    from app.worker import queue
    from app.worker.main import Worker

    w = Worker(concurrency=1, name="pytest")
    n = 0
    while n < limit:
        job = queue.claim("pytest", kinds=(queue.PROCESS_DOCUMENT, queue.EMBED_CHUNKS))
        if job is None:
            break
        w._execute(job, "pytest")
        n += 1
    return n


MIME = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".png": "image/png", ".tif": "image/tiff",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel", ".csv": "text/csv"}


def upload(client, headers, *docs: tuple[str, bytes], expect: int = 202) -> dict:
    files = [("files", (name, data, MIME.get(Path(name).suffix, "application/octet-stream"))) for name, data in docs]
    r = client.post("/api/v1/documents", files=files, headers=headers)
    assert r.status_code == expect, r.text
    return r.json()


def process(client, headers, *docs: tuple[str, bytes]) -> list[dict]:
    """Upload, run the worker, return the documents' detail payloads (in upload order)."""
    body = upload(client, headers, *docs)
    drain()
    return [client.get(f"/api/v1/documents/{d['id']}", headers=headers).json() for d in body["documents"]]
