# Database schema

One schema, two engines: **PostgreSQL 16 + pgvector** in production (`docker-compose.yml`), **SQLite** (WAL mode,
FTS5) for a zero-setup local run and the test suite. The schema is managed by Alembic
(`backend/migrations/versions/0001_initial_schema.py`); engine-specific search structures are created by the same
migration.

```mermaid
erDiagram
    users ||--o{ documents : uploads
    users ||--o{ corrections : makes
    users ||--o{ reconciliations : creates
    documents ||--o{ document_pages : "has pages"
    documents ||--o{ invoices : "yields records"
    documents ||--o{ validation_issues : "document-level issues"
    documents ||--o{ processing_events : "timeline"
    documents ||--o{ jobs : "queued work"
    documents ||--o{ text_chunks : "search index"
    documents ||--o{ corrections : "audit"
    documents |o--o{ documents : "duplicate_of"
    invoices ||--o{ invoice_line_items : contains
    invoices ||--o{ validation_issues : "record issues"
    invoices ||--o{ corrections : "edits & decisions"
    invoices |o--o{ invoices : "duplicate_of"
    invoices |o--o{ text_chunks : "summary chunk"

    users {
        uuid id PK
        string email UK
        string full_name
        string password_hash "argon2id"
        string role "viewer | reviewer | admin"
        bool is_active
        timestamptz last_login_at
    }
    documents {
        uuid id PK
        string filename "sanitised original name"
        string file_type "pdf | image | xlsx | xls | csv"
        string mime_type
        bigint size_bytes
        string sha256 "duplicate-file detection"
        string storage_key "random path, never the user file name"
        string status "queued | processing | completed | needs_review | failed"
        string stage "reading | ocr | extracting | validating | indexing | done | retry_scheduled"
        float progress "0..1"
        int page_count
        int pages_processed
        int ocr_page_count
        float avg_ocr_confidence
        int invoice_count
        int issue_count
        string error_code
        text error_message
        string extraction_mode "heuristic | llm | hybrid"
        int processing_ms
        uuid duplicate_of_id FK
        uuid uploaded_by_id FK
        json meta "file facts, sheets, extraction report, LLM usage"
        timestamptz started_at
        timestamptz completed_at
    }
    document_pages {
        bigint id PK
        uuid document_id FK
        int page_number "UK with document_id"
        string source "text | ocr | sheet | failed"
        string label "sheet name"
        text text "extracted text"
        float width
        float height
        float ocr_confidence
        int word_count
        int duration_ms
        text error
        json meta "words / lines with boxes, OCR variant"
    }
    invoices {
        uuid id PK
        uuid document_id FK
        int sequence "position in the document"
        string record_type "invoice | ledger_entry"
        string source_ref "Sheet!row for spreadsheet rows"
        int page_start
        int page_end
        string invoice_number
        string invoice_number_norm "indexed, OCR-normalised"
        date invoice_date
        date due_date
        string supplier_name
        string supplier_norm
        string customer_name
        numeric subtotal "18,4"
        numeric tax "18,4"
        numeric total "18,4"
        string currency "ISO 4217"
        float confidence
        string extraction_method
        string status "valid | needs_review | approved | rejected"
        json review_reasons "issue codes"
        json fields "per field: value, confidence, source, page, bbox, evidence, previous"
        json extraction_flags
        json extraction_meta "cross-checks, tax lines, notes"
        uuid duplicate_of_id FK
        int version "optimistic locking"
        uuid reviewed_by_id FK
        timestamptz reviewed_at
    }
    invoice_line_items {
        bigint id PK
        uuid invoice_id FK
        int position
        text description
        numeric quantity
        numeric unit_price
        numeric amount
        float confidence
        json evidence "page, bbox or cell"
    }
    validation_issues {
        bigint id PK
        uuid document_id FK
        uuid invoice_id FK "null = document-level"
        string code "TOTAL_MISMATCH, DUPLICATE_INVOICE, ..."
        string severity "error | warning | info"
        string field
        text message
        string expected
        string actual
    }
    corrections {
        bigint id PK
        uuid document_id FK
        uuid invoice_id FK
        uuid user_id FK
        string user_email "kept if the user is deleted"
        string action "edit | approve | reject | reopen"
        string field
        json old_value
        json new_value
        text comment
        timestamptz created_at
    }
    processing_events {
        bigint id PK
        uuid document_id FK
        uuid job_id
        string stage "uploaded | started | read | extract | validate | index | done | retry | failed | recovered | reprocess"
        string level
        text message
        int duration_ms
        json details
        timestamptz created_at
    }
    jobs {
        uuid id PK
        string kind "process_document | embed_chunks"
        uuid document_id FK
        json payload
        string status "queued | running | succeeded | failed"
        int priority
        int attempts
        int max_attempts
        timestamptz run_after "backoff"
        string locked_by
        timestamptz locked_at
        timestamptz heartbeat_at "crash detection"
        text last_error
        string error_code
        timestamptz started_at
        timestamptz finished_at
    }
    text_chunks {
        bigint id PK
        uuid document_id FK
        uuid invoice_id FK
        int page_number
        int chunk_index
        string kind "page | summary"
        text text
        vector embedding "384-d, bge-small"
    }
    reconciliations {
        uuid id PK
        string name
        string status
        json left_document_ids
        json right_document_ids
        json summary "matched / mismatched / one-sided counts"
        json results "row-level comparison"
        uuid created_by_id FK
        timestamptz created_at
    }
```

## Design notes

* **Records, not just invoices.** `invoices` holds every structured record: invoices found in PDFs and images
  (`record_type = invoice`) and rows of accounts-payable ledgers or exports (`ledger_entry`, with
  `source_ref = "Q2!7"`). Both are validated, searched, reviewed and cross-checked the same way.
* **Typed columns for what is queried, JSON for provenance.** Header values live in typed, indexed columns
  (`NUMERIC(18,4)` money, `DATE` dates) so filters, duplicates and reports are plain SQL. `fields` keeps, per
  field, the confidence, which extractor produced it, the page and bounding box (or spreadsheet cell), the evidence
  quote and the previous value after a manual correction - what the review screen shows.
* **Everything is history.** `processing_events` records each pipeline stage with its duration;
  `corrections` records every edit and decision with old and new value, who and when; `jobs` keeps attempts and
  errors. Nothing is overwritten silently.
* **Normalised match keys.** `invoice_number_norm` (upper-case alphanumerics) and `supplier_norm` (legal-form
  suffixes removed: *Ltd, GmbH, LLC, Pvt.* …) back duplicate detection and cross-document matching through
  the composite index `ix_invoices_dupe_key`; OCR-confusable characters are handled in the matcher.
* **Deletes cascade** from a document to its pages, records, issues, chunks and events; references from audit rows
  and duplicate pointers are `SET NULL`, so deleting a document never deletes someone else's history.

## Indexes

| Index | Purpose |
|---|---|
| `ix_documents_status_created`, `documents.sha256`, `documents.file_type` | dashboards, status lists, duplicate files |
| `ix_invoices_dupe_key (supplier_norm, invoice_number_norm)`, `invoice_number_norm` | duplicates, cross-document matching |
| `ix_invoices_date`, `ix_invoices_total`, `invoices.status` | record filters ("over 5,000 last quarter needing review") |
| `ix_jobs_claim (status, priority, run_after)` | the worker's claim query |
| `validation_issues.code`, `processing_events.created_at` | issue filters, timelines, throughput stats |
| PostgreSQL: `ix_text_chunks_tsv` (GIN on a generated `tsvector`) | keyword search |
| PostgreSQL: `ix_text_chunks_embedding` (HNSW, cosine) | semantic search |
| PostgreSQL: `ix_invoices_supplier_trgm` (GIN, `pg_trgm`) | fuzzy supplier search |
| PostgreSQL: `ix_invoices_fields_gin` (GIN `jsonb_path_ops`) | queries on field provenance |
| SQLite: `text_chunks_fts` (FTS5, BM25) + triggers | keyword search; vectors are scanned in memory (`_VectorCache`) |

## Scaling notes

* At thousands of documents a day (≈ 1 M records a year) every query above is index-backed. The largest table is
  `text_chunks` (≈ one row per 1,200 characters of text); HNSW keeps semantic search sub-linear.
* Page words with boxes (for highlighting) live in `document_pages.meta`. For multi-million-page archives move
  them to object storage next to the original file; the API already reads them through one function.
* Partitioning `processing_events` and `text_chunks` by month is the next step if retention grows into years.
