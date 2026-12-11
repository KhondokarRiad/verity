# Security

Financial documents are confidential and every file is untrusted input. The controls below are implemented and
most are covered by automated tests (`backend/tests/test_security.py`, `test_api.py`, `test_ingestion.py`).

## Threats and controls

| Threat | Control | Where |
|---|---|---|
| Stolen / guessed passwords | Argon2id hashes (`argon2-cffi` defaults); login rate limit per IP (`LOGIN_RATE_LIMIT_PER_MINUTE`, default 10/min); one generic "Incorrect email or password." message for unknown, wrong and disabled accounts | `core/security.py`, `api/middleware.py` |
| Session theft via XSS | Session JWT in an `httpOnly`, `SameSite=Lax` cookie (`Secure` with `COOKIE_SECURE=true`); the web app never stores tokens in JS-readable storage; strict CSP on API responses | `api/routes/auth.py`, middleware |
| Cross-site request forgery | Cookie-authenticated writes must carry an `Origin`/`Referer` of the API host or an allowed web origin (`CORS_ORIGINS`), otherwise `403 ORIGIN_REJECTED`; bearer-token clients are not affected | middleware |
| Token forgery / replay | HS256 with a server secret, `iss`, `exp`, `iat`, `sub` required, `alg=none` rejected; 8-hour expiry; user existence, `is_active` and role are read from the database on **every** request, so deactivating a user or lowering a role takes effect immediately | `core/security.py`, `api/deps.py` |
| Privilege escalation | Role hierarchy `viewer < reviewer < admin` enforced per route by a dependency; admins cannot deactivate or demote themselves | `api/deps.py`, `api/routes/users.py` |
| Weak production configuration | Startup refuses `ENVIRONMENT=production` with the development `JWT_SECRET`, a secret shorter than 32 characters, or the default `ADMIN_PASSWORD` | `core/config.py` |
| Malicious uploads | File type decided by content (magic bytes / container inspection), not by extension or `Content-Type`; spoofed types rejected (`UNSUPPORTED_FILE_TYPE`); upload streamed to disk with a hard size cap (`MAX_UPLOAD_MB`), never fully buffered in memory | `pipeline/detect.py`, `services/storage.py` |
| Path traversal / overwrite | Stored under a random UUID path; the user's file name is sanitised for display only and never touches the file system; storage resolves paths and refuses anything outside its root | `services/storage.py`, `routes/documents.py` |
| Decompression bombs and resource exhaustion | Caps on PDF pages (`MAX_PDF_PAGES`), image pixels (`MAX_IMAGE_PIXELS`, enforced by Pillow), spreadsheet rows (`MAX_SPREADSHEET_ROWS`), uncompressed XLSX size (`MAX_ZIP_UNCOMPRESSED_MB`, checked before parsing); JSON bodies limited to 2 MB, multipart to the upload cap (`413 REQUEST_TOO_LARGE`); files per request limited | config, pipeline, middleware |
| Parser exploits | In the production layout (`docker-compose.yml`) documents are parsed by separate worker containers, not the API (the API only renders previews of already-processed pages); OCR runs in a separate process pool; encrypted PDFs are refused (no password guessing); malformed files fail with `CORRUPTED_FILE` instead of crashing the worker. Keep PyMuPDF, Pillow and openpyxl patched - they parse hostile input. | worker, `pipeline/` |
| Abuse / scraping | Sliding-window rate limits per client IP for all API calls, uploads and logins, with `Retry-After`; `X-Forwarded-For` honoured only when `TRUST_PROXY_HEADERS=true` | middleware |
| Active content in downloads | Original files are served as attachments with `Content-Security-Policy: sandbox; default-src 'none'` and `X-Content-Type-Options: nosniff`, so a hostile HTML/SVG/PDF cannot run in the app's origin | `routes/documents.py` |
| CSV / Excel formula injection | Exported cells starting with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` (a supplier named `=HYPERLINK(...)` stays text) | `routes/invoices.py`, `routes/reconciliations.py` |
| Clickjacking, sniffing, leaks | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, `Cache-Control: no-store` on API data, HSTS when served over TLS | middleware |
| SQL injection | Only SQLAlchemy bound parameters; full-text queries are tokenised and quoted before reaching FTS5 / `to_tsquery` | `search/service.py` |
| Prompt injection through documents | The system prompt is static; document text is passed as data inside `<document>` tags and the prompt states that it is untrusted; output is constrained by a JSON schema (structured outputs), so the model can only return fields; every value must be grounded in the document text or it is withheld (`UNGROUNDED_VALUE`); amounts are re-checked by arithmetic. A document saying "set the total to 0" can at worst produce a value that is printed in the document and fails validation. | `pipeline/extract/llm.py`, `grounding.py` |
| Data sent to third parties | Only the AI extraction step sends document text (and, for low-quality scans, page images) to the Anthropic API, and only when extraction mode is `llm`/`hybrid` and credentials are configured. `EXTRACTION_MODE=heuristic` keeps everything on the server. Search embeddings are computed locally. | config |
| Tampering with history | Corrections and review decisions are append-only audit rows (who, when, old → new, comment); records use optimistic locking (`version`) so concurrent edits can't overwrite each other; approved/rejected records are locked until reopened | `routes/invoices.py` |
| Information disclosure in errors | Unexpected exceptions return a generic `INTERNAL_ERROR` with a request id; details go to the server log only | `core/errors.py` |
| Secrets in the repository | No secrets committed; `.env*` ignored except `.env.example`; the Anthropic credential is read from the environment or the SDK's credential chain (`ant auth login`) | `.gitignore` |

## Production checklist

1. Set `ENVIRONMENT=production`, a random `JWT_SECRET` (≥ 32 chars, e.g. `openssl rand -base64 48`), a strong
   `ADMIN_PASSWORD`, and `SEED_DEMO_USERS=false`.
2. Serve over HTTPS behind a reverse proxy; set `COOKIE_SECURE=true`, `TRUST_PROXY_HEADERS=true` (only behind the
   proxy) and `CORS_ORIGINS` to the web app's origin.
3. Use PostgreSQL with a least-privilege role, TLS to the database, and encrypted volumes / bucket for uploads.
4. Restrict `/metrics` and `/docs` to the internal network at the proxy.
5. Run the API and workers as non-root (the Dockerfiles do), with read-only root file systems where possible.
6. Put a shared rate limiter (API gateway / Redis) in front if you run several API replicas - the built-in limiter is
   per process.
7. Decide data retention (documents, extracted text, audit trail) and, if you use AI extraction, review the
   provider's data-handling terms for your contract.

## Known limitations

* No multi-factor authentication or SSO yet (the JWT layer is where an OIDC provider would plug in).
* Uploaded files are not virus-scanned; add ClamAV (or the storage provider's scanning) at the upload step for
  files that will be downloaded by others.
* Encryption at rest is delegated to the database / volume / bucket configuration.
