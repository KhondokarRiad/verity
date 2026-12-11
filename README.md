# Verity: document intelligence for finance teams

Verity turns invoices, receipts, scanned PDFs, photos and spreadsheets into structured, validated, searchable
records.

- **Every value is traceable.** Each extracted value links back to where it was read: a box on the page or a
  spreadsheet cell.
- **Every record is checked before anyone relies on it.** The checks cover arithmetic, missing fields, duplicates,
  and agreement with other documents such as the accounts-payable ledger.
- **People only see what the system could not verify.**

![Reviewing an invoice: values with their evidence boxes, the issue found, and a one-click fix](docs/images/review.png)

**[Live demo](https://verity-ten-lilac.vercel.app)** · **[User guide](docs/USER_GUIDE.md)** ·
**[Walkthrough video (2½ min)](https://verity-ten-lilac.vercel.app/walkthrough.webm)** ([chapters](docs/WALKTHROUGH.md)) ·
**[Evaluation report](docs/EVALUATION.md)** ·
[Architecture](docs/ARCHITECTURE.md) · [Database](docs/DATABASE.md) · [REST API](docs/API.md) ·
[Security](docs/SECURITY.md) · [Testing](docs/TESTING.md) · [AI prompts and disclosure](docs/AI_DISCLOSURE.md)

The live demo runs on free hosting. After 15 minutes without visitors the API sleeps, so the first page can take
about a minute, and the demo starts empty after every restart: upload files from [`samples/`](samples/README.md) to
try it. Sign in as `admin@verity.local`; the password is shared with reviewers together with the submission rather
than published here. See [Hosted demo](#hosted-demo-render--vercel) for how it is set up.

## Highlights

- **Evidence for every value.** Each field carries:
  - where it was read: the page and bounding box, or a cell such as `Q2 2025!F8`
  - the text it was read from
  - which extractor produced it
  - a confidence score

  The review screen draws the boxes on the page image, so a reviewer checks a value in a second instead of hunting
  for it.
- **No invented values.** A layout parser and Claude (optional) both read the document. An AI value is kept only if
  it can be found in the document's own text. Fields that are absent stay empty and are reported, never guessed.
- **The checks a bookkeeper would make:**
  - Subtotal + tax = total to the cent, using each currency's minor unit, with rounding to a whole amount
    recognised as round-off.
  - Line items add up.
  - Dates make sense: not in the future, the due date after the issue date, and day and month not ambiguous.
  - Duplicates are caught by file hash, and by invoice number + supplier with OCR look-alike characters normalised.
  - **PDF ⇄ Excel cross-verification.** Ledger rows are matched to the invoices they refer to, and every
    difference is flagged on both sides.
- **Keeps going when files are bad:**
  - The job queue lives in the database. It uses heartbeats, retries with backoff, recovers when a worker crashes,
    and tells permanent errors from transient ones.
  - A corrupted or password-protected file fails with a plain-language reason and the rest of the batch carries on.
  - A 1,000-page PDF is read page by page.
- **Search that understands finance questions.** “acme invoices over 5k last quarter that need review” becomes
  filters: an amount, a date range and a status. The remaining words go through keyword search (BM25) and semantic
  search (a local embedding model), and the two rankings are fused.
- **A dashboard that reads like a report.** One filter row (upload date and file type) scopes every figure and chart
  at once. Cards show the headline figures with trend lines and, under a date filter, the change against the previous
  period. Charts cover uploads by file type, outcomes, issues, extraction confidence, processing time, suppliers and
  currencies. Issues, suppliers, currencies and states open the matching documents or records. The chart colours come
  from Verity's own palette and were checked for colour-blind separation and contrast; every chart also has a table
  view.
- **Measured, not claimed.** A labelled dataset of 125 documents runs through the real API. It mixes:
  - digital, scanned, photographed and faxed PDFs, and spreadsheets
  - multi-invoice files and duplicates
  - planted errors and broken files
  - layouts held out from development

  It reports accuracy per field and per input type, error-detection recall, and processing time.

## Results

<!-- results:start -->
| Measured | Result |
|---|---|
| Field accuracy, 9 header fields (125 documents, 160 records) | **94.9%**: digital PDFs 97.4%, spreadsheets 100%, phone photos 96.9%, scanned PDFs 81.5% |
| Values invented for fields the document does not print | **0 of 150** |
| Records found (recall / precision) | 99.4% / 100.0% |
| Planted problems caught: wrong totals · duplicates · ledger ⇄ PDF mismatches | 8 of 8 · 12 of 12 · 7 of 9 (all 9 sent to review) |
| Good documents that failed | 0 of 119. All 6 broken files were rejected or failed with the right error code |
| Median time per document: digital PDF / scanned PDF / spreadsheet | 0.33 s / 3.1 s / 0.82 s |
| 1,000-page PDF (1,000 invoices) | 52 s end to end, 99.99% field accuracy |

These numbers come from the layout parser alone, with no API key. The machine was a laptop with 4 cores and two workers. The [full report](docs/EVALUATION.md) breaks results down by field, input type and scan quality, compares familiar with held-out layouts, and lists the most common errors.
<!-- results:end -->

## What the brief asked for, and where it is

| Task | What Verity does | Code |
|---|---|---|
| **1. Document processing** | PDF (digital text; OCR for pages without a text layer), JPG, PNG, TIFF (multi-frame), XLSX, XLS, CSV (encoding and delimiter detected). OCR prepares each image first: 300 dpi, deskew, denoise, binarise, and retries other variants when confidence is low. One PDF can hold many invoices, and they are split. Every sheet of a workbook is read. Empty and unsupported files are rejected at upload. Encrypted and corrupted files fail with an error code and a reason. | [`backend/app/pipeline`](backend/app/pipeline) |
| **2. AI extraction** | Claude (`claude-opus-5-5`) answers in a strict JSON schema and quotes its evidence. A layout parser always runs too. AI values must be found in the source text, and the two extractors are combined, with arithmetic deciding when they disagree. Each value has a confidence score and evidence. Unknown values stay `null`. On OCR pages, amounts that a poor scan broke apart are rebuilt only when the other amounts confirm them, and flagged for review. | [`pipeline/extract`](backend/app/pipeline/extract) · [prompts](docs/AI_DISCLOSURE.md) |
| **3. Validation** | Missing required fields, arithmetic (total, subtotal, line items), currency, dates, duplicate files and invoices, and cross-document mismatches. Each issue has a code, a severity (error, warning or info) and a suggested fix where one exists. Records with errors or warnings go to the review queue. | [`backend/app/validation`](backend/app/validation) · [`services/records.py`](backend/app/services/records.py) |
| **4. REST API** | Upload many files (`202`, processed in the background), status and progress, structured results, search, corrections (each record has a version number so two reviewers can't overwrite each other), approve, reject and reopen, reprocess, re-queue failed jobs, and reconciliation. OpenAPI docs are served at `/docs`. | [`backend/app/api`](backend/app/api) · [API.md](docs/API.md) |
| **5. Database and search** | Documents, pages and their text, records, line items, issues, processing events, jobs, corrections and reconciliations. Hybrid search uses SQLite FTS5 or PostgreSQL `tsvector` for keywords, vectors (pgvector HNSW in production) for meaning, and filters parsed from the query. | [`backend/app/db`](backend/app/db) · [`backend/app/search`](backend/app/search) · [DATABASE.md](docs/DATABASE.md) |
| **6. Frontend** | Next.js 16 and React 19. Pages: upload with live progress, documents, the review screen (page or sheet view, evidence boxes, inline corrections, history), review queue, records, search, cross-verification, jobs, a filterable report dashboard and user admin. | [`frontend/src`](frontend/src) |
| **7. Tests and evaluation** | 110 automated tests (pipeline, extraction, validation, API, security, jobs, search), a labelled evaluation dataset, and a 1,000-page benchmark. | [`backend/tests`](backend/tests) · [`eval`](eval) · [TESTING.md](docs/TESTING.md) · [EVALUATION.md](docs/EVALUATION.md) |

## Quick start

### Run locally (no Docker needed)

You need:
- Python 3.12
- Node.js 22+
- Tesseract OCR 5:
  - Windows: `winget install UB-Mannheim.TesseractOCR`
  - macOS: `brew install tesseract`
  - Debian or Ubuntu: `sudo apt-get install tesseract-ocr`

```powershell
scripts\setup.ps1      # Python virtualenv + backend packages, frontend packages (one time)
scripts\dev.ps1        # API with an embedded worker on :8000, web app on :3000
```

On macOS and Linux, use `./scripts/setup.sh` and `./scripts/dev.sh`.

Open <http://localhost:3000> and sign in. These demo accounts are for local development only. In production they are
switched off and the admin password must be set.

| Role | Email | Password | Can |
|---|---|---|---|
| Admin | `admin@verity.local` | `ChangeMe!2024` | everything, including deleting documents and managing users |
| Reviewer | `reviewer@verity.local` | `Review!2024` | upload, correct, approve and reject, reprocess, cross-verify |
| Viewer | `viewer@verity.local` | `Viewer!2024` | read only |

Then drag the [`samples/`](samples/README.md) folder onto **Upload**. Its README says what each file shows: OCR,
multi-invoice PDFs, a wrong total, a duplicate, ledger mismatches and broken files.

Local runs use SQLite: one file in `backend/data` with full-text search and no server to install. On first start the
API downloads the small embedding model for semantic search into `.cache/fastembed`. If that fails, for example
offline, it logs a warning and falls back to hashing embeddings, and keyword search still works.

### Run with Docker Compose (PostgreSQL + pgvector, separate workers)

```bash
cp .env.example .env              # set JWT_SECRET (48+ random characters) and ADMIN_PASSWORD
docker compose up --build         # web app on :3000, API on 127.0.0.1:8000
docker compose up --scale worker=3 -d   # more workers; they share the queue safely
```

### Hosted demo (Render + Vercel)

The [live demo](https://verity-ten-lilac.vercel.app) runs this repository on two free plans:

- **API on Render**, defined by [`render.yaml`](render.yaml), a Render Blueprint. It builds `backend/Dockerfile` and
  runs the job worker inside the API process. Render generates `JWT_SECRET` and `ADMIN_PASSWORD`; the password is
  under the service's **Environment** tab, where it can also be replaced. The Blueprint was created from the public
  repository URL, so Render is not told about pushes: redeploy the API from its Render page after changing it.
- **Web app on Vercel**, with the project root set to `frontend`, `VERITY_API_URL` set to the Render URL and
  `NEXT_PUBLIC_SHOW_DEMO_ACCOUNTS=false`. Pushes to `main` redeploy it. The web app forwards `/api/v1`, `/docs` and
  `/openapi.json` to the API, so the session cookie stays first-party. Vercel's proxy hands the API its own host
  name, though, so the API's `CORS_ORIGINS` must list the web app's address; otherwise the API rejects every
  signed-in change as cross-site.

The free API instance has 512 MB of memory, a tenth of a CPU and no persistent disk, so the demo differs from a real
deployment:

- **Search vectors come from the hashing embedder**, not the ONNX model. On the development machine, processing the
  23 sample files peaked at about 190 MB with it and about 400 MB with the model, before OCR's own ~80 MB.
- **Data lasts until the next restart.** The SQLite database and uploaded files live on the container's disk, so the
  demo starts empty after a deploy, a restart or 15 minutes without visitors. The admin account is recreated each
  time.
- **Processing is slower**, OCR especially, and uploads are capped at 25 MB per file, 20 files and 60 PDF pages.
- **One rate limit for everyone.** Requests reach the API from Render's proxy, so all visitors share one bucket.

### Optional: extraction with Claude

Without credentials, Verity extracts with its layout parser alone. Everything works offline, and the evaluation
numbers above come from this mode. To add Claude:

```powershell
ant auth login        # sign in with a Claude Console account; or set ANTHROPIC_API_KEY instead
```

If you used `ant auth login`, also set `LLM_USE_SDK_CREDENTIALS=true`. Then restart the API. With
`EXTRACTION_MODE=auto` (the default), extraction switches to hybrid: the layout parser and Claude together.

The settings are:
- Model `claude-opus-5-5`, effort `medium`, structured JSON output.
- Page images are sent only when OCR quality is low.
- The server-side **refusal fallback** is on by default (`LLM_SERVER_FALLBACK=true`). If the model declines a
  request, the API retries it on a fallback model. Set `LLM_SERVER_FALLBACK=false` to turn it off.

The full prompts are in [AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md).

## Tests and evaluation

```powershell
cd backend
.venv\Scripts\python -m pytest            # 111 tests, under a minute
.venv\Scripts\python -m ruff check .
cd ..\frontend
npx tsc --noEmit; npm run build
```

```powershell
# labelled dataset (125 documents, seed 7) and the 1,000-page benchmark, then the report
backend\.venv\Scripts\python eval\generate_dataset.py --out eval\data
backend\.venv\Scripts\python eval\generate_dataset.py --out eval\bench --benchmark-only
backend\.venv\Scripts\python eval\run_eval.py run --data eval\data --name main
backend\.venv\Scripts\python eval\run_eval.py run --data eval\bench --name benchmark
backend\.venv\Scripts\python eval\run_eval.py report     # writes docs/EVALUATION.md
```

The evaluator uploads every file through the public API, waits for the background workers, and scores what the API
returns. Nothing in the pipeline sees the labels.

## Architecture

```mermaid
flowchart LR
    UI["Next.js web app"] -- "cookie session" --> API["FastAPI<br/>auth · CSRF · rate limits · /api/v1"]
    API -- "documents, jobs" --> DB[("PostgreSQL + pgvector<br/>(SQLite + FTS5 locally)")]
    API -- "originals" --> FS[("File storage")]
    W["Workers<br/>claim · heartbeat · retry · recover"] -- "SKIP LOCKED claims" --> DB
    W --> P["Pipeline: detect type → read<br/>(text / OCR / sheets) → segment →<br/>extract → ground → validate → index"]
    P --> OCR["Tesseract<br/>process pool"]
    P --> EMB["Local embeddings<br/>bge-small (ONNX)"]
    P -. "optional" .-> CL["Claude API<br/>claude-opus-5-5"]
    P -- "pages, records, issues, chunks" --> DB
```

The API never processes files itself. It stores the upload, creates a job, and answers `202`. Workers claim jobs from
the database (`FOR UPDATE SKIP LOCKED` on PostgreSQL), so any number of them can run with no message broker. A
worker that dies leaves a stale heartbeat, and its job is picked up again. [ARCHITECTURE.md](docs/ARCHITECTURE.md)
has the pipeline and search diagrams and the reasons for each technology choice.

## Database schema

```mermaid
erDiagram
    users ||--o{ documents : uploads
    documents ||--o{ document_pages : "pages + text"
    documents ||--o{ invoices : "records"
    documents ||--o{ jobs : "queued work"
    documents ||--o{ processing_events : "timeline"
    documents ||--o{ text_chunks : "search index"
    invoices ||--o{ invoice_line_items : contains
    invoices ||--o{ validation_issues : "issues"
    invoices ||--o{ corrections : "audit trail"
    users ||--o{ corrections : makes
    users ||--o{ reconciliations : runs
```

| Table | Holds |
|---|---|
| `documents` | The file: hash, type, status, stage, progress, page and OCR counts, error code and message, timing, duplicate link |
| `document_pages` | Text per page or sheet, source (text, OCR or sheet), OCR confidence, words and lines with boxes |
| `invoices` | One record per invoice or ledger row: the fields, and per-field value, confidence, evidence and extractor. Also status, review reasons, version number, and a duplicate link |
| `invoice_line_items` | Description, quantity, unit price, amount, evidence |
| `validation_issues` | Code, severity, field, message, expected value (record-level or document-level) |
| `corrections` | Audit trail: who, when, field, old → new, comment, approve, reject and reopen decisions |
| `jobs` / `processing_events` | The durable queue (attempts, lease, heartbeat, error) and the per-stage timeline |
| `text_chunks` | Search index: page and record-summary chunks with their embedding |
| `reconciliations` | Saved PDF ⇄ Excel comparisons with summary and row results |

Columns, indexes and the PostgreSQL specifics (pgvector HNSW, `tsvector` GIN, `pg_trgm`) are in
[DATABASE.md](docs/DATABASE.md). Migrations are managed with Alembic.

## Project layout

```
backend/            FastAPI app, worker, pipeline, validation, search, tests, Alembic migrations, Dockerfile
  app/pipeline/     detect · pdf · ocr (+ process pool, preprocessing) · spreadsheet · layout · extract/ (parser, LLM, grounding, ensemble)
  app/validation/   rules and the issue catalogue
  app/services/     records (validation, duplicates, cross-checks), reconciliation, storage
  app/search/       query parsing, keyword + semantic retrieval, embeddings, index
  app/worker/       job queue and worker loop (embedded in the API or `python -m app.worker`)
frontend/           Next.js app (src/app, src/components, src/lib), e2e walkthrough recorder, Dockerfile
eval/               dataset generator, evaluator, report writer, committed results (results/main, results/benchmark)
samples/            23 sample files covering every scenario
docs/               architecture, database, API, security, testing, evaluation, walkthrough, AI disclosure
scripts/            setup, dev and demo launchers, video encoder
```

## Configuration

Every setting has a safe development default. The full list is in [`.env.example`](.env.example). The ones you are
most likely to change:

| Setting | Default | Notes |
|---|---|---|
| `DATABASE_URL` | empty (SQLite in `DATA_DIR`) | `postgresql+psycopg://…` for PostgreSQL |
| `EXTRACTION_MODE` | `auto` | `heuristic`, `llm`, `hybrid`; `auto` is hybrid when credentials exist |
| `EMBEDDED_WORKER` / `WORKER_CONCURRENCY` | `true` / `1` | Run workers separately in production (`python -m app.worker`) |
| `OCR_LANG` / `OCR_WORKERS` | `eng` / CPUs − 1 | e.g. `eng+deu+fra` |
| `MAX_UPLOAD_MB` / `MAX_FILES_PER_UPLOAD` / `MAX_PDF_PAGES` | 200 / 50 / 3000 | Enforced while streaming, not after |
| `JWT_SECRET`, `ADMIN_PASSWORD` | dev values | **Required** with `ENVIRONMENT=production`. Start-up fails if they are weak |

## Security

- **Sign-in and passwords.** Passwords are hashed with argon2id. Sessions are JWTs in an `httpOnly` cookie, and
  writes made with the cookie need an allowed `Origin`. Roles are viewer, reviewer and admin.
- **Request limits.** Rate limits apply to login, uploads and the API. Upload and body size limits are enforced
  while streaming.
- **Uploaded files.** The file type comes from the file's bytes, not its extension. Stored files get random names.
  Downloads are sandboxed, and CSV export blocks spreadsheet formulas.
- **Headers and proxies.** Strict security headers are set, and `X-Forwarded-For` is trusted only from your own
  proxy.
- **Production.** Configuration is checked at start-up.

The threat table and production checklist are in [SECURITY.md](docs/SECURITY.md).

## Design decisions

- **A queue in the database, not Redis or Celery.** One less service to run and secure. Jobs are visible in the UI
  and survive restarts, and `SKIP LOCKED` scales to many workers. A broker can replace it behind the same interface
  if volume ever needs one.
- **Parser plus LLM, not LLM alone.** The layout parser is fast, free and deterministic, and it gives the LLM's
  answer something to be checked against. When both agree, confidence goes up. When they disagree, the arithmetic
  decides. When the AI states a value that isn't in the document, the value is dropped. Every number in the
  evaluation comes from the parser alone, so the results hold without an API key.
- **Exact decimals end to end.** Amounts are `Decimal` in Python, `NUMERIC(18,4)` in the database, and strings in
  JSON. Tolerances follow each currency's minor unit. A fixed percentage would hide a ₹1.22 error on a ₹1.2M
  invoice.
- **SQLite locally, PostgreSQL in production.** The same models and migrations run on both. Each backend uses its
  native search: FTS5 on SQLite, `tsvector` and pgvector on PostgreSQL.

## Limitations

- **The Claude path was not tested live.** It is tested with a stubbed client. Every evaluation number comes from
  the layout parser alone.
- **The Docker Compose stack has not been run.** Docker is not installed on the development machine, so the
  PostgreSQL + pgvector setup with separate workers is untested. The API's Docker image itself is built by Render and
  serves the hosted demo, and GitHub Actions runs the tests, an evaluation smoke run and the frontend build on every
  push.
- **The hosted demo is a free-plan demo**, not a production deployment. [Hosted demo](#hosted-demo-render--vercel)
  lists what it gives up.
- **Accuracy is lowest on the hardest inputs:** low-quality scans and faxes, and the held-out statement layout,
  whose invoice number is missed. That miss also hides some ledger mismatches. The [evaluation](docs/EVALUATION.md)
  breaks this down.
- **The dataset is synthetic.** It was generated so that it could be labelled exactly. Real supplier documents will
  surface layouts it does not have, which is what the review queue and corrections are for.
- **OCR languages.** OCR is English by default. Other Tesseract languages can be installed and set with `OCR_LANG`,
  and the Docker image includes German, French, Spanish and Italian.

## AI-assisted development

This project was built with an AI coding assistant (Claude Code with Claude Opus 5.5), directed and reviewed by the
engineer. [AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md) has the full extraction prompt, the JSON schema and the request
settings Verity uses at runtime, and describes how the assistant was used to build it.
