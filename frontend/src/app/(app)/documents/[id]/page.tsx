"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Braces, ChevronRight, Download, FileWarning, RotateCcw, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { type Box, PageViewer, SheetViewer } from "@/components/page-viewer";
import { HEADER_FIELDS, RecordEditor } from "@/components/record-editor";
import { useToast } from "@/components/toast";
import {
  Badge,
  Button,
  Card,
  cx,
  DocStatusBadge,
  EmptyState,
  ErrorNote,
  Loading,
  PageHeader,
  ProgressBar,
  RecordStatusBadge,
  SeverityIcon,
  Tabs,
} from "@/components/ui";
import { api, API_BASE } from "@/lib/api";
import { ago, bytes, dateTime, duration, fieldLabel, fileKind, humanize, money } from "@/lib/format";
import { canEdit, useMe } from "@/lib/hooks";
import type { DocumentDetail, History, PageInfo, RecordDetail } from "@/lib/types";

const FAILURE_HELP: Record<string, string> = {
  CORRUPTED_FILE: "The file is damaged or truncated. Export it again from the source system and re-upload it.",
  ENCRYPTED_FILE: "The PDF is password-protected. Remove the password (or print to PDF) and upload it again.",
  NO_READABLE_CONTENT: "No text could be read. For scans, make sure the image is sharp and at least 200 DPI.",
  EMPTY_FILE: "The file is empty.",
  UNSUPPORTED_FILE_TYPE: "This file type is not supported.",
  FILE_TOO_LARGE: "The file exceeds the configured size or page limit.",
  WORKER_LOST: "The processing worker stopped responding. Reprocess the document to try again.",
  INTERNAL_ERROR: "Processing stopped unexpectedly (the error was logged). Reprocess to try again.",
};

const STAGE_LABEL: Record<string, string> = {
  queued: "Waiting in queue",
  reading: "Reading pages",
  extracting: "Extracting fields",
  validating: "Validating and cross-checking",
  indexing: "Indexing for search",
  finishing: "Finishing",
  retry_scheduled: "Temporary error — retry scheduled",
};

function DocumentInner() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const toast = useToast();
  const { data: me } = useMe();
  const [tab, setTab] = useState<"review" | "text" | "history">("review");
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const doc = useQuery({
    queryKey: ["document", id],
    queryFn: () => api<DocumentDetail>(`/documents/${id}`),
    refetchInterval: (q) => (q.state.data && ["queued", "processing"].includes(q.state.data.status) ? 1000 : false),
  });
  const active = doc.data && ["queued", "processing"].includes(doc.data.status);
  const records = useQuery({
    queryKey: ["document-records", id, doc.data?.status],
    queryFn: () => api<RecordDetail[]>(`/documents/${id}/invoices`),
    enabled: !!doc.data && !active,
  });
  const pages = useQuery({
    queryKey: ["pages", id, doc.data?.status],
    queryFn: () => api<PageInfo[]>(`/documents/${id}/pages`),
    enabled: !!doc.data && !active,
  });

  const recordId = params.get("record");
  const list = useMemo(() => records.data ?? [], [records.data]);
  const selectedId = recordId && list.some((r) => r.id === recordId) ? recordId : (list.find((r) => r.status === "needs_review") ?? list[0])?.id;
  const selected = useQuery({
    queryKey: ["record", selectedId],
    queryFn: () => api<RecordDetail>(`/invoices/${selectedId}`),
    enabled: !!selectedId,
    initialData: () => list.find((r) => r.id === selectedId),
  });
  const rec = selected.data;

  const isSheet = doc.data && ["xlsx", "xls", "csv"].includes(doc.data.file_type);
  const boxes: Box[] = useMemo(() => {
    if (!rec) return [];
    const out: Box[] = [];
    for (const f of HEADER_FIELDS) {
      const ev = rec.fields[f]?.evidence;
      if (ev?.bbox && ev.page) out.push({ key: f, page: ev.page, bbox: ev.bbox, label: fieldLabel(f), active: activeKey === f });
    }
    [...rec.line_items]
      .sort((a, b) => a.position - b.position)
      .forEach((li, i) => {
        if (li.evidence?.bbox && li.evidence.page)
          out.push({ key: `line-${i}`, page: li.evidence.page, bbox: li.evidence.bbox, label: `Line ${i + 1}`, active: activeKey === `line-${i}` });
      });
    return out;
  }, [rec, activeKey]);
  const cells = useMemo(() => {
    if (!rec) return [];
    return HEADER_FIELDS.filter((f) => rec.fields[f]?.evidence?.cell).map((f) => ({
      key: f,
      ref: rec.fields[f].evidence!.cell!,
      label: fieldLabel(f),
      active: activeKey === f,
    }));
  }, [rec, activeKey]);

  // follow the record / active field to the right page
  useEffect(() => {
    if (!rec) return;
    const b = boxes.find((x) => x.key === activeKey);
    const evPage = activeKey ? rec.fields[activeKey]?.evidence?.page : undefined;
    if (b) setPage(b.page);
    else if (evPage) setPage(evPage);
  }, [activeKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setActiveKey(null);
    if (rec) setPage(rec.page_start ?? rec.fields.total?.evidence?.page ?? 1);
  }, [rec?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const selectRecord = (rid: string) => {
    const next = new URLSearchParams(params.toString());
    next.set("record", rid);
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  };

  const reprocess = useMutation({
    mutationFn: () => api(`/documents/${id}/reprocess`, { method: "POST" }),
    onSuccess: () => {
      toast({ tone: "good", title: "Reprocessing started" });
      qc.invalidateQueries({ queryKey: ["document", id] });
    },
    onError: (e) => toast({ tone: "bad", title: "Could not reprocess", body: (e as Error).message }),
  });
  const remove = useMutation({
    mutationFn: () => api(`/documents/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast({ tone: "good", title: "Document deleted" });
      qc.invalidateQueries({ queryKey: ["documents"] });
      router.replace("/documents");
    },
    onError: (e) => toast({ tone: "bad", title: "Could not delete", body: (e as Error).message }),
  });

  if (doc.isLoading) return <Loading />;
  if (doc.error) return <ErrorNote error={doc.error} />;
  const d = doc.data!;
  const nextReview = list.find((r) => r.status === "needs_review" && r.id !== selectedId);

  return (
    <div>
      <PageHeader
        back={{ href: "/documents", label: "Documents" }}
        title={d.filename}
        subtitle={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <DocStatusBadge status={d.status} stage={d.stage} />
            <span>
              {fileKind(d.file_type)} · {bytes(d.size_bytes)}
              {d.page_count ? ` · ${d.page_count} ${isSheet ? "sheet" : "page"}${d.page_count === 1 ? "" : "s"}` : ""}
              {d.ocr_page_count > 0 && ` · OCR on ${d.ocr_page_count}${d.avg_ocr_confidence ? ` (avg ${Math.round(d.avg_ocr_confidence)}%)` : ""}`}
            </span>
            <span>
              Uploaded {ago(d.created_at)}
              {d.uploaded_by_email ? ` by ${d.uploaded_by_email}` : ""}
            </span>
            {d.processing_ms !== null && <span>Processed in {duration(d.processing_ms)}</span>}
          </span>
        }
        actions={
          <>
            <a href={`${API_BASE}/documents/${id}/results`} target="_blank" rel="noreferrer" className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line-strong/70 bg-surface px-3 text-sm shadow-sm hover:bg-surface-2">
              <Braces className="size-4" aria-hidden /> JSON
            </a>
            <a href={`${API_BASE}/documents/${id}/file`} className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line-strong/70 bg-surface px-3 text-sm shadow-sm hover:bg-surface-2">
              <Download className="size-4" aria-hidden /> Original
            </a>
            {canEdit(me) && !active && (
              <Button
                onClick={() => {
                  if (d.status === "failed" || window.confirm("Reprocess this document? Extracted values are re-created from the file; manual corrections stay in the audit trail but are not re-applied.")) reprocess.mutate();
                }}
                loading={reprocess.isPending}
                icon={<RotateCcw className="size-4" />}
              >
                Reprocess
              </Button>
            )}
            {me?.role === "admin" && (
              <Button
                variant="danger"
                onClick={() => window.confirm(`Delete “${d.filename}” and all its extracted data? This cannot be undone.`) && remove.mutate()}
                loading={remove.isPending}
                icon={<Trash2 className="size-4" />}
                aria-label="Delete document"
              />
            )}
          </>
        }
      />

      {active && (
        <Card className="mb-4 p-4">
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="font-medium">{STAGE_LABEL[d.stage] ?? humanize(d.stage)}</span>
            <span className="tnum text-ink-2">
              {d.page_count ? `page ${Math.min(d.pages_processed, d.page_count)} of ${d.page_count} · ` : ""}
              {Math.round(d.progress * 100)}%
            </span>
          </div>
          <ProgressBar value={d.progress} label="Processing progress" />
          {d.stage === "retry_scheduled" && d.error_message && <p className="mt-2 text-xs text-ink-2">Last error: {d.error_message}</p>}
        </Card>
      )}

      {d.status === "failed" && (
        <div role="alert" className="mb-4 flex items-start gap-3 rounded-lg border border-bad/30 bg-bad-soft p-4">
          <FileWarning className="mt-0.5 size-5 shrink-0 text-bad" aria-hidden />
          <div className="text-sm">
            <div className="font-medium">Processing failed: {humanize(d.error_code)}</div>
            <div className="mt-0.5 text-ink-2">{d.error_message}</div>
            {d.error_code && FAILURE_HELP[d.error_code] && <div className="mt-1 text-ink">{FAILURE_HELP[d.error_code]}</div>}
          </div>
        </div>
      )}

      {d.document_issues.length > 0 && (
        <div className="mb-4 space-y-1.5">
          {d.document_issues.map((i) => (
            <div key={i.id} className="flex items-start gap-2 rounded-md border border-line bg-surface px-3 py-2 text-sm">
              <SeverityIcon severity={i.severity} className="mt-0.5" />
              <span>{i.message}</span>
              {i.code === "DUPLICATE_FILE" && d.duplicate_of_id && (
                <Link href={`/documents/${d.duplicate_of_id}`} className="ml-auto shrink-0 text-xs text-accent-ink hover:underline">
                  Open original
                </Link>
              )}
            </div>
          ))}
        </div>
      )}

      {!active && d.status !== "failed" && (
        <>
          <Tabs
            value={tab}
            onChange={setTab}
            items={[
              { value: "review", label: "Review", count: list.length },
              { value: "text", label: "Extracted text" },
              { value: "history", label: "History" },
            ]}
          />
          <div className="mt-4">
            {tab === "review" &&
              (records.isLoading ? (
                <Loading />
              ) : list.length === 0 ? (
                <Card>
                  <EmptyState icon={<AlertTriangle className="size-8" aria-hidden />} title="No invoice data found">
                    The document was read, but no invoice or ledger record could be identified. Check the extracted text tab.
                  </EmptyState>
                </Card>
              ) : (
                <div className="grid gap-4 xl:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
                  <div className="xl:sticky xl:top-20 xl:h-[calc(100vh-6.5rem)]">
                    <div className="h-[70vh] xl:h-full">
                      {isSheet ? (
                        <SheetViewer documentId={id} pageCount={d.page_count ?? 1} page={page} onPage={setPage} cells={cells} pages={pages.data} />
                      ) : (
                        <PageViewer documentId={id} pageCount={d.page_count ?? 1} page={page} onPage={setPage} boxes={boxes} pages={pages.data} />
                      )}
                    </div>
                  </div>
                  <div className="min-w-0">
                    {list.length > 1 && (
                      <Card className="mb-4">
                        <div className="flex items-center justify-between border-b border-line px-3 py-2">
                          <span className="text-xs font-medium text-ink-2">
                            {list.length} records in this document · {list.filter((r) => r.status === "needs_review").length} need review
                          </span>
                          {nextReview && (
                            <button onClick={() => selectRecord(nextReview.id)} className="inline-flex items-center gap-0.5 text-xs text-accent-ink hover:underline">
                              Next to review <ChevronRight className="size-3.5" aria-hidden />
                            </button>
                          )}
                        </div>
                        <ul className="scrollbar-thin max-h-56 divide-y divide-line overflow-auto">
                          {list.map((r) => (
                            <li key={r.id}>
                              <button
                                onClick={() => selectRecord(r.id)}
                                aria-current={r.id === selectedId}
                                className={cx("flex w-full items-center gap-3 px-3 py-2 text-left text-sm hover:bg-surface-2", r.id === selectedId && "bg-accent-soft/60")}
                              >
                                <span className="w-24 shrink-0 truncate font-medium">{r.invoice_number ?? "No number"}</span>
                                <span className="min-w-0 flex-1 truncate text-ink-2">{r.supplier_name ?? "—"}</span>
                                <span className="tnum shrink-0 text-xs">{money(r.total, r.currency)}</span>
                                <RecordStatusBadge status={r.status} />
                              </button>
                            </li>
                          ))}
                        </ul>
                      </Card>
                    )}
                    {rec ? (
                      <>
                        <h2 className="mb-3 text-base font-semibold">
                          {rec.invoice_number ? `Invoice ${rec.invoice_number}` : "Record without invoice number"}
                          {rec.supplier_name && <span className="font-normal text-ink-2"> · {rec.supplier_name}</span>}
                        </h2>
                        <RecordEditor record={rec} editable={canEdit(me)} activeField={activeKey} onActivate={setActiveKey} />
                      </>
                    ) : (
                      <Loading />
                    )}
                  </div>
                </div>
              ))}
            {tab === "text" && <TextTab id={id} />}
            {tab === "history" && <HistoryTab id={id} />}
          </div>
        </>
      )}
    </div>
  );
}

function TextTab({ id }: { id: string }) {
  const q = useQuery({
    queryKey: ["text", id],
    queryFn: () => api<{ pages: { page: number; label: string | null; source: string; ocr_confidence: number | null; text: string }[] }>(`/documents/${id}/text`),
  });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  return (
    <div className="space-y-3">
      {q.data!.pages.map((p) => (
        <Card key={p.page}>
          <div className="flex items-center gap-2 border-b border-line px-4 py-2 text-xs text-ink-2">
            <span className="font-medium text-ink">{p.label ? `Sheet “${p.label}”` : `Page ${p.page}`}</span>
            <Badge tone={p.source === "ocr" ? "info" : p.source === "failed" ? "bad" : "neutral"}>
              {p.source === "ocr" ? `OCR${p.ocr_confidence ? ` ${Math.round(p.ocr_confidence)}%` : ""}` : p.source === "sheet" ? "Spreadsheet" : p.source === "failed" ? "Unreadable" : "Digital text"}
            </Badge>
          </div>
          <pre className="scrollbar-thin max-h-[32rem] overflow-auto whitespace-pre-wrap px-4 py-3 font-mono text-xs leading-relaxed text-ink">{p.text || "(no text)"}</pre>
        </Card>
      ))}
    </div>
  );
}

function HistoryTab({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["history", id], queryFn: () => api<History>(`/documents/${id}/history`) });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const h = q.data!;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <div className="border-b border-line px-4 py-2.5 text-sm font-semibold">Processing timeline</div>
        <ol className="relative px-4 py-3">
          {h.events.map((e) => (
            <li key={e.id} className="relative border-l border-line pb-3 pl-4 last:pb-0">
              <span
                className={cx(
                  "absolute -left-[5px] top-1 size-2.5 rounded-full border-2 border-surface",
                  e.level === "error" ? "bg-bad" : e.level === "warning" ? "bg-warn" : "bg-[var(--series-1)]",
                )}
                aria-hidden
              />
              <div className="flex items-baseline justify-between gap-3 text-sm">
                <span className="font-medium capitalize">{e.stage.replace(/_/g, " ")}</span>
                <span className="tnum shrink-0 text-xs text-ink-3">{dateTime(e.created_at)}</span>
              </div>
              <div className="text-xs text-ink-2">
                {e.message}
                {e.duration_ms !== null && <span className="tnum"> · {duration(e.duration_ms)}</span>}
              </div>
            </li>
          ))}
        </ol>
      </Card>
      <div className="space-y-4">
        <Card>
          <div className="border-b border-line px-4 py-2.5 text-sm font-semibold">Jobs</div>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-ink-2">
                <th className="px-4 py-1.5 font-medium">Started</th>
                <th className="px-2 py-1.5 font-medium">Status</th>
                <th className="px-2 py-1.5 text-right font-medium">Attempts</th>
                <th className="px-4 py-1.5 font-medium">Error</th>
              </tr>
            </thead>
            <tbody>
              {h.jobs.map((j) => (
                <tr key={j.id} className="border-t border-line">
                  <td className="tnum px-4 py-1.5 text-xs">{dateTime(j.started_at ?? j.created_at)}</td>
                  <td className="px-2 py-1.5 text-xs capitalize">{j.status}</td>
                  <td className="tnum px-2 py-1.5 text-right text-xs">
                    {j.attempts}/{j.max_attempts}
                  </td>
                  <td className="max-w-[14rem] truncate px-4 py-1.5 text-xs text-ink-2" title={j.last_error ?? ""}>
                    {j.error_code ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card>
          <div className="border-b border-line px-4 py-2.5 text-sm font-semibold">Corrections & reviews</div>
          {h.corrections.length === 0 ? (
            <p className="px-4 py-3 text-sm text-ink-2">No manual changes yet.</p>
          ) : (
            <ul className="divide-y divide-line">
              {h.corrections.map((c) => (
                <li key={c.id} className="px-4 py-2 text-sm">
                  <div className="flex items-baseline justify-between gap-3">
                    <span>
                      <span className="font-medium capitalize">{c.action}</span>
                      {c.field && c.field !== "status" && <span className="text-ink-2"> · {fieldLabel(c.field)}</span>}
                    </span>
                    <span className="tnum shrink-0 text-xs text-ink-3">{dateTime(c.created_at)}</span>
                  </div>
                  {c.field !== "status" && c.field !== "line_items" && (
                    <div className="text-xs text-ink-2">
                      <span className="line-through">{String(c.old_value ?? "empty")}</span> → <span className="text-ink">{String(c.new_value ?? "empty")}</span>
                    </div>
                  )}
                  <div className="text-xs text-ink-3">
                    {c.user_email}
                    {c.comment ? ` — “${c.comment}”` : ""}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}

export default function DocumentPage() {
  return (
    <Suspense fallback={<Loading />}>
      <DocumentInner />
    </Suspense>
  );
}
