# REST API

Base path `/api/v1`. Interactive OpenAPI documentation (Swagger UI) is served at **`/docs`** and the schema at
`/openapi.json` when the API runs (`http://127.0.0.1:8000/docs`); this page is the overview.

* **Auth.** `POST /auth/login` returns a JWT and also sets it as an `httpOnly`, `SameSite=Lax` cookie. Browsers use
  the cookie; scripts send `Authorization: Bearer <token>`. Cookie-authenticated writes must come from an allowed
  `Origin` (CSRF protection).
* **Roles.** `viewer` reads everything; `reviewer` also uploads, corrects, approves, reprocesses and reconciles;
  `admin` also deletes documents and manages users.
* **Errors** share one shape and a stable machine-readable code:
  ```json
  {"error": {"code": "VERSION_CONFLICT", "message": "This record was changed by someone else…", "request_id": "6f1c…", "details": {}}}
  ```
* **Money** is a decimal string (`"1250.00"`), never a float. Dates are ISO `YYYY-MM-DD`.
* **Pagination**: `?page=1&page_size=25` → `{"items": [...], "total": 123, "page": 1, "page_size": 25}`.
* Every response carries `X-Request-ID` (sent back from the request if provided) for log correlation.

## Endpoints

| Method & path | Role | What it does |
|---|---|---|
| `POST /auth/login` | – | `{email, password}` → `{access_token, token_type, expires_at, user}` + session cookie |
| `POST /auth/logout` | any | clears the cookie (204) |
| `GET /auth/me` | any | the signed-in user |
| **Documents** | | |
| `POST /documents` | reviewer | multipart, field `files` (repeatable, up to `MAX_FILES_PER_UPLOAD`). Returns **202** with `documents` (queued) and `rejected` (per-file error codes). Processing happens in the background. |
| `GET /documents` | viewer | list; `status` (`queued`, `processing`, `completed`, `needs_review`, `failed`, `active`), `file_type`, `kind` (`pdf`, `image`, `spreadsheet`), `days` (uploaded in the last N days), `q` (file name), `sort` |
| `GET /documents/status?ids=a,b,c` | viewer | lightweight progress for many documents (what the UI polls) |
| `GET /documents/{id}` | viewer | metadata, counts, timing, error code + message, document-level issues |
| `GET /documents/{id}/status` | viewer | status, stage, progress, pages processed |
| `GET /documents/{id}/results` | viewer | **the structured JSON result**: every record with values, per-field confidence and evidence, line items and issues |
| `GET /documents/{id}/invoices` | viewer | the document's records (full detail) |
| `GET /documents/{id}/pages` · `/pages/{n}` | viewer | per-page source (`text` / `ocr` / `sheet`), OCR confidence, timing; one page with text and word boxes |
| `GET /documents/{id}/pages/{n}/image?width=` | viewer | page preview JPEG (ETag-cached) aligned with evidence boxes |
| `GET /documents/{id}/pages/{n}/cells?start=&limit=` | viewer | spreadsheet grid for a sheet (cell values as displayed) |
| `GET /documents/{id}/text` | viewer | all extracted text, page by page |
| `GET /documents/{id}/file` | viewer | the original file (download, sandboxed `Content-Security-Policy`) |
| `GET /documents/{id}/history` | viewer | processing timeline (stages, durations, retries), jobs and corrections |
| `POST /documents/{id}/reprocess` | reviewer | re-run the pipeline (202); `409 ALREADY_QUEUED` if it is already queued or running |
| `DELETE /documents/{id}` | admin | delete the document, its file and all derived data (204) |
| **Records** | | |
| `GET /invoices` | viewer | filter: `status` (`valid`, `needs_review`, `approved`, `rejected`, `open`), `record_type`, `currency`, `supplier`, `q`, `date_from`, `date_to`, `min_total`, `max_total`, `issue` (code), `severity`, `document_id`, `kind` and `days` (of the record's document, as on the dashboard); `sort` |
| `GET /invoices/export.csv` | viewer | same filters, CSV (UTF-8 BOM for Excel; cells starting with `= + - @` are neutralised) |
| `GET /invoices/{id}` | viewer | one record with fields, line items, issues, cross-checks |
| `GET /invoices/{id}/corrections` | viewer | audit trail: who changed what, old → new, comments, decisions |
| `PATCH /invoices/{id}` | reviewer | correct values: `{"version": 3, "fields": {"total": "1250.00"}, "line_items": [...], "comment": "…"}`. Re-validates immediately (including duplicates and cross-checks). `409 VERSION_CONFLICT` if the record changed meanwhile, `409 RECORD_LOCKED` if approved/rejected, `422` for invalid values. |
| `POST /invoices/{id}/approve` · `/reject` · `/reopen` | reviewer | `{"version": n, "comment": "…"}`. Approving a record that still has errors requires a comment (`422 COMMENT_REQUIRED`). |
| **Search** | | |
| `GET /search?q=&mode=hybrid\|keyword\|semantic&limit=` | viewer | natural-language search. Filters are parsed out of the query (amounts, currencies, dates, *needs review*, *duplicates*, issue words) and returned as `parsed.chips`; the rest is matched by keyword (BM25 / `tsvector`), semantic vectors and field matches, fused by reciprocal rank. Each hit has a snippet, page and why it matched. |
| **Cross-verification** | | |
| `POST /reconciliations` | reviewer | `{"left_document_ids": [...], "right_document_ids": [...], "name": "…", "amount_tolerance": "0.01"}` → 201 with `summary` (matched, mismatched, missing on either side, mismatches by field, totals and the disputed amount per currency, since amounts in different currencies are never added together) and row-level `results` |
| `GET /reconciliations` · `/{id}` · `/{id}/export.csv` | viewer | history, detail, CSV |
| **Jobs** | | |
| `GET /jobs?status=&kind=&document_id=` | viewer | background jobs with attempts, errors, timing |
| `GET /jobs/{id}` | viewer | one job |
| `POST /jobs/reprocess-failed` | reviewer | re-queue every failed document, or `{"document_ids": [...]}` (202) |
| **Admin & system** | | |
| `GET /users` · `POST /users` · `PATCH /users/{id}` | admin | manage users (role, name, password, deactivate) |
| `GET /stats?days=&kind=` | viewer | the dashboard report, scoped to documents uploaded in the last `days` days and of one `kind` (`pdf`, `image`, `spreadsheet`): documents by status, type and kind; records by status, type and confidence band; issues by code; processing times; uploads over time by kind (`series`, by day, week or month); the previous period for comparison; top suppliers; invoice value by currency; the live job queue (never scoped) |
| `GET /meta` | viewer | limits, extraction mode, model, issue catalogue (codes, severities, descriptions) |
| `GET /` | – | API index: name, version, links to the docs and health check |
| `GET /api/v1/health` · `/api/v1/ready` | – | liveness; readiness (database, OCR engine, embedder) |
| `GET /metrics` | – | Prometheus metrics (restrict at the proxy in production) |

## Example session

```bash
API=http://127.0.0.1:8000/api/v1
TOKEN=$(curl -s $API/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"reviewer@verity.local","password":"Review!2024"}' | jq -r .access_token)
H="Authorization: Bearer $TOKEN"

# upload several files at once -> 202, processing continues in the background
curl -s $API/documents -H "$H" -F files=@invoice.pdf -F files=@scan.jpg -F files=@ap_ledger.xlsx | jq '.documents[].id'

# poll progress, then read the structured result
curl -s "$API/documents/status?ids=$ID" -H "$H"
curl -s $API/documents/$ID/results -H "$H" | jq '.records[0] | {invoice_number, total, currency, status, issues}'

# everything waiting for a human, newest first
curl -s "$API/invoices?status=needs_review" -H "$H"

# fix a value (optimistic locking with the record's version)
curl -s -X PATCH $API/invoices/$INV -H "$H" -H 'Content-Type: application/json' \
  -d '{"version": 1, "fields": {"total": "1250.00"}, "comment": "Total checked against the PDF"}'

# natural-language search
curl -s -G $API/search -H "$H" --data-urlencode 'q=acme invoices over 5000 eur last quarter needing review'

# PDF vs Excel cross-verification
curl -s $API/reconciliations -H "$H" -H 'Content-Type: application/json' \
  -d "{\"left_document_ids\": [\"$PDF1\", \"$PDF2\"], \"right_document_ids\": [\"$LEDGER\"]}" | jq .summary
```

## Upload rejections and processing errors

Rejected at upload (per file, the rest of the batch is accepted): `UNSUPPORTED_FILE_TYPE` (decided by content, not
extension), `EMPTY_FILE`, `FILE_TOO_LARGE`. The whole request: `422` too many files, `413 REQUEST_TOO_LARGE`,
`429 RATE_LIMITED` (with `Retry-After`).

Processing failures (document `status = failed`, `error_code` + explanation): `CORRUPTED_FILE`, `ENCRYPTED_FILE`,
`NO_READABLE_CONTENT`, `FILE_TOO_LARGE` (page / pixel / row limits), `PROCESSING_FAILED`, `INTERNAL_ERROR`,
`WORKER_LOST`. Transient problems (`TRANSIENT_ERROR`, AI rate limits) are retried automatically and only reported
when retries are exhausted.
