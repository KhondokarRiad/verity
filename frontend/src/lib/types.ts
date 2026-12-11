export type Role = "viewer" | "reviewer" | "admin";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active?: boolean;
}

export interface PageOf<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export type DocumentStatus = "queued" | "processing" | "completed" | "needs_review" | "failed";
export type RecordStatus = "valid" | "needs_review" | "approved" | "rejected";
export type Severity = "error" | "warning" | "info";

export interface DocumentItem {
  id: string;
  filename: string;
  file_type: "pdf" | "image" | "xlsx" | "xls" | "csv";
  mime_type: string;
  size_bytes: number;
  sha256: string;
  status: DocumentStatus;
  stage: string;
  progress: number;
  page_count: number | null;
  pages_processed: number;
  ocr_page_count: number;
  avg_ocr_confidence: number | null;
  invoice_count: number;
  issue_count: number;
  error_code: string | null;
  error_message: string | null;
  extraction_mode: string | null;
  processing_ms: number | null;
  duplicate_of_id: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface Issue {
  id: number;
  code: string;
  severity: Severity;
  field: string | null;
  message: string;
  expected: string | null;
  actual: string | null;
}

export interface DocumentDetail extends DocumentItem {
  meta: Record<string, unknown>;
  uploaded_by_email: string | null;
  document_issues: Issue[];
}

export interface DocumentStatusItem {
  id: string;
  status: DocumentStatus;
  stage: string;
  progress: number;
  page_count: number | null;
  pages_processed: number;
  invoice_count: number;
  issue_count: number;
  error_code: string | null;
  error_message: string | null;
  updated_at: string;
}

export interface UploadRejected {
  filename: string;
  code: string;
  message: string;
}

export interface UploadResult {
  documents: DocumentItem[];
  rejected: UploadRejected[];
}

export interface PageInfo {
  page_number: number;
  source: "text" | "ocr" | "sheet" | "failed";
  label: string | null;
  width: number | null;
  height: number | null;
  ocr_confidence: number | null;
  word_count: number;
  duration_ms: number | null;
  error: string | null;
  meta: Record<string, unknown>;
  text: string | null;
}

export interface ProcessingEvent {
  id: number;
  stage: string;
  level: "info" | "warning" | "error";
  message: string;
  duration_ms: number | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface Job {
  id: string;
  kind: string;
  document_id: string | null;
  status: "queued" | "running" | "succeeded" | "failed";
  priority: number;
  attempts: number;
  max_attempts: number;
  run_after: string;
  locked_by: string | null;
  heartbeat_at: string | null;
  last_error: string | null;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  filename: string | null;
}

export interface Correction {
  id: number;
  invoice_id: string | null;
  user_email: string | null;
  action: string;
  field: string | null;
  old_value: unknown;
  new_value: unknown;
  comment: string | null;
  created_at: string;
}

export interface History {
  events: ProcessingEvent[];
  jobs: Job[];
  corrections: Correction[];
}

export interface Evidence {
  page?: number;
  bbox?: [number, number, number, number];
  text?: string;
  cell?: string;
  source?: string;
}

export interface FieldMeta {
  value: string | null;
  confidence: number;
  source: "heuristic" | "llm" | "ensemble" | "ledger" | "manual" | string;
  evidence?: Evidence | null;
  raw?: string | null;
  notes?: string[];
  grounding?: "exact" | "fuzzy" | "inferred" | "none" | null;
  edited_by?: string;
  edited_at?: string;
  previous?: FieldMeta | null;
}

export interface LineItem {
  id: number;
  position: number;
  description: string;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
  confidence: number;
  evidence: Evidence | null;
}

export interface RecordSummary {
  id: string;
  document_id: string;
  filename: string | null;
  sequence: number;
  record_type: "invoice" | "ledger_entry";
  source_ref: string | null;
  page_start: number | null;
  page_end: number | null;
  invoice_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  supplier_name: string | null;
  customer_name: string | null;
  subtotal: string | null;
  tax: string | null;
  total: string | null;
  currency: string | null;
  confidence: number;
  extraction_method: string;
  status: RecordStatus;
  review_reasons: string[];
  duplicate_of_id: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface CrossCheck {
  invoice_id: string;
  document_id: string;
  where: string;
  record_type: string;
  status: "match" | "mismatch";
  fields: string[];
  differences?: { field: string; this: unknown; other: unknown; note?: string | null }[];
}

export interface RecordDetail extends RecordSummary {
  fields: Record<string, FieldMeta>;
  extraction_flags: { code: string; severity?: string; message?: string; field?: string }[];
  extraction_meta: { warnings?: string[]; document_type?: string; crosscheck?: CrossCheck[] } & Record<string, unknown>;
  line_items: LineItem[];
  issues: Issue[];
  reviewed_by: string | null;
  reviewed_at: string | null;
}

export interface SearchHit {
  kind: "invoice" | "document";
  invoice_id: string | null;
  document_id: string;
  filename: string;
  title: string;
  subtitle: string | null;
  snippet: string | null;
  page: number | null;
  score: number;
  matched_by: string[];
  invoice: RecordSummary | null;
}

export interface SearchResult {
  query: string;
  mode: string;
  parsed: { text: string; filters: Record<string, unknown>; chips: string[] };
  results: SearchHit[];
  total: number;
  took_ms: number;
}

export interface RecSide {
  invoice_id: string;
  document_id: string;
  filename: string;
  record_type: string;
  source_ref: string | null;
  page: number | null;
  invoice_number: string | null;
  invoice_date: string | null;
  supplier_name: string | null;
  total: string | null;
  currency: string | null;
}

export interface RecDifference {
  field: string;
  left: unknown;
  right: unknown;
  status: "match" | "mismatch" | "missing" | string;
  note?: string | null;
}

export interface RecRow {
  status: "matched" | "mismatched" | "missing_in_right" | "missing_in_left";
  match_method: string | null;
  left: RecSide | null;
  right: RecSide | null;
  differences: RecDifference[];
  mismatched_fields: string[];
}

export interface Reconciliation {
  id: string;
  name: string;
  status: string;
  left_document_ids: string[];
  right_document_ids: string[];
  summary: {
    left_records: number;
    right_records: number;
    matched: number;
    mismatched: number;
    missing_in_right: number;
    missing_in_left: number;
    left_total?: string | null;
    right_total?: string | null;
    total_difference?: string | null;
    currency?: string | null;
    totals_by_currency?: Record<string, { left: string; right: string; difference: string }>;
    disputed_by_currency?: Record<string, string>;
    mismatches_by_field?: Record<string, number>;
    match_rate: number;
    left_documents?: { id: string; filename: string; file_type: string }[];
    right_documents?: { id: string; filename: string; file_type: string }[];
  };
  results: RecRow[] | null;
  created_at: string;
}

export type FileKindKey = "pdf" | "image" | "spreadsheet";

export interface StatsPoint {
  start: string;
  documents: number;
  pages: number;
  records: number;
  by_kind: Record<FileKindKey, number>;
}

export interface Stats {
  /* Present from API 1.1 on; an older API answers without them (and ignores the filters). */
  scope?: { days: number | null; kind: FileKindKey | null; since: string | null };
  series?: { bucket: "day" | "week" | "month"; points: StatsPoint[] };
  previous?: { days: number; documents: number; records: number } | null;
  suppliers?: { name: string; count: number; currency: string | null; total: string | null }[];
  documents: {
    total: number;
    by_status: Partial<Record<DocumentStatus, number>>;
    by_type: Record<string, number>;
    by_kind?: Record<FileKindKey, number>;
    pages: number;
    ocr_pages: number;
    success_rate: number | null;
    failure_rate: number | null;
  };
  records: {
    total: number;
    by_status: Partial<Record<RecordStatus, number>>;
    by_type: Record<string, number>;
    straight_through_rate: number | null;
    by_confidence?: { label: string; min: number; max: number; count: number }[];
  };
  issues: { code: string; severity: Severity; count: number; description: string }[];
  processing: {
    documents_measured: number;
    avg_ms: number | null;
    p50_ms: number | null;
    p95_ms: number | null;
    avg_ms_per_page: number | null;
    by_day: { day: string; documents: number; pages: number }[];
  };
  amounts: { currency: string; count: number; total: string | null }[];
  queue: { by_status: Record<string, number>; oldest_queued_s: number | null };
  recent_failures: { id: string; filename: string; error_code: string | null; error_message: string | null; at: string | null }[];
}

export interface Meta {
  version: string;
  extraction_mode: string;
  llm: { enabled: boolean; model: string | null; server_side_refusal_fallback: boolean | null };
  search: { provider: string; model?: string };
  limits: { max_upload_mb: number; max_files_per_upload: number; max_pdf_pages: number; extensions: string[] };
  issue_catalog: { code: string; description: string; severity: Severity | null }[];
}
