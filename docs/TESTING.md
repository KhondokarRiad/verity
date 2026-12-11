# Testing

Two layers check the system:

1. **Automated tests** (`backend/tests`, pytest): 111 tests, under a minute on a laptop. They cover every stage
   of the pipeline, the API and the failure paths. The CI workflow (`.github/workflows/ci.yml`) runs them on every
   push, together with an evaluation smoke run and the frontend type check and build. Every run so far has passed
   ([GitHub Actions](https://github.com/KhondokarRiad/verity/actions)).
2. **UI walkthrough** (`frontend/e2e/walkthrough.mjs`): drives the real web app through every main flow against a
   running instance, in Microsoft Edge via Playwright. It reports each step and saves a screenshot of any step that
   fails. This script recorded the [walkthrough video](WALKTHROUGH.md).
3. **Evaluation** (`eval/`): the whole system run against a labelled dataset, measuring accuracy, speed and
   reliability. Results are in [EVALUATION.md](EVALUATION.md).

## Running the tests

```bash
cd backend
.venv/Scripts/python -m pytest          # Windows: .venv\Scripts\python -m pytest
.venv/Scripts/python -m pytest -m "not slow"   # skip the OCR-heavy tests
.venv/Scripts/python -m ruff check app tests ../eval
```

The tests need Tesseract (as the application does). They use a temporary data directory and SQLite database, the
offline layout parser (`EXTRACTION_MODE=heuristic`) and generate their own documents with the evaluation
generator, so they never touch real data or the network (the embedding model is downloaded once and cached).

## What is covered

| File | Tests | Covers |
|---|---:|---|
| `test_ingestion.py` | 22 | File type detection by content (PDF, JPEG, PNG, TIFF, XLSX, XLS, CSV), spoofed extensions, a `.docx` renamed to `.xlsx`, empty and random-byte files; digital PDF text with coordinates; encrypted and truncated PDFs; **OCR** of a noisy scan, a phone photo and a G4 fax TIFF; XLSX with several sheets, XLS numbers rendered as displayed, CSV delimiter / decimal-comma / encoding detection (UTF-8, Windows-1252); row limits |
| `test_extraction.py` | 21 | **AI extraction**: the request sent to Claude (model, structured-output schema, effort, refusal fallback, document wrapping), grounding of AI values and the merge with the layout parser, a hallucinated value being withheld, refusal / `max_tokens` / invalid JSON falling back to the parser, transient errors becoming retries (all with a stubbed client). **Layout parser** on each invoice layout, 40-line multi-page invoices, a printed wrong total, several invoices in one PDF, no invented due date, AP ledger rows with cell evidence, CSV grouping, an Excel invoice. **OCR repairs**: amounts whose separators a poor scan broke apart and a tax that lost its leading digits are rebuilt only when the arithmetic supports them, never on digital pages |
| `test_validation.py` | 26 | Every business rule: required fields, cent-exact totals (including a ₹1.00 error on a ₹1.2 M invoice), round-off to whole amounts, currency minor units (JPY), line arithmetic, subtotal, tax rate, dates, currencies, confidence, extraction flags; reconciliation matching (exact, OCR-confused `INV-1O02`, supplier + date + amount) and per-currency totals (amounts in different currencies are never added together); natural-language query parsing |
| `test_search.py` | 5 | Chunking with overlap, embedding text compaction, length-bucketed embedding batches give identical vectors, hashing fallback embedder |
| `test_api.py` | 15 | **End to end through HTTP**: login, cookie and bearer auth, roles; multi-file upload with per-file rejections; background processing; structured results; page images with ETag; text, history with stage durations, original download; spreadsheet cell grid; duplicate re-upload; correction workflow with optimistic locking, `RECORD_LOCKED`, re-open and the audit trail; ledger ↔ PDF cross-check; reconciliation endpoint; search (keyword, semantic, natural-language filters); record filters and formula-safe CSV export; stats, meta, health, readiness, metrics; reprocess, `ALREADY_QUEUED`, delete |
| `test_jobs.py` | 8 | **Queue and failures**: exclusive claims, retry with backoff, permanent errors not retried, a crashed worker's job recovered, a transient AI error retried then succeeding, an unexpected exception giving up after the maximum attempts and bulk re-queue, encrypted / truncated / damaged / blank files failing with specific codes, a letter without an invoice, deferred background indexing of long documents |
| `test_security.py` | 13 | Security headers, CSRF origin check on cookie sessions, forged / expired / `alg=none` tokens, Argon2id, login rate limit, upload and JSON size limits, file-count limit, file-name sanitising, production configuration checks, sandboxed downloads, viewers cannot edit, `X-Forwarded-For` spoofing |

Latest local run (Windows 11, Python 3.12.10, Tesseract 5.5.3): see the end of this file.

## What the tests do not cover

* **The live Claude API.** The AI path is tested against a stubbed client that returns realistic responses,
  refusals and errors; no API credentials were available while building. Run the hybrid evaluation once
  credentials are configured (see [EVALUATION.md](EVALUATION.md)).
* **PostgreSQL.** Tests run on SQLite. The PostgreSQL-specific parts (pgvector HNSW, `tsvector`, `SKIP LOCKED`,
  advisory-locked migrations) are exercised by the Docker setup, which was not run on the development machine
  (no Docker available there).
* **The web app, beyond smoke level.** It is type-checked and built. The walkthrough script exercises every main
  flow in a real browser, but it waits for elements and outcomes rather than asserting on every value, so it is a
  smoke test, not a regression suite. There are no component tests.

## Evaluation harness

```bash
python eval/generate_dataset.py --out eval/data            # 125 labelled documents (≈ 30 s)
python eval/run_eval.py run --data eval/data --name main   # full pipeline, ≈ 2 min
python eval/run_eval.py report                             # writes docs/EVALUATION.md
```

`run_eval.py` starts the real application in-process with a fresh database, uploads every file through the HTTP
API in batches, lets the background workers process them, reads the results back through the API and scores them
against the labels. Per-document results are written to `eval/results/<name>/documents.csv` and every wrong or
missing value to `field_errors.jsonl`, so each number in the report can be traced to files.

## Latest local run

12 December 2026, on Windows 11 Pro (build 26200) with an Intel Core i5-10210U (4 cores, 8 threads) and 3.8 GB
RAM. Software: Python 3.12.10, Tesseract 5.5.3, Node.js 24.14, Microsoft Edge 158.

| Check | Command | Result |
|---|---|---|
| Backend tests | `python -m pytest` (in `backend`) | **111 passed** in 48 s |
| Lint | `python -m ruff check app tests ../eval` | All checks passed |
| Frontend type check | `npm run lint` (`tsc --noEmit`) | no errors |
| Frontend production build | `npm run build` | compiled; 13 routes |
| UI walkthrough | `node e2e/walkthrough.mjs` against a fresh instance | 9 of 9 steps passed, 23 sample files processed in 43 s |
| Evaluation | `python eval/run_eval.py run …` | see [EVALUATION.md](EVALUATION.md) |

Not run on this machine: the Docker Compose stack (Docker was not installed). The GitHub Actions workflow runs on
every push, and Render builds the API's Docker image for the [hosted demo](../README.md#hosted-demo-render--vercel).
