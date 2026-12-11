"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeftRight, FileSpreadsheet, FileText, GitCompareArrows } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { Button, Card, CardHeader, cx, EmptyState, ErrorNote, Loading, PageHeader, TextInput } from "@/components/ui";
import { api } from "@/lib/api";
import { ago, fileKind, pct } from "@/lib/format";
import { canEdit, useMe } from "@/lib/hooks";
import type { DocumentItem, PageOf, Reconciliation } from "@/lib/types";

function Picker({ title, docs, selected, disabled, onToggle }: { title: string; docs: DocumentItem[]; selected: Set<string>; disabled: Set<string>; onToggle: (id: string) => void }) {
  const [filter, setFilter] = useState("");
  const shown = docs.filter((d) => d.filename.toLowerCase().includes(filter.toLowerCase()));
  return (
    <div className="flex min-w-0 flex-col rounded-lg border border-line">
      <div className="border-b border-line px-3 py-2">
        <div className="mb-2 flex items-center justify-between text-sm font-medium">
          {title}
          <span className="tnum text-xs font-normal text-ink-2">{selected.size} selected</span>
        </div>
        <TextInput value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter documents…" label={`Filter ${title}`} className="h-8 w-full" />
      </div>
      <ul className="scrollbar-thin h-72 divide-y divide-line overflow-auto">
        {shown.map((d) => {
          const isDisabled = disabled.has(d.id);
          return (
            <li key={d.id}>
              <label className={cx("flex cursor-pointer items-center gap-2.5 px-3 py-2 text-sm hover:bg-surface-2", isDisabled && "cursor-not-allowed opacity-40")}>
                <input type="checkbox" checked={selected.has(d.id)} disabled={isDisabled} onChange={() => onToggle(d.id)} className="size-4 accent-[var(--accent)]" />
                {["xlsx", "xls", "csv"].includes(d.file_type) ? <FileSpreadsheet className="size-4 shrink-0 text-ink-3" aria-hidden /> : <FileText className="size-4 shrink-0 text-ink-3" aria-hidden />}
                <span className="min-w-0 flex-1 truncate">{d.filename}</span>
                <span className="shrink-0 text-xs text-ink-2">
                  {fileKind(d.file_type)} · {d.invoice_count}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default function ReconcilePage() {
  const router = useRouter();
  const { data: me } = useMe();
  const [left, setLeft] = useState<Set<string>>(new Set());
  const [right, setRight] = useState<Set<string>>(new Set());
  const docs = useQuery({ queryKey: ["documents", "for-reconcile"], queryFn: () => api<PageOf<DocumentItem>>("/documents?page_size=200&sort=newest") });
  const history = useQuery({ queryKey: ["reconciliations"], queryFn: () => api<PageOf<Reconciliation>>("/reconciliations?page_size=20") });
  const ready = useMemo(() => (docs.data?.items ?? []).filter((d) => (d.status === "completed" || d.status === "needs_review") && d.invoice_count > 0), [docs.data]);
  const run = useMutation({
    mutationFn: () => api<Reconciliation>("/reconciliations", { method: "POST", json: { left_document_ids: [...left], right_document_ids: [...right] } }),
    onSuccess: (r) => router.push(`/reconcile/${r.id}`),
  });
  const toggle = (set: Set<string>, setter: (s: Set<string>) => void) => (id: string) => {
    const n = new Set(set);
    if (n.has(id)) n.delete(id);
    else n.add(id);
    setter(n);
  };

  return (
    <div>
      <PageHeader
        title="Cross-verification"
        subtitle="Reconcile the records of one set of documents against another — invoice PDFs against an Excel ledger, a supplier statement against your invoices, or PDF against PDF."
      />
      {canEdit(me) && (
        <Card className="mb-4">
          <CardHeader title="New cross-verification" subtitle="Records are matched by invoice number (exact, then OCR-tolerant), then by supplier + date + amount." />
          <div className="p-4">
            {docs.isLoading ? (
              <Loading />
            ) : ready.length < 2 ? (
              <EmptyState icon={<GitCompareArrows className="size-8" aria-hidden />} title="Upload at least two processed documents to compare" />
            ) : (
              <>
                <div className="grid items-center gap-3 lg:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
                  <Picker title="Left side (e.g. invoices)" docs={ready} selected={left} disabled={right} onToggle={toggle(left, setLeft)} />
                  <ArrowLeftRight className="mx-auto size-5 text-ink-3" aria-hidden />
                  <Picker title="Right side (e.g. ledger)" docs={ready} selected={right} disabled={left} onToggle={toggle(right, setRight)} />
                </div>
                {run.error ? (
                  <div className="mt-3">
                    <ErrorNote error={run.error} />
                  </div>
                ) : null}
                <div className="mt-3 flex justify-end">
                  <Button variant="primary" disabled={!left.size || !right.size} loading={run.isPending} onClick={() => run.mutate()} icon={<GitCompareArrows className="size-4" />}>
                    Compare {left.size} vs {right.size} document{left.size + right.size === 2 ? "" : "s"}
                  </Button>
                </div>
              </>
            )}
          </div>
        </Card>
      )}
      <Card>
        <CardHeader title="Previous comparisons" />
        {history.isLoading ? (
          <Loading />
        ) : (history.data?.items.length ?? 0) === 0 ? (
          <p className="px-4 py-6 text-sm text-ink-2">No comparisons yet.</p>
        ) : (
          <ul className="divide-y divide-line">
            {history.data!.items.map((r) => (
              <li key={r.id}>
                <Link href={`/reconcile/${r.id}`} className="flex items-center gap-4 px-4 py-2.5 text-sm hover:bg-surface-2">
                  <span className="min-w-0 flex-1 truncate font-medium">{r.name}</span>
                  <span className="tnum text-xs text-ink-2">
                    {r.summary.matched} matched · {r.summary.mismatched} mismatched · {r.summary.missing_in_left + r.summary.missing_in_right} unmatched
                  </span>
                  <span className="tnum w-14 text-right text-xs">{pct(r.summary.match_rate)}</span>
                  <span className="w-20 text-right text-xs text-ink-3">{ago(r.created_at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
