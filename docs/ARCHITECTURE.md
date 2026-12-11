# Architecture

Verity turns financial documents (PDF, scans, photos, faxes, Excel, CSV) into verified, searchable records and
cross-checks them against each other. This document explains how the pieces fit together and why they were built
this way.

## System overview

```mermaid
flowchart LR
    subgraph Browser
        UI["Next.js web app<br/>upload · review · search · cross-verify"]
    end
    subgraph API["API process (FastAPI)"]
        MW["Middleware<br/>auth · CSRF · rate limits · size limits · headers · metrics"]
        R["REST routes /api/v1"]
        S["Search service<br/>keyword + semantic + filters"]
    end
    subgraph Workers["Worker processes (python -m app.worker)"]
        Q["Job loop<br/>claim · heartbeat · retry · recover"]
        P["Document pipeline"]
        OCR["OCR process pool<br/>Tesseract"]
        EMB["Embedding model<br/>bge-small (ONNX, local)"]
    end
    DB[("PostgreSQL + pgvector<br/>(SQLite + FTS5 locally)")]
    FS[("File storage<br/>random keys, never user file names")]
    CL["Claude API<br/>claude-opus-5-5<br/>(optional)"]

    UI -- "HTTPS, cookie session" --> MW --> R
    R --> S
    R -- "documents, jobs, records" --> DB
    R -- "originals" --> FS
    Q -- "SELECT … FOR UPDATE SKIP LOCKED" --> DB
    Q --> P
    P --> OCR
    P --> EMB
    P -- "structured extraction" --> CL
    P -- "pages, records, issues, chunks" --> DB
    P -- "read original" --> FS
    S --> DB
    S --> EMB
```

* **The API never does heavy work in a request.** An upload stores the file, creates a `documents` row and a `jobs`
  row in one transaction and returns `202 Accepted` in milliseconds. Everything else happens in workers.
* **The database is the queue.** Jobs are rows claimed with `SELECT … FOR UPDATE SKIP LOCKED` (PostgreSQL) or an
  immediate write transaction (SQLite). There is no broker to deploy or lose messages from, a job and the document
  it belongs to are committed atomically, and job history is queryable with SQL. At thousands of documents a day
  (a few per second at peak) this is far below what a single PostgreSQL instance handles; the queue module is small
  enough to swap for SQS / Redis Streams if volumes grow by orders of magnitude.
* **Workers scale horizontally.** Run more `python -m app.worker` processes (or containers) against the same
  database; `SKIP LOCKED` guarantees each job is processed once. Each worker runs N job threads plus a shared OCR
  process pool, so CPU-bound OCR uses every core without the GIL.
* **For a single-command local setup** the API starts an embedded worker (`EMBEDDED_WORKER=true`, the default).
  Production runs the worker separately (`docker-compose.yml` does).

## Document pipeline

```mermaid
flowchart TD
    A["Upload"] --> B{"Detect real type<br/>(magic bytes, not extension)"}
    B -- "unsupported / empty" --> X1["Rejected at upload<br/>with error code"]
    B -- "pdf" --> C1["PyMuPDF per page:<br/>digital text with coordinates"]
    C1 -- "page has no text layer" --> O["OCR: render 300 dpi → deskew →<br/>denoise / binarise → Tesseract<br/>(retry variants on low confidence)"]
    B -- "jpg / png / tiff (multi-frame)" --> O
    B -- "xlsx / xls / csv" --> SH["Sheet reader: every sheet,<br/>cell references kept, encoding + delimiter sniffed"]
    C1 --> L["Layout model:<br/>words → segments → lines with boxes"]
    O --> L
    L --> SEG["Segmentation: one PDF may hold many invoices<br/>(page signals: numbers, 'Page 1 of', totals)"]
    SEG --> H["Layout parser<br/>(labels, positions, tables)"]
    SEG --> LLM["Claude extraction (hybrid / llm mode)<br/>JSON schema + evidence quotes<br/>+ page images for weak OCR"]
    LLM --> G["Grounding: every AI value must be found<br/>in the document text, else withheld"]
    H --> E["Ensemble: consensus raises confidence,<br/>arithmetic decides disagreements"]
    G --> E
    SH --> LED["Ledger / line-export / invoice-sheet parser<br/>(one record per row or per invoice)"]
    E --> V["Validation rules + duplicates +<br/>cross-document checks"]
    LED --> V
    V --> I["Search index: chunks (FTS) + vectors"]
    I --> Z["completed / needs_review"]
    C1 -. "encrypted, corrupted, no content" .-> F["failed with explanation<br/>(permanent: no retry)"]
```

Every stage records a `processing_events` row with its duration, so the UI shows a timeline per document and slow
stages are visible in production.

### Reading

| Input | How | Notes |
|---|---|---|
| Digital PDF | PyMuPDF words with coordinates | Pages are processed one at a time, so a 1,000-page file needs constant memory. Damaged files are opened in repair mode; pages that cannot be read are reported (`PARTIAL_DOCUMENT`). |
| Scanned PDF / image / TIFF | Rendered at 300 dpi → OpenCV deskew, denoise, contrast, adaptive threshold → Tesseract LSTM | When confidence is low the page is re-read with other preprocessing variants and page segmentation modes, and the best result (by word confidence) wins. Multi-frame TIFFs become pages. |
| XLSX / XLS | openpyxl (read-only, streaming) / xlrd | All sheets; merged and formatted cells rendered as displayed; zip-bomb guard on uncompressed size. |
| CSV | pandas with sniffed encoding (UTF-8/16, cp1252, …) and delimiter (`,` `;` tab `|`), decimal comma support | Malformed rows are skipped and counted, not fatal. |

### Extraction

Two independent extractors run on every invoice-shaped segment:

1. **Layout parser** (`pipeline/extract/heuristic.py`) — deterministic. It finds labelled values ("Invoice No",
   "Rechnung Nr.", "Total Due", …) by position (right of / below the label), recognises item tables by their header
   row and column alignment, parses amounts in US / European / Indian digit grouping and dates in any order. It is
   fast (≈ 40 ms per document), free, works offline, and every value carries a bounding box. On OCR pages it
   also repairs typical misreads of amounts:
   - a currency symbol read as a digit
   - separators broken apart by a poor scan (`£22, 144, 72.`)
   - a tax whose leading digits were lost, when total − subtotal ends in exactly the digits that are visible

   A repair is offered as a weaker alternative and wins only when the other amounts support it. It always raises
   `OCR_CORRECTED` so a person confirms it.
2. **Claude** (`pipeline/extract/llm.py`, model `claude-opus-5-5`) — reads the document text (plus page images when
   OCR confidence is low) and returns JSON constrained by a JSON schema (structured outputs). For every value the
   model must quote the text it read it from.

Then:

* **Grounding** (`grounding.py`) checks each AI value against the document text — amounts in any number format,
  dates in any printed form, names with fuzzy matching. Values that cannot be found are **withheld** and the record
  gets an `UNGROUNDED_VALUE` error, so a hallucinated number can never reach the books unnoticed.
* **Ensemble** (`ensemble.py`) merges both: agreement raises confidence; disagreement on amounts is resolved by
  arithmetic (subtotal + tax = total, Σ lines = subtotal); remaining disagreements are flagged
  `EXTRACTOR_DISAGREEMENT` for a human.

Modes (`EXTRACTION_MODE`): `heuristic` (offline), `llm`, `hybrid` (both, recommended) and `auto` (hybrid when
credentials are available, otherwise heuristic). Permanent AI failures (refusal, truncated output, invalid JSON)
fall back to the layout parser for that segment with a warning; transient failures (rate limits, 5xx, network)
make the job retry with exponential backoff. The request enables the server-side refusal fallback
(`server-side-fallback-2026-07-01`, `fallbacks: "default"`) so a declined request is retried on a fallback model by
the API itself.

### Validation

`validation/rules.py` holds pure functions, one per rule, that return issues with a code, a severity, the field and
the expected vs. actual value:

| Code | Severity | Rule |
|---|---|---|
| `MISSING_REQUIRED_FIELD` | error | invoice number, date, supplier or total not found |
| `TOTAL_MISMATCH` | error | subtotal + tax ≠ total (cent tolerance) |
| `SUBTOTAL_MISMATCH` | error | Σ line amounts ≠ subtotal |
| `LINE_ITEM_MATH` | warning | quantity × unit price ≠ line amount |
| `INVALID_AMOUNT` | error | negative or implausible amounts |
| `TAX_RATE_UNUSUAL` | warning | effective tax rate outside 0–35 % |
| `FUTURE_DATE`, `DUE_BEFORE_ISSUE`, `OLD_DATE`, `AMBIGUOUS_DATE` | warning / info | date sanity |
| `UNKNOWN_CURRENCY`, `CURRENCY_INFERRED` | error / warning | ISO 4217 check; `$` alone is ambiguous |
| `LOW_CONFIDENCE`, `OCR_LOW_QUALITY` | warning | extraction or OCR confidence below threshold |
| `UNGROUNDED_VALUE`, `EXTRACTOR_DISAGREEMENT` | error / warning | AI value not in the document; extractors disagree |
| `DUPLICATE_INVOICE` | error | same supplier + invoice number already exists (OCR-tolerant number match) |
| `POSSIBLE_DUPLICATE` | warning | same supplier, date and total under a different number |
| `DUPLICATE_FILE` | warning | byte-identical file uploaded before (SHA-256) |
| `CROSS_DOC_MISMATCH` | error | a ledger row and the invoice document disagree on amount, date or currency |
| `NO_INVOICE_FOUND`, `PARTIAL_DOCUMENT` | warning | document level |

Any error or warning sets the record to `needs_review`; the reviewer sees the reasons, the evidence on the page and
one-click fixes ("Set total to 1,250.00"). Every correction is re-validated immediately, including the cross-checks
of other records it affects, and stored in the `corrections` audit table with old and new value.

### Cross-verification

* **Automatic.** When an invoice and a ledger row (from an Excel/CSV register) share an invoice number and supplier,
  they are compared field by field during validation, whichever arrives first. Both sides get
  `CROSS_DOC_MISMATCH` with the difference, and the record panel shows where the other copy lives.
* **On demand.** `POST /api/v1/reconciliations` compares any set of documents against another (PDF vs Excel,
  PDF vs PDF): exact number match → OCR-tolerant number match (`O`/`0`, `I`/`1`, `S`/`5`) → supplier + date + amount.
  The result lists matched, mismatched (per field) and one-sided records and exports to CSV.

## Search

```mermaid
flowchart LR
    Q["query: 'acme invoices over 5k last quarter that need review'"] --> PQ["Query parser<br/>amounts · currencies · dates · status · issue words"]
    PQ -- "filters" --> F["SQL filters on invoices"]
    PQ -- "remaining text: 'acme'" --> K["Keyword<br/>PostgreSQL tsvector / SQLite FTS5 (BM25)"]
    PQ -- "remaining text" --> SEM["Semantic<br/>bge-small embeddings (pgvector HNSW / in-memory matrix)"]
    PQ -- "remaining text" --> FM["Field match<br/>supplier, customer, invoice number"]
    K --> RRF["Reciprocal-rank fusion per record"]
    SEM --> RRF
    FM --> RRF
    F --> RRF
    RRF --> RES["ranked records with snippet, page and why it matched"]
```

Each document is indexed as page chunks plus one summary chunk per record ("Invoice INV-104 from Acme Ltd dated
March 2025, total EUR 1,250.00. Items: …"). Embeddings are computed locally (no document text leaves the server for
search). Short documents are embedded inline; for long ones (more than 24 page chunks) the record summaries are
embedded inline and the page vectors are filled in by a low-priority `embed_chunks` job, so a 1,000-page file is
reviewable as soon as extraction finishes and keyword search works immediately.

## Data model

See [DATABASE.md](DATABASE.md) for the ER diagram. In short: `documents` → `document_pages`, `invoices`
(records: invoices and ledger rows) → `invoice_line_items`, `validation_issues`; `corrections` (audit),
`processing_events` (timeline), `jobs` (queue), `text_chunks` (search), `reconciliations`, `users`.

Money is stored as `NUMERIC(18,4)` / Python `Decimal` end to end and serialised as strings in JSON — never floats.

## Reliability

| Failure | What happens |
|---|---|
| Corrupted, encrypted, empty, unsupported file | Detected at upload or first read; the document fails with a specific code and a human explanation; no retry. |
| Transient error (AI rate limit, network, DB lock) | Job re-queued with exponential backoff + jitter (`JOB_BACKOFF_BASE_S`), up to `JOB_MAX_ATTEMPTS`. The document shows "Retrying". |
| Worker crash / container killed | Running jobs stop heart-beating; any worker re-queues them after `JOB_STALE_AFTER_S` (and fails them with `WORKER_LOST` when attempts are exhausted). |
| Unexpected bug | Caught per job, logged with request / job id, retried, then failed with `INTERNAL_ERROR`; "Reprocess failed" re-queues in bulk after a fix. |
| Concurrent edits | Optimistic locking: every record has a `version`; a stale save returns `409 VERSION_CONFLICT`. |
| Partial results | Writes are short transactions; OCR, AI calls and embedding run outside transactions, so a slow call never holds locks. |

Observability: structured JSON logs with request and job ids, Prometheus metrics at `/metrics`
(requests, latency histogram, documents and jobs by status), `/api/v1/health` (liveness) and `/api/v1/ready`
(database, OCR engine, embedder).

## Technology choices

| Choice | Why |
|---|---|
| FastAPI + Pydantic v2 | typed request/response models, OpenAPI docs for free, fast. |
| SQLAlchemy 2 + Alembic | one code path for PostgreSQL (production) and SQLite (zero-setup local run, tests). |
| PostgreSQL + pgvector | ACID queue + relational data + full-text + vector search in one system to operate. |
| PyMuPDF, OpenCV, Tesseract | fast, mature, offline; Tesseract runs in a process pool to use all cores. |
| fastembed (bge-small-en-v1.5, ONNX) | good retrieval quality at 384 dimensions, CPU-only, no external service. |
| Claude (`claude-opus-5-5`) with structured outputs | strongest reading of messy layouts; JSON schema removes parsing failures; grounding removes hallucinations. |
| Next.js 16 + React 19 + TanStack Query + Tailwind 4 | fast, typed UI; API proxied same-origin so the session cookie is `SameSite=Lax` + `httpOnly`. |
