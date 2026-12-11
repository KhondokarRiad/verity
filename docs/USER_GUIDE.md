# Verity user guide

Verity reads invoices, receipts, scans and spreadsheets. It pulls out the important facts (invoice number, dates,
supplier, amounts, line items), checks that they make sense, and shows a person only what needs a human look.

This guide explains where everything is on the screen and what happens behind each step. The screenshots come from a
run with the [sample files](../samples/README.md).

**Contents:** [The big picture](#1-the-big-picture) · [Getting in](#2-getting-in) ·
[The screen](#3-the-screen-at-a-glance) · [Upload](#4-upload-files) · [Documents](#5-documents-follow-the-processing) ·
[Review a record](#6-review-a-record) · [Review queue](#7-review-queue) · [Search](#8-search) ·
[Cross-verify](#9-cross-verify-invoices-against-a-ledger) · [Records](#10-records) · [Dashboard](#11-dashboard) ·
[Jobs](#12-jobs) · [Users and roles](#13-users-and-roles) · [What the labels mean](#14-what-the-labels-mean) ·
[5-minute tour](#15-a-5-minute-tour) · [Questions](#16-common-questions) · [Behind the scenes](#17-behind-the-scenes)

---

## 1. The big picture

Every file you upload goes through the same steps, one after another:

```mermaid
flowchart TD
    U([You upload files]) --> Q[Waiting in queue]
    Q --> R[Reading pages]
    R -->|file cannot be read| F([Failed])
    R --> E[Extracting fields]
    E --> V[Validating and cross-checking]
    V --> I[Indexing for search]
    I -->|every check passed| C([Completed])
    I -->|something to check| N([Needs review])
    N --> P([You fix it, then approve or reject])
```

| Step (as the app shows it) | What is happening |
|---|---|
| **Waiting in queue** | The file is saved and waits its turn. Files are processed in the background, so you can keep working. |
| **Reading pages** | Verity takes the text out of the file. A digital PDF already has text. A scan, photo or fax has none, so Verity first cleans the image (straightens, removes noise) and then reads it with OCR (optical character recognition). Spreadsheets are read cell by cell, on every sheet. |
| **Extracting fields** | Verity finds the invoice number, dates, supplier, customer, currency, subtotal, tax, total and line items. It also records *where* each value was found, so you can check it. A value that is not in the document stays empty: Verity never guesses. One PDF holding several invoices is split into one record per invoice. |
| **Validating and cross-checking** | Verity checks the numbers and the dates: do the lines add up to the subtotal, and does subtotal + tax equal the total? Is the currency known, is the due date after the invoice date? It also looks for duplicates and compares the record with other documents, such as a ledger. |
| **Indexing for search** | The text and the facts are stored so that [Search](#8-search) can find them by words and by meaning. |
| **Result** | **Completed**: everything checked out. **Needs review**: readable, but something needs a person; it goes to the [Review queue](#7-review-queue). **Failed**: the file could not be read, for example because it is password-protected or damaged. The reason is shown. |

A problem that is probably temporary (for example a timeout) is retried automatically. Meanwhile the app shows
**Temporary error — retry scheduled**.

---

## 2. Getting in

- **Live demo:** <https://verity-ten-lilac.vercel.app>. Sign in as `admin@verity.local` with the password you were
  given.
- **First visit after a quiet spell:** the free server sleeps after 15 minutes without visitors. The sign-in page
  then shows *"Starting the server…"*. Wait up to a minute and it disappears by itself.
- **The demo starts empty after every restart.** Upload files from the [`samples/`](../samples/README.md) folder to
  try it.
- **On your own computer:** follow *Quick start* in the [README](../README.md#quick-start). The local sign-in page
  lists ready-made demo accounts.
- A sign-in lasts 8 hours. **Sign out** is the arrow icon in the top-right corner.

---

## 3. The screen at a glance

![Dashboard: menu on the left, search bar on top](images/dashboard.png)

**Left menu**: where you go:

| Menu item | What you do there |
|---|---|
| **Dashboard** | A report of the overall numbers: how much was processed, how much needs review, how fast it was. Filter it by upload date and file type. |
| **Upload** | Add new files. |
| **Documents** | See every uploaded file and its status. Open one to review it. |
| **Review queue** | Your to-do list: records that need a person. The number next to it is how many are waiting. |
| **Records** | One table of every invoice and ledger row found, to filter and export. |
| **Search** | Find anything by words, by meaning, or with plain-language filters. |
| **Cross-verify** | Compare invoices with a ledger or register, and see what matches and what does not. |
| **Jobs** | The background work list: what is running, what was retried, what failed. |
| **Users** | Add people and choose what they may do. Admins only. |

**Top bar**:
- the search box, which works from any page;
- the theme button (light, dark or system);
- your name and role;
- **Sign out**.

**Bottom left**:
- **Extraction**: *layout parser* means the built-in reader is extracting the values. *hybrid AI* means Claude
  is used as well, when an API key is configured.
- the version number.

On a narrow window the menu folds away behind the **☰** button at the top left.

---

## 4. Upload files

**Where:** **Upload** in the menu, or the **Upload** button on the Dashboard and the Documents page.

![The Upload page with 23 files selected](images/upload.png)

1. Drag files onto the dashed box, or click **Choose files**. You can drop a whole folder.
2. Check the list. Remove a file with the **×** next to it, or click **Clear** to start again.
3. Click **Upload N files**. The blue bar shows the upload progress.
4. When the upload finishes, processing starts by itself. Follow it on the **Documents** page.

**What you can upload:**
- PDF, digital or scanned;
- JPG, PNG and TIFF images (TIFF can have several pages);
- Excel (XLSX, XLSM, XLS);
- CSV, TSV and TXT.

Empty files and other file types are refused straight away, with the reason.

**Limits:** the box shows them.

| | Number of files | Size of each file | Pages per PDF |
|---|---|---|---|
| On your own computer | 50 per upload | 200 MB | 3,000 |
| Live demo | 20 per upload | 25 MB | 60 |

The live demo uses smaller limits because it runs on a small free server.

---

## 5. Documents: follow the processing

**Where:** **Documents** in the menu.

![The Documents page: every file with its status](images/documents.png)

- **Tabs** along the top filter the list: **All**, **In progress**, **Needs review**, **Completed**, **Failed**.
- **Filter by file name** and **All types** narrow it further.
- **Columns:**
  - **Pages**: pages in the file.
  - **Records**: invoices or ledger rows found.
  - **Issues**: problems found.
  - **Time**: how long processing took.
  - **Uploaded**: when. The document's own page also says by whom.
- The list updates by itself while files are processing.
- A **Failed** file shows its reason in red, for example *"The PDF is password protected."*
- **Click a file name** to open it ([section 6](#6-review-a-record)). While a file is processing, its page shows
  the step it is on.

**How long it takes:**
- A digital PDF or a spreadsheet takes less than a second to a few seconds.
- A scan or photo takes longer, because the text has to be read from the image. On the live demo that is about
  5 to 20 seconds per page.

---

## 6. Review a record

**Where:** click a file on the **Documents** page. Or open **Review queue** and click **Start reviewing**, or click
any row there.

![The review screen: the page on the left, the extracted values on the right](images/review.png)

The screen has five parts.

**① Top of the page**
- The file name, its status, size and page count, who uploaded it, and how long processing took.
- **JSON** shows the full result as data.
- **Original** downloads the uploaded file.
- **Reprocess** runs the file through all the steps again.
- **Delete document** is for admins only.

**② Tabs**
- **Review**: the screen in the picture.
- **Extracted text**: the raw text Verity read from each page.
- **History**: every processing step and every change, with who made it and when.

**③ Left: the document itself**
- Yellow boxes mark where each value was found.
- Click **page 1** (the link next to a field) to jump to its box. Use the arrows to change page and the
  **–** / **+** buttons to zoom.
- For a spreadsheet you see the sheet itself, with the cell highlighted (for example `Q2 2025!A8`).

**④ Right: the extracted record**
- **Header**: the invoice number, the supplier and the **Overall confidence**.
- **Issues box**: what is wrong, in plain words. For example: *"Subtotal 1344.66 + tax 80.68 = 1425.34, but the
  total is 1450.34."* Many issues come with a one-click fix: **Set total to 1,425.34** changes the value for you,
  and **Show total** highlights it on the page.
- **Fields**: each value has four things next to it:
  - a **confidence bar**: green is high, amber is medium, red is low;
  - where it came from: **Layout parser**, **Spreadsheet cell**, or the AI;
  - a link to its place on the page;
  - the quote from the document that it was read from.
- **Required fields** are marked *****. **Not found** means the document does not contain that value.
- **Line items**: you can edit this table and use **Add line**. Below it you see the sum of the lines next to the
  subtotal.

**⑤ Bottom bar**
- **Comment for the audit trail**: optional. It is saved with your action.
- **Save** (or **Ctrl+S**) stores your corrections. Verity then runs all the checks again, including against other
  documents, and the issues update. Each save makes a new version, which is listed under **History**.
- **Approve**: the record is correct. It leaves the review queue.
- **Reject**: it is not a valid invoice, for example a duplicate or a letter. It leaves the queue and is ignored by
  later duplicate checks.
- **Reopen**: an approved or rejected record is locked. Click Reopen to edit it again.

> Two people cannot overwrite each other. If someone else saved the same record while you were editing, Verity
> refuses your save with *"This record was changed by someone else since you opened it. Reload to see the latest
> values."*, so no change is lost.

---

## 7. Review queue

**Where:** **Review queue** in the menu. The number next to it is how many records are waiting.

![The Review queue: records that need a person, with the reasons](images/review-queue.png)

- Every record that Verity could not verify on its own is listed here: arithmetic errors, missing fields,
  duplicates, disagreements with other documents and uncertain reads.
- The **Reasons** column says why, and **Confidence** shows how sure the reading was.
- **Filters** along the top:
  - a text box for invoice number, supplier or customer;
  - **Invoices & ledger rows**: which kind of record;
  - **Any issue**: one kind of problem;
  - **CUR**: one currency;
  - the sort order.
- **Export CSV** downloads the list.
- **Start reviewing** opens the first record. Fix it, then **Approve** or **Reject**, and it leaves the queue.

---

## 8. Search

**Where:** **Search** in the menu, or type in the search box at the top of any page.

![Search: "invoices over 1000 that need review"](images/search.png)

- **Type the way you would speak.** For example:
  - `Fernandez`
  - `INV77920`
  - `invoices over 1000 that need review`
  - `over 5000 EUR last month`
- **Filters from plain language.** Verity turns parts of your sentence into filters and shows them as small chips,
  such as *Total ≥ 1,000.00* and *Status needs review*.
- **Three ways to match:**
  - **Keyword**: the exact words.
  - **Semantic**: the meaning, so a record can match even when your exact words are not in it.
  - **Hybrid** (the default): both together.
- **Click a result** to open it.

On the live demo, matching by meaning uses a simpler method that fits the small server, so **Semantic** results are
weaker there than on your own computer.

---

## 9. Cross-verify invoices against a ledger

A *ledger* (or register) is a spreadsheet that lists invoices, for example an accounts-payable register. Verity can
check that it agrees with the invoices themselves.

**Automatically.** Upload a ledger, such as `116_ap_ledger.xlsx` from the samples. Verity reads every row and matches
it with the invoices it already has. When the amounts disagree, both sides get **Cross doc mismatch**, with a fix
such as **Set total to 1,295.32**.

![A ledger row that disagrees with its invoice](images/ledger-crosscheck.png)

**On demand.** Open **Cross-verify** in the menu, then **New cross-verification**:

1. Pick documents for the **left side**, for example the invoices.
2. Pick documents for the **right side**, for example the ledger.
3. Click **Compare N vs M documents**. Records are matched by invoice number (exactly first, then allowing for small
   OCR misreads), then by supplier, date and amount.

![Cross-verification result: matched, mismatched and unmatched rows](images/reconciliation.png)

**Reading the result:**
- **Matched**: both sides agree.
- **Mismatched**: found on both sides, but the values differ. The **Differences** column says how.
- **Only on left** / **Only on right**: no counterpart on the other side.
- **Amount in dispute**: the sum of the differences, per currency.
- **Export CSV** downloads the result. Earlier runs are listed under **Previous comparisons**.

---

## 10. Records

**Where:** **Records** in the menu.

One table of every invoice and ledger row found in all your documents. Filter it, sort it, open any row, or export
it to CSV.

---

## 11. Dashboard

**Where:** **Dashboard** in the menu (the first page after signing in).

The dashboard is a report on everything Verity has processed, laid out like a business-intelligence report page:
figure cards on top, charts below, each chart in its own tile.

![The dashboard report](images/dashboard.png)

**Filters.** The bar at the top scopes every number and chart on the page at once:
- **Uploaded**: the last 7, 30 or 90 days, the last 12 months, or all time;
- **File type**: PDFs, images or spreadsheets (Excel and CSV), or all.

The filters are kept in the address, so a filtered view can be bookmarked or shared. **Reset** clears them. You can
also click a file type in the chart legend to filter by it. **Live queue** at the top right always shows the job
queue as it is right now, whatever the filters.

| Card | What it means |
|---|---|
| **Documents** | Files uploaded, with pages and pages read with OCR. The line shows uploads over the period. |
| **Records extracted** | Invoices and ledger rows found in those files. |
| **Straight-through** | The share of records that passed every check with no person involved. |
| **Awaiting review** | Records in the review queue, plus how many were approved and rejected. |
| **Success rate** | The share of files that could be read; failed files are counted below it. |
| **Time per document** | Median processing time, with the slowest 5% (p95). |

With a date filter, **Documents** and **Records extracted** also compare with the period before
(for example "+12 vs previous 30 days").

| Chart | What it shows |
|---|---|
| **Documents uploaded, by file type** | Uploads per day (per week or month for longer periods), split into PDFs, images and spreadsheets. |
| **Outcomes** | How documents ended (completed, needs review, failed, in progress) and how records ended (valid, approved, needs review, rejected). |
| **Most frequent validation issues** | Which problems were found, and on how many records. |
| **Extraction confidence** | How sure the extractor was, in five bands from under 50% to 95% and over. |
| **Processing time** | Median, slowest 5%, average per document and per page, and how much needed OCR. |
| **Top suppliers** | The suppliers with the most invoices, with their total when it is in one currency. |
| **Invoice value by currency** | Totals per currency. Amounts in different currencies are never added together. |
| **Pipeline health** | Jobs queued, running, succeeded and failed, and the latest failed files. |
| **Latest documents** | The newest uploads within the filters. |

**Clicking through.** An issue, a supplier, a currency or a state under **Outcomes** opens the matching documents
or records, with the same filters. So do the **Documents**, **Records extracted**, **Awaiting review** and **Success
rate** cards. The list shows them as chips above the results (for example
"Uploaded: last 30 days"); click the **×** on a chip to remove it.

Point at a bar or a block to see its exact numbers. Each chart's **Table** button shows the same numbers as a table.
Colours stay the same everywhere: PDFs are always indigo, images coral and spreadsheets sky blue, and states always
come with an icon and a word, so nothing depends on colour alone.

---

## 12. Jobs

**Where:** **Jobs** in the menu.

Every upload creates a *job*: one piece of background work. This page lists each job with its document and status.
It also shows how many **Attempts** it took, the **Run time**, and the **Last error**.

- **Temporary failures** are retried by themselves, with a longer wait each time.
- **Reprocess failed documents** puts the failed ones back in the queue, for example after a setting was fixed.

---

## 13. Users and roles

**Where:** **Users** in the menu. Admins only.

| Role | Can do |
|---|---|
| **Viewer** | Look at everything; change nothing. |
| **Reviewer** | Everything a viewer can do, plus: upload, correct, approve, reject, reprocess and cross-verify. |
| **Admin** | Everything, plus managing users and deleting documents. |

To add someone, fill in **Add a user**: email, full name, role, and a first password of at least 10 characters.

---

## 14. What the labels mean

The colour shows how serious an issue is:
- **red ⊗** is an error: something is wrong;
- **amber ⚠** is a warning: worth checking;
- **blue ⓘ** is information: no action needed.

A record with an error or a warning goes to the Review queue.

**Issues on a record**

| Label | What it means | What to do |
|---|---|---|
| **Total mismatch** | Subtotal + tax does not equal the total. | Compare with the page. If the total is the mistake, click **Set total to …**. |
| **Subtotal mismatch** | The line items do not add up to the subtotal. | Check the line items for a misread or a missing line. |
| **Line item math** | Quantity × unit price does not equal the line amount. | Correct the line. |
| **Missing required field** | The invoice number, date, supplier or total was not found. | Type it in if it is on the page. If it is not, reject the record or ask the supplier. |
| **Missing field** | Another expected value is missing, for example the currency. | Add it if you know it. |
| **Invalid amount** | An amount is negative, zero or far too large. | Check the amount on the page. |
| **Tax rate unusual** | The tax works out to an unusual rate. | Check the tax amount. |
| **Future date** / **Old date** | The invoice date is in the future, or unusually old. | Check the date. |
| **Due before issue** | The due date comes before the invoice date. | Check both dates. |
| **Ambiguous date** | Day and month could be swapped (03/04: 3 April or 4 March?). | Confirm the date. |
| **Unknown currency** | The currency code is not a real one. | Correct the currency. |
| **Currency inferred** | The currency was not printed, so Verity worked it out from other clues. | Confirm the currency. |
| **Low confidence** | A key value was hard to read. | Compare it with the page. |
| **OCR low quality** | The scan is poor, so values may be misread. | Check the values against the image. |
| **OCR corrected** | A misread number on a scan was repaired using the arithmetic. | Confirm the corrected value. |
| **Duplicate invoice** | An invoice with the same supplier and number was already received, or this file is an exact copy of an earlier one. Paying it again would be a double payment. | Usually **Reject**. |
| **Possible duplicate** | Another invoice looks very similar. | Compare the two. |
| **Duplicate file** | The same file was uploaded before. | Usually reject. |
| **Cross doc mismatch** | A related record in another document disagrees, for example the ledger shows a different total. | Find out which side is right and correct it. |
| **Partial document** | Some pages could not be read. | Check the missing pages, or upload a better copy. |
| **No line items** | No line items were found. | Information only. |
| **No invoice found** | The file is not an invoice, for example a letter or a report. Nothing is invented. | **Reject** it. |
| **Total rounded** | The total is subtotal + tax rounded to a whole amount. | Information only. |

When Claude (the AI) is switched on, three more labels can appear:
- **Ungrounded value**: the AI proposed a value that is not printed in the document, so it was dropped.
- **Extractor disagreement**: the AI and the layout parser read different values.
- **AI unavailable**: the AI could not be reached, so only the layout parser was used.

**Why a file failed** (shown in red on the Documents page)

| Reason | What to do |
|---|---|
| The PDF is password protected | Remove the password and upload it again. |
| The PDF is damaged (truncated or corrupted) | Get a fresh copy of the file. |
| The file is too large, or has too many pages | Split it, or use a local installation with higher limits. |
| No readable content | The file holds no text or image that can be read. |
| Processing stopped unexpectedly | Click **Reprocess** on the document. |

---

## 15. A 5-minute tour

Use the files in [`samples/`](../samples/README.md).

1. **Upload** the whole `samples` folder. On the live demo, upload it in two parts, because of the 20-file limit.
2. Open **Documents** and watch the statuses change. After a minute or two you should see:
   - 10 **Completed**;
   - 11 **Needs review**;
   - 2 **Failed**: the password-protected and the damaged PDF. They fail on purpose, to show how errors are handled.
3. Open `100_classic_wrong_total.pdf`. The total is 25.00 too high. Click **Set total to 1,425.34**, then
   **Approve**.
4. Open **Review queue** and click `113_modern_rescan.pdf`: it is flagged **Duplicate invoice**. It is a scan of
   `009_modern_digital.pdf`, which was received already.
5. In **Search**, type `invoices over 1000 that need review` and see the filters appear as chips.
6. Open `116_ap_ledger.xlsx`. Two of its rows disagree with the invoices `016` and `023`, so both sides show
   **Cross doc mismatch**. Or run the comparison yourself on the **Cross-verify** page.
7. Finish on the **Dashboard** for the overall numbers, and try its filters: **PDFs** or **Last 7 days**.

---

## 16. Common questions

**The page says "Starting the server…".**
The live demo sleeps after 15 minutes without visitors. Wait up to a minute.

**My documents disappeared.**
The live demo keeps nothing between restarts, and it restarts after sleeping or after an update. Upload the files
again.

**"PDF has 84 pages; the limit is 60."**
That is the live demo's limit. Split the PDF, or run Verity on your own computer, where the limit is 3,000 pages.

**A value is wrong.**
Correct it on the review screen and click **Save**. The checks run again, and **History** keeps the old value, your
name and the time.

**The file is not an invoice**, for example a letter, a report or a timetable.
It goes to review as **No invoice found**. **Reject** it.

**"Too many requests".**
Wait a minute. Sign-ins and uploads are rate-limited to protect the server.

**"Cross-site request rejected".**
The site was opened from an address the server does not trust. Use the normal address. Admins can add an address
with the `CORS_ORIGINS` setting.

**I was signed out.**
A sign-in lasts 8 hours. Sign in again.

---

## 17. Behind the scenes

Where each part runs, and what it does:

```mermaid
flowchart LR
    B([Your browser]) --> W[Web app<br/>Next.js]
    W -->|/api/v1| A[API<br/>FastAPI]
    A --> DB[(Database<br/>records, text, job queue)]
    A --> FS[(Uploaded files)]
    K[Worker<br/>OCR, extraction,<br/>checks, indexing] --> DB
    K --> FS
```

- **Web app**: the screens you click. It passes every request on to the API, so the browser only ever talks to
  one address. On the live demo it runs on Vercel.
- **API**: checks who you are and what you may do, saves uploads, and answers questions about documents, records
  and searches.
- **Job queue**: kept in the database. Each upload adds a job, and the worker picks jobs up one by one.
- **Worker**: does the steps from [section 1](#1-the-big-picture). On the live demo the API and the worker share
  one small server on Render. With Docker Compose they run separately, and you can add more workers.
- **Database**: holds the documents, the text of every page, the records, issues, corrections and history. It is
  SQLite on one computer and PostgreSQL with Docker.

For the technical details, see [ARCHITECTURE.md](ARCHITECTURE.md). For the database tables, see
[DATABASE.md](DATABASE.md).
