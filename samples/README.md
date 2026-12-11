# Sample documents

Synthetic documents from the evaluation dataset (`eval/generate_dataset.py`, seed 7); companies and numbers are
invented. Drag the whole folder onto the **Upload** page to see every feature at once, or pick by scenario:

| Scenario | Files | What to look for |
|---|---|---|
| Digital invoices, different layouts and locales | `003_classic_digital.pdf`, `007_modern_digital.pdf`, `011_european_digital.pdf` (German, `1.234,56` amounts), `026_india_gst_digital.pdf` (CGST/SGST, lakh grouping) | Values with evidence boxes on the page, straight-through *valid* status |
| Scans, photos, faxes (OCR) | `047_modern_scan_clean.pdf`, `057_classic_scan_noisy.pdf`, `064_classic_photo.jpg`, `078_classic_fax.tif` | OCR confidence per page, confidence per field, lower-quality inputs sent to review with reasons |
| Spreadsheets | `084_invoice.xlsx`, `090_invoice.xls` (Excel 97), `094_line_export.csv` (`;`-separated, decimal comma, several invoices) | Cell references as evidence (`Invoice!B7`), one record per invoice in the CSV |
| Several invoices in one PDF | `097_batch_3_invoices.pdf` | Three records with their page ranges |
| Arithmetic error | `100_classic_wrong_total.pdf` | `TOTAL_MISMATCH` with the expected value and a one-click "Set total to …" fix |
| Duplicate | `009_modern_digital.pdf`, then `113_modern_rescan.pdf` (the same invoice, scanned) | `DUPLICATE_INVOICE` on the second upload, linked to the first |
| **PDF vs Excel cross-verification** | `116_ap_ledger.xlsx` (accounts-payable register, 2 sheets) with `003`, `007`, `016`, `022`, `023`, `024` | Ledger rows matched to the PDF invoices automatically; rows for `016` and `023` disagree on the total (`CROSS_DOC_MISMATCH` on both sides). Or open **Cross-verify**, put the PDFs on the left and the ledger on the right. |
| Failures handled gracefully | `119_truncated.pdf`, `120_password_protected.pdf`, `125_business_letter.pdf` | `CORRUPTED_FILE`, `ENCRYPTED_FILE` with an explanation; the letter is read but no invoice is invented: it goes to review with `NO_INVOICE_FOUND` |

The ledger also lists invoices that are not in this folder; they show up as unmatched rows, which is what a real
register looks like.
