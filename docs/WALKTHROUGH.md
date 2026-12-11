# Walkthrough

**Video:** [watch it in the browser](https://verity-ten-lilac.vercel.app/walkthrough.webm) (about 2½ minutes,
captioned, no audio). GitHub offers a file this large only as a download, so the file,
[`walkthrough.webm`](../frontend/public/walkthrough.webm), sits in the web app's `public` folder and the hosted web
app serves it. Any current browser plays it; drag a downloaded copy into a Chrome or Edge tab if your player does not.

The video was recorded through the real UI on a fresh, empty instance. A reviewer signs in and uploads the 23 files
in [`samples/`](../samples/README.md), and everything after that is what the system actually did with them. Nothing
is mocked or staged. Waiting for processing is fast-forwarded 5×, and the video says so while it happens. The batch
took 43 seconds from upload to the last finished document. That was on a laptop CPU (Intel Core i5-10210U, 4 cores)
with two workers and no LLM key set, so extraction ran on the layout parser.

## Chapters

Times are approximate.

| Time | What happens |
|---|---|
| 0:00 | Sign in as the reviewer account |
| 0:16 | Upload 23 mixed files in one batch: digital PDFs, scans, a phone photo, a fax, Excel, CSV, and broken files. Each upload becomes a job in the durable queue |
| 0:37 | Documents list. The truncated and password-protected PDFs fail with a plain-language reason, and the rest of the batch is unaffected |
| 0:44 | `100_classic_wrong_total.pdf`. Every value links to the place on the page it was read from. Subtotal + tax ≠ total, so the record is flagged. The reviewer applies the suggested fix, saves (all checks run again), approves, and opens **History** (stage timings, plus each correction with who, when, and old → new) |
| 1:09 | `116_ap_ledger.xlsx`. Ledger rows are records whose evidence is a cell reference (`Q2 2025!F8`). The row for INV77920 disagrees with the invoice PDF, so both sides get `CROSS_DOC_MISMATCH`, and the ledger row's own arithmetic is wrong too |
| 1:28 | Review queue: only what needs a person, with the reasons |
| 1:33 | Search: “invoices over 1000 that need review” becomes filters (total ≥ 1,000, status needs review). After that, a semantic query |
| 1:49 | Cross-verification: six invoice PDFs against the ledger, with matched, mismatched, and one-sided rows, the field that differs, the disputed amount per currency, and CSV export |
| 2:06 | Jobs, then the dashboard report. The **PDFs** filter rescopes every card and chart at once, and issues, suppliers, currencies and states open the matching documents or records |

## Screenshots

| | |
|---|---|
| ![Dashboard](images/dashboard.png) **Dashboard** | ![Upload](images/upload.png) **Upload** |
| ![Documents](images/documents.png) **Documents, with failures explained** | ![Review](images/review.png) **Review: evidence boxes, issue, one-click fix** |
| ![Ledger](images/ledger-crosscheck.png) **Excel ledger row vs invoice PDF** | ![Review queue](images/review-queue.png) **Review queue** |
| ![Search](images/search.png) **Search with understood filters** | ![Reconciliation](images/reconciliation.png) **PDF vs Excel reconciliation** |

## Re-recording it

The recorder drives the installed Microsoft Edge through Playwright and captures frames with the DevTools screencast.
OpenCV encodes them, so no browser download or ffmpeg is needed.

```powershell
scripts\demo-api.cmd          # terminal 1: API + worker on :8000 with an empty data folder (backend\data-demo)
scripts\demo-web.cmd          # terminal 2: production build of the web app on :3000 (run `npm run build` first)
cd frontend; node e2e/walkthrough.mjs ..\walkthrough-out
cd ..; backend\.venv\Scripts\python scripts/encode_video.py walkthrough-out frontend/public/walkthrough.webm --fps 10 --codec VP80
```

Delete `backend\data-demo` before recording again so the instance starts empty. The script prints one line per step
and saves a screenshot for any step that fails, so it doubles as an end-to-end smoke test of the UI.

## Script for a narrated recording (6–8 minutes)

The captioned video shows the product. A walkthrough for reviewers works better with a person explaining the
decisions. This outline uses the same demo. Record the screen with the Windows Snipping Tool (Record, with the
microphone on) or OBS Studio.

1. **The problem (30 s).** Thousands of financial documents a day, in every format, some of them scanned badly.
   Values have to be extracted, checked, and cross-checked against other documents such as the AP ledger. The goal
   is that people only look at what the system could not verify.
2. **Architecture (60 s).** Open [ARCHITECTURE.md](ARCHITECTURE.md) and walk through the diagram:
   - Uploads are stored and queued in the database. The queue is durable, retries with backoff, and recovers after
     a worker crash.
   - Each job runs ingestion: digital text, OCR on scans and images, or spreadsheet parsing. Then extraction: a
     layout parser, plus Claude when a key is set, with every value grounded back to its source. Then validation,
     then indexing for keyword and semantic search.
   - SQLite locally, PostgreSQL with pgvector in Docker.
3. **Upload the samples (60 s).** Drop the `samples` folder onto Upload. Point out that the API answers at once and
   that progress comes from the queue. When the batch finishes, open Documents and show that the broken files
   failed with a reason, without taking the batch down.
4. **Review and correct (90 s).** Open `100_classic_wrong_total.pdf`:
   - Click a field to show its evidence box on the page.
   - Explain the total mismatch, apply the fix, save, and approve.
   - Show History: the audit trail, and the version check that stops two reviewers overwriting each other.
   - Open a scanned document to show per-field confidence, and what happens when OCR is unsure.
5. **Cross-verification (60 s).** Open the ledger, select the INV77920 row, and show both flagged sides. Then run
   Cross-verify with the PDFs against the ledger and export the CSV.
6. **Search (30 s).** Run “invoices over 1000 that need review” and show the understood filters. Then run a
   semantic query.
7. **API (30 s).** Open `http://localhost:8000/docs`. Show uploads, status, results, search, corrections, and
   reprocessing failed jobs.
8. **Evidence of quality (60 s).**
   - Open [EVALUATION.md](EVALUATION.md): field accuracy by input type, zero invented values on fields that are
     absent, error-detection recall, and processing time per page.
   - Show the 1,000-page benchmark.
   - Then [TESTING.md](TESTING.md): the test suite and what it covers.
9. **Limits and AI use (30 s).** Cover:
   - Accuracy on the hardest scans, and the held-out layout whose invoice number is missed.
   - That the LLM path is optional and switched off without credentials.
   - [AI_DISCLOSURE.md](AI_DISCLOSURE.md): the prompts, and how the project was built with an AI coding assistant.
