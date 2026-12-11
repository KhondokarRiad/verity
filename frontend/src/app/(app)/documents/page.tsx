"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, RotateCcw, Upload } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { useToast } from "@/components/toast";
import { Button, Card, DocStatusBadge, EmptyState, ErrorNote, FilterChips, Loading, PageHeader, Pagination, ProgressBar, Select, Tabs, TextInput } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { ago, bytes, duration, fileKind, kindLabel, rangeLabel } from "@/lib/format";
import { canEdit, useMe } from "@/lib/hooks";
import type { DocumentItem, PageOf } from "@/lib/types";

const STATUS_TABS = [
  { value: "", label: "All" },
  { value: "active", label: "In progress" },
  { value: "needs_review", label: "Needs review" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
] as const;

function DocumentsInner() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const toast = useToast();
  const { data: me } = useMe();
  const status = params.get("status") ?? "";
  const type = params.get("type") ?? "";
  const kind = params.get("kind") ?? "";
  const rawDays = params.get("days") ?? "";
  const days = /^[1-9]\d{0,3}$/.test(rawDays) && Number(rawDays) <= 3650 ? Number(rawDays) : null;
  const page = Number(params.get("page") ?? 1);
  const [q, setQ] = useState(params.get("q") ?? "");

  const set = (patch: Record<string, string | number | null>) => {
    const next = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, String(v));
    }
    if (!("page" in patch)) next.delete("page");
    router.replace(`${pathname}?${next.toString()}`);
  };

  useEffect(() => {
    const t = setTimeout(() => {
      if ((params.get("q") ?? "") !== q) set({ q });
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  const query = useQuery({
    queryKey: ["documents", status, type, kind, days, params.get("q") ?? "", page],
    queryFn: () => api<PageOf<DocumentItem>>(`/documents${qs({ status, file_type: type, kind, days, q: params.get("q"), page, page_size: 25 })}`),
    refetchInterval: (qq) => (qq.state.data?.items.some((d) => d.status === "queued" || d.status === "processing") ? 2000 : 15_000),
    placeholderData: (prev) => prev,
  });

  const reprocessFailed = useMutation({
    mutationFn: () => api<{ requeued: number }>("/jobs/reprocess-failed", { method: "POST", json: {} }),
    onSuccess: (r) => {
      toast({ tone: "good", title: `Re-queued ${r.requeued} failed document${r.requeued === 1 ? "" : "s"}` });
      qc.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (e) => toast({ tone: "bad", title: "Could not re-queue", body: (e as Error).message }),
  });

  return (
    <div>
      <PageHeader
        title="Documents"
        subtitle="Every uploaded file with its processing status and results."
        actions={
          canEdit(me) && (
            <>
              {status === "failed" && (query.data?.total ?? 0) > 0 && (
                <Button onClick={() => reprocessFailed.mutate()} loading={reprocessFailed.isPending} icon={<RotateCcw className="size-4" />}>
                  Reprocess all failed
                </Button>
              )}
              <Link href="/upload" className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent px-3.5 text-sm font-medium text-white shadow-sm hover:bg-accent-hover">
                <Upload className="size-4" aria-hidden /> Upload
              </Link>
            </>
          )
        }
      />
      <Card>
        <div className="flex flex-wrap items-center gap-3 px-4 pt-3">
          <div className="min-w-0 flex-1">
            <Tabs value={status} onChange={(v) => set({ status: v })} items={STATUS_TABS.map((t) => ({ value: t.value, label: t.label }))} />
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 px-4 py-3">
          <TextInput value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by file name…" label="Filter by file name" className="w-64" />
          <Select
            label="File type"
            value={type}
            onChange={(v) => set({ type: v })}
            options={[
              { value: "", label: "All types" },
              { value: "pdf", label: "PDF" },
              { value: "image", label: "Images" },
              { value: "xlsx", label: "Excel (xlsx)" },
              { value: "xls", label: "Excel 97 (xls)" },
              { value: "csv", label: "CSV" },
            ]}
          />
          <FilterChips
            items={[
              ...(days ? [{ key: "days", label: `Uploaded: ${rangeLabel(days).toLowerCase()}`, onClear: () => set({ days: null }) }] : []),
              ...(kind ? [{ key: "kind", label: kindLabel(kind) || kind, onClear: () => set({ kind: null }) }] : []),
            ]}
            onClearAll={() => set({ days: null, kind: null })}
          />
        </div>
        {query.isLoading ? (
          <Loading />
        ) : query.error ? (
          <div className="p-4">
            <ErrorNote error={query.error} />
          </div>
        ) : query.data!.items.length === 0 ? (
          <EmptyState icon={<FileText className="size-8" aria-hidden />} title="No documents match these filters" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-y border-line bg-surface-2/60 text-left text-xs text-ink-2">
                  <th className="px-4 py-2 font-medium">Document</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 text-right font-medium">Pages</th>
                  <th className="px-3 py-2 text-right font-medium">Records</th>
                  <th className="px-3 py-2 text-right font-medium">Issues</th>
                  <th className="px-3 py-2 text-right font-medium">Time</th>
                  <th className="px-4 py-2 text-right font-medium">Uploaded</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {query.data!.items.map((d) => (
                  <tr key={d.id} className="group cursor-pointer hover:bg-surface-2/70" onClick={() => router.push(`/documents/${d.id}`)}>
                    <td className="max-w-[22rem] px-4 py-2.5">
                      <Link href={`/documents/${d.id}`} className="block truncate font-medium text-ink group-hover:underline" onClick={(e) => e.stopPropagation()}>
                        {d.filename}
                      </Link>
                      <div className="text-xs text-ink-2">
                        {fileKind(d.file_type)} · {bytes(d.size_bytes)}
                        {d.ocr_page_count > 0 && ` · OCR ${d.ocr_page_count} page${d.ocr_page_count === 1 ? "" : "s"}`}
                        {d.duplicate_of_id && " · duplicate file"}
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <DocStatusBadge status={d.status} stage={d.stage} />
                      {d.status === "processing" && <ProgressBar value={d.progress} className="mt-1.5 w-24" label="Progress" />}
                      {d.status === "failed" && d.error_code && <div className="mt-1 max-w-[16rem] truncate text-xs text-bad-ink" title={d.error_message ?? ""}>{d.error_message}</div>}
                    </td>
                    <td className="tnum px-3 py-2.5 text-right text-ink-2">{d.page_count ?? "—"}</td>
                    <td className="tnum px-3 py-2.5 text-right">{d.invoice_count}</td>
                    <td className="tnum px-3 py-2.5 text-right">{d.issue_count > 0 ? <span className="font-medium text-warn-ink">{d.issue_count}</span> : <span className="text-ink-3">0</span>}</td>
                    <td className="tnum px-3 py-2.5 text-right text-ink-2">{duration(d.processing_ms)}</td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-right text-ink-2">{ago(d.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {query.data && <Pagination page={page} pageSize={25} total={query.data.total} onPage={(p) => set({ page: p })} />}
      </Card>
    </div>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense fallback={<Loading />}>
      <DocumentsInner />
    </Suspense>
  );
}
