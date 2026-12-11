#!/usr/bin/env python
"""Generate Verity's labelled evaluation dataset.

Every document is rendered from a ground-truth invoice specification, so each file comes with
the exact values a perfect system would extract. The mix covers what the brief asks for:
digital PDFs, scanned PDFs (clean / noisy / poor), phone photos, PNG scans, fax TIFFs, XLSX/XLS
invoices, CSV line exports, AP ledgers (multi-sheet), multi-invoice PDFs, exact and re-scanned
duplicates, injected arithmetic errors, ledger-vs-invoice mismatches and broken files.

Two invoice layouts (h1_statement, h2_grid) are *held out*: the extraction heuristics were never
tuned on them, so their scores show how the system copes with unseen layouts.

    python eval/generate_dataset.py --out eval/data            # 125 documents
    python eval/generate_dataset.py --out eval/data --scale 0.3 # quick subset
    python eval/generate_dataset.py --out eval/bench --benchmark-only   # 1000-page PDF + 40-page scan
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import sys
import time
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cv2
import pymupdf
from generator import degrade, sheets
from generator.spec import InvoiceSpec, make_invoice
from generator.templates import DEV_TEMPLATES, HELDOUT_TEMPLATES, printed_label, render_pdf

LABEL_KEYS = ("invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name",
              "subtotal", "tax", "total", "currency")

TEMPLATE_OPTIONS: dict[str, dict] = {
    "classic": {"currencies": ["USD", "GBP", "CAD", "AUD", "BDT"]},
    "modern": {"currencies": ["USD", "GBP", "AUD", "EUR"]},
    "european": {"currencies": ["EUR"]},
    "receipt": {"currencies": ["USD", "GBP", "EUR", "AUD"], "drop_customer": True, "items": (1, 4)},
    "consulting": {"currencies": ["USD", "GBP", "EUR", "CAD"], "qty_column": False, "items": (1, 4)},
    "india_gst": {"currencies": ["INR"]},
    "multipage": {"currencies": ["USD", "GBP", "EUR"], "items": (30, 45)},
    "h1_statement": {"currencies": ["USD", "GBP", "EUR", "AUD"], "qty_column": False},
    "h2_grid": {"currencies": ["USD", "GBP", "CAD", "INR"]},
}


def record_label(spec: InvoiceSpec, *, printed: bool = True, record_type: str = "invoice") -> dict:
    lab = printed_label(spec) if printed else spec.label()
    out = {"record_type": record_type, **{k: lab[k] for k in LABEL_KEYS}, "line_items": lab["line_items"]}
    out["injected"] = lab.get("injected", [])
    return out


def ledger_label(spec: InvoiceSpec, total_override: Decimal | None = None) -> dict:
    total = total_override if total_override is not None else spec.total
    return {
        "record_type": "ledger_entry", "invoice_number": spec.number, "invoice_date": spec.issue_date.isoformat(),
        "due_date": None, "supplier_name": spec.supplier.name, "customer_name": None,
        "subtotal": None if spec.subtotal is None else format(spec.subtotal, "f"),
        "tax": None if spec.tax is None else format(spec.tax, "f"),
        "total": format(total, "f"), "currency": spec.currency, "line_items": [], "injected": [],
    }


def csv_label(spec: InvoiceSpec) -> dict:
    lab = record_label(spec, printed=False)
    lab["due_date"] = None  # the export has no due-date column
    return lab


class Builder:
    def __init__(self, out: Path, seed: int) -> None:
        self.out = out
        self.files = out / "files"
        self.rng = random.Random(seed)
        self.seed_counter = seed * 100_000
        self.used_numbers: set[str] = set()
        self.docs: list[dict] = []
        self.counter = 0

    # ------------------------------------------------------------------ specs
    def spec(self, template: str, **overrides) -> InvoiceSpec:
        opts = TEMPLATE_OPTIONS[template]
        while True:
            self.seed_counter += 1
            r = random.Random(self.seed_counter)
            kw = {
                "currency": r.choice(opts["currencies"]),
                "drop_customer": opts.get("drop_customer", False),
                "qty_column": opts.get("qty_column", True),
            }
            if "items" in opts:
                kw["n_items"] = r.randint(*opts["items"])
            kw.update(overrides)
            s = make_invoice(self.seed_counter, template, **kw)
            key = "".join(ch for ch in s.number.upper() if ch.isalnum())
            if key not in self.used_numbers:
                self.used_numbers.add(key)
                return s

    # ------------------------------------------------------------------ output
    def add(self, name: str, data: bytes, *, kind: str, records: list[dict], split: str = "dev",
            template: str | None = None, quality: str | None = None, expect: dict | None = None,
            expected_issues: list[dict] | None = None, duplicate_of: str | None = None, notes: str | None = None) -> str:
        self.counter += 1
        fname = f"{self.counter:03d}_{name}"
        (self.files / fname).write_bytes(data)
        pages = None
        if data[:5] == b"%PDF-":
            try:
                with pymupdf.open(stream=data, filetype="pdf") as d:
                    pages = d.page_count
            except Exception:  # noqa: BLE001 - deliberately broken files
                pages = None
        self.docs.append({
            "file": f"files/{fname}", "kind": kind, "split": split, "template": template, "quality": quality,
            "pages": pages, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "expect": expect or {"status": "processed"}, "records": records,
            "expected_issues": expected_issues or [], "duplicate_of": duplicate_of, "notes": notes,
        })
        return f"files/{fname}"

    def seed_for(self, spec: InvoiceSpec) -> int:
        return int(hashlib.sha256(spec.number.encode()).hexdigest()[:8], 16)


# ---------------------------------------------------------------------- rendering helpers
def pages_rgb(pdf: bytes, dpi: int) -> list:
    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        n = d.page_count
    return [degrade.render_page_rgb(pdf, i, dpi) for i in range(n)]


def scanned_pdf(pdf: bytes, rng: random.Random, level: str, dpi: int = 200) -> bytes:
    imgs = [degrade.scan(p, rng, level) for p in pages_rgb(pdf, dpi)]
    return degrade.images_to_pdf(imgs, dpi)


def gray(img):
    return cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if img.ndim == 3 else img


def concat_pdfs(parts: list[bytes]) -> bytes:
    out = pymupdf.open()
    for p in parts:
        with pymupdf.open(stream=p, filetype="pdf") as d:
            out.insert_pdf(d)
    data = out.tobytes(garbage=3, deflate=True)
    out.close()
    return data


def letter_pdf(rng: random.Random) -> bytes:
    """A business letter: a real document that contains no invoice."""
    doc = pymupdf.open()
    page = doc.new_page()
    text = (
        "Northwind Facilities Group\n12 Harbour Street, Leeds LS1 4AB\n\n"
        f"Dear Ms. Patel,\n\nThank you for meeting with us on {rng.randint(2, 27)} March. As discussed, our team will\n"
        "begin the office refurbishment in the second week of April. Please make sure the meeting rooms\n"
        "on the third floor are cleared before work starts. A detailed schedule will follow next week.\n\n"
        "We look forward to working with you.\n\nKind regards,\n\nJames Whitfield\nProject Coordinator"
    )
    page.insert_text((72, 90), text, fontsize=11, fontname="helv")
    data = doc.tobytes()
    doc.close()
    return data


def blank_scan_pdf() -> bytes:
    import numpy as np

    img = np.full((1100, 850), 250, dtype=np.uint8)
    return degrade.images_to_pdf([img], 100)


def encrypted_pdf(pdf: bytes) -> bytes:
    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        return d.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner-secret", user_pw="user-secret")


def corrupt_zip(data: bytes, rng: random.Random) -> bytes:
    b = bytearray(data)
    for _ in range(64):
        i = rng.randrange(200, len(b) - 200)
        b[i] = rng.randrange(256)
    return bytes(b[: int(len(b) * 0.6)])


# ---------------------------------------------------------------------- the dataset
def build(b: Builder, scale: float) -> None:
    rng = b.rng

    def n(k: int) -> int:
        return max(1, round(k * scale))

    digital: list[tuple[InvoiceSpec, bytes, str]] = []  # (spec, pdf, path) of clean digital invoices

    # 1. digital PDFs across every layout (dev + held-out)
    for t in DEV_TEMPLATES + HELDOUT_TEMPLATES:
        for _ in range(n(5)):
            s = b.spec(t)
            pdf = render_pdf(s, b.seed_for(s))
            split = "heldout" if t in HELDOUT_TEMPLATES else "dev"
            path = b.add(f"{t}_digital.pdf", pdf, kind="pdf_digital", split=split, template=t, quality="digital",
                         records=[record_label(s)])
            digital.append((s, pdf, path))

    # 2. scanned (image-only) PDFs at three quality levels
    scan_templates = ["classic", "modern", "european", "consulting", "india_gst", "h1_statement", "h2_grid", "multipage"]
    for level in ("clean", "noisy", "poor"):
        for i in range(n(6)):
            t = scan_templates[(i + {"clean": 0, "noisy": 3, "poor": 5}[level]) % len(scan_templates)]
            s = b.spec(t, n_items=rng.randint(12, 18)) if t == "multipage" else b.spec(t)
            pdf = scanned_pdf(render_pdf(s, b.seed_for(s)), rng, level)
            b.add(f"{t}_scan_{level}.pdf", pdf, kind="pdf_scanned", template=t, quality=level,
                  split="heldout" if t in HELDOUT_TEMPLATES else "dev", records=[record_label(s)])

    # 3. phone photos (JPEG) and PNG scans
    for i in range(n(8)):
        t = ["classic", "modern", "receipt", "european", "consulting", "h2_grid", "receipt", "india_gst"][i % 8]
        s = b.spec(t)
        page = pages_rgb(render_pdf(s, b.seed_for(s)), 170)[0]
        b.add(f"{t}_photo.jpg", degrade.encode(degrade.photo(page, rng), "jpeg", quality=82, dpi=170),
              kind="image_photo", template=t, quality="photo", split="heldout" if t in HELDOUT_TEMPLATES else "dev",
              records=[record_label(s)])
    for i in range(n(6)):
        t = ["modern", "classic", "h1_statement", "european", "receipt", "consulting"][i % 6]
        level = "clean" if i % 2 == 0 else "noisy"
        s = b.spec(t)
        page = pages_rgb(render_pdf(s, b.seed_for(s)), 200)[0]
        b.add(f"{t}_scan_{level}.png", degrade.encode(gray(degrade.scan(page, rng, level)), "png", dpi=200),
              kind="image_png", template=t, quality=level, split="heldout" if t in HELDOUT_TEMPLATES else "dev",
              records=[record_label(s)])

    # 4. fax TIFFs (multi-page where the invoice is long)
    for i in range(n(6)):
        t = ["classic", "european", "multipage", "consulting", "h2_grid", "india_gst"][i % 6]
        s = b.spec(t, n_items=rng.randint(14, 20)) if t == "multipage" else b.spec(t)
        frames = [degrade.fax(p, rng) for p in pages_rgb(render_pdf(s, b.seed_for(s)), 200)]
        b.add(f"{t}_fax.tif", degrade.multi_tiff(frames, fax_mode=True), kind="tiff_fax", template=t, quality="fax",
              split="heldout" if t in HELDOUT_TEMPLATES else "dev", records=[record_label(s)])

    # 5. spreadsheet invoices
    for _ in range(n(6)):
        s = b.spec("classic")
        b.add("invoice.xlsx", sheets.invoice_xlsx(s), kind="xlsx_invoice", quality="digital",
              records=[record_label(s, printed=False)])
    for _ in range(n(4)):
        s = b.spec("classic")
        b.add("invoice.xls", sheets.invoice_xls(s), kind="xls_invoice", quality="digital",
              records=[record_label(s, printed=False)])

    # 6. CSV line-level exports (several invoices each)
    csv_variants = [{"delimiter": ","}, {"delimiter": ";", "decimal_comma": True}, {"delimiter": ",", "encoding": "cp1252"}]
    for i in range(n(3)):
        specs = [b.spec("classic") for _ in range(rng.randint(3, 5))]
        v = csv_variants[i % len(csv_variants)]
        b.add("line_export.csv", sheets.lines_csv(specs, **v), kind="csv_lines", quality="digital",
              records=[csv_label(s) for s in specs], notes=f"csv options {v}")

    # 7. multi-invoice PDFs (one file, several invoices: segmentation)
    for _ in range(n(3)):
        specs = [b.spec(t) for t in rng.sample(["classic", "modern", "european", "consulting", "india_gst"], 3)]
        pdf = concat_pdfs([render_pdf(s, b.seed_for(s)) for s in specs])
        b.add("batch_3_invoices.pdf", pdf, kind="pdf_multi", quality="digital", records=[record_label(s) for s in specs])

    # 8. injected arithmetic errors (printed total != subtotal + tax)
    expected_err = []
    for i in range(n(8)):
        t = ["classic", "modern", "european", "consulting", "india_gst", "h2_grid", "classic", "modern"][i % 8]
        s = b.spec(t, inject_error=True)
        pdf = render_pdf(s, b.seed_for(s))
        kind, q = "pdf_digital", "digital"
        if i % 3 == 2:  # some of them scanned
            pdf, kind, q = scanned_pdf(pdf, rng, "clean"), "pdf_scanned", "clean"
        b.add(f"{t}_wrong_total.pdf", pdf, kind=kind, template=t, quality=q, records=[record_label(s)],
              split="heldout" if t in HELDOUT_TEMPLATES else "dev",
              expected_issues=[{"invoice_number": s.number, "code": "TOTAL_MISMATCH"}])
        expected_err.append(s.number)

    # 9. duplicates: exact re-uploads and re-scans of invoices already in the set
    picks = rng.sample([d for d in digital if d[0].template not in ("multipage",)], k=min(len(digital), n(8)))
    for j, (s, pdf, path) in enumerate(picks):
        if j % 2 == 0:
            b.add(f"{s.template}_copy.pdf", pdf, kind="pdf_digital", template=s.template, quality="digital",
                  split="heldout" if s.template in HELDOUT_TEMPLATES else "dev", records=[record_label(s)],
                  duplicate_of=path, notes="byte-identical re-upload",
                  expected_issues=[{"code": "DUPLICATE_FILE"}, {"invoice_number": s.number, "code": "DUPLICATE_INVOICE"}])
        else:
            b.add(f"{s.template}_rescan.pdf", scanned_pdf(pdf, rng, "clean"), kind="pdf_scanned",
                  template=s.template, quality="clean", split="heldout" if s.template in HELDOUT_TEMPLATES else "dev",
                  records=[record_label(s)], duplicate_of=path, notes="same invoice scanned again",
                  expected_issues=[{"invoice_number": s.number, "code": "DUPLICATE_INVOICE"}])

    # 10. AP ledgers covering digital invoices; some rows disagree with the invoice (cross-verification)
    pool = [d for d in digital if d[0] not in [p[0] for p in picks]]
    rng.shuffle(pool)
    ledger_sets = [pool[i::3] for i in range(3)]
    for li, members in enumerate(ledger_sets):
        members = members[: max(4, n(10))]
        if not members:
            continue
        rows, labels, issues = [], [], []
        for k, (s, _pdf, _path) in enumerate(members):
            override = None
            if k % 4 == 1:  # every fourth row posts a different amount than the invoice shows
                override = s.total + Decimal(rng.choice(["35.00", "120.00", "0.50", "1000.00"]))
                issues.append({"invoice_number": s.number, "code": "CROSS_DOC_MISMATCH"})
            rows.append(sheets.ledger_row(s, total_override=override))
            labels.append(ledger_label(s, override))
        if li < 2:
            half = len(rows) // 2
            data = sheets.ledger_xlsx({"Q1 2025": rows[:half], "Q2 2025": rows[half:]})
            name, kind = "ap_ledger.xlsx", "xlsx_ledger"
        else:
            data, name, kind = sheets.ledger_xls(rows), "ap_ledger.xls", "xls_ledger"
        b.add(name, data, kind=kind, quality="digital", records=labels, expected_issues=issues,
              notes="ledger rows reference invoices elsewhere in the dataset")

    # 11. documents that must fail (or be rejected) gracefully
    s = b.spec("classic")
    pdf = render_pdf(s, b.seed_for(s))
    b.add("truncated.pdf", pdf[: len(pdf) // 3], kind="corrupted", records=[],
          expect={"status": "failed", "error_code": ["CORRUPTED_FILE", "PARTIAL_DOCUMENT"]}, notes="file cut at 33%")
    b.add("password_protected.pdf", encrypted_pdf(render_pdf(b.spec("modern"), 11)), kind="corrupted", records=[],
          expect={"status": "failed", "error_code": ["ENCRYPTED_FILE"]})
    b.add("damaged.xlsx", corrupt_zip(sheets.invoice_xlsx(b.spec("classic")), rng), kind="corrupted", records=[],
          expect={"status": "failed", "error_code": ["CORRUPTED_FILE"]})
    b.add("not_really.pdf", bytes(rng.randrange(256) for _ in range(4096)), kind="corrupted", records=[],
          expect={"status": "rejected", "error_code": ["UNSUPPORTED_FILE_TYPE"]}, notes="random bytes")
    b.add("empty.csv", b"", kind="corrupted", records=[], expect={"status": "rejected", "error_code": ["EMPTY_FILE"]})
    b.add("blank_scan.pdf", blank_scan_pdf(), kind="corrupted", records=[],
          expect={"status": "failed", "error_code": ["NO_READABLE_CONTENT"]}, notes="an empty scanned page")
    b.add("business_letter.pdf", letter_pdf(rng), kind="non_invoice", records=[],
          expect={"status": "processed"}, expected_issues=[{"code": "NO_INVOICE_FOUND"}],
          notes="a real document without any invoice in it")


def build_benchmark(b: Builder, pages: int, scanned_pages: int) -> None:
    """One very large digital PDF (one invoice per page) and a long scanned PDF."""
    specs, parts = [], []
    t0 = time.perf_counter()
    while sum(1 for _ in parts) < pages:
        s = b.spec(["classic", "modern", "european", "india_gst"][len(parts) % 4], n_items=b.rng.randint(1, 5))
        specs.append(s)
        parts.append(render_pdf(s, b.seed_for(s)))
    big = concat_pdfs(parts)
    b.add(f"batch_{pages}_pages.pdf", big, kind="benchmark_digital", quality="digital",
          records=[record_label(s) for s in specs], notes=f"{pages} one-page invoices in one PDF")
    print(f"  rendered {pages}-page PDF in {time.perf_counter() - t0:.1f}s")
    if scanned_pages:
        sspecs, imgs = [], []
        while len(imgs) < scanned_pages:
            s = b.spec(["classic", "modern", "european"][len(imgs) % 3], n_items=b.rng.randint(1, 4))
            sspecs.append(s)
            imgs.append(degrade.scan(pages_rgb(render_pdf(s, b.seed_for(s)), 200)[0], b.rng, "clean"))
        b.add(f"scanned_batch_{scanned_pages}_pages.pdf", degrade.images_to_pdf(imgs, 200), kind="benchmark_scanned",
              quality="clean", records=[record_label(s) for s in sspecs], notes=f"{scanned_pages} scanned invoices")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "data")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--scale", type=float, default=1.0, help="multiply document counts (0.3 = quick subset)")
    ap.add_argument("--benchmark-only", action="store_true", help="only the large-document benchmark files")
    ap.add_argument("--benchmark-pages", type=int, default=1000)
    ap.add_argument("--benchmark-scanned-pages", type=int, default=40)
    args = ap.parse_args()

    if args.out.exists():
        shutil.rmtree(args.out)
    (args.out / "files").mkdir(parents=True)
    b = Builder(args.out, args.seed)
    t0 = time.perf_counter()
    if args.benchmark_only:
        build_benchmark(b, args.benchmark_pages, args.benchmark_scanned_pages)
    else:
        build(b, args.scale)
    manifest = {
        "name": "verity-benchmark" if args.benchmark_only else "verity-eval",
        "version": 1, "seed": args.seed, "scale": args.scale,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "documents": b.docs,
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    kinds: dict[str, int] = {}
    for d in b.docs:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    n_records = sum(len(d["records"]) for d in b.docs)
    print(f"wrote {len(b.docs)} documents ({n_records} labelled records) to {args.out} in {time.perf_counter() - t0:.1f}s")
    for k, v in sorted(kinds.items()):
        print(f"  {k:20s} {v}")


if __name__ == "__main__":
    main()
