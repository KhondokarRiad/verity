"use client";

import { useQuery } from "@tanstack/react-query";
import { Download, Table2 } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, API_BASE, qs } from "@/lib/api";
import { date, humanize, kindLabel, money, rangeLabel } from "@/lib/format";
import type { PageOf, RecordSummary } from "@/lib/types";
import { Badge, Card, Confidence, EmptyState, ErrorNote, FilterChips, Loading, Pagination, RecordStatusBadge, Select, TextInput } from "./ui";

export const REASON_TONE: Record<string, "bad" | "warn" | "info"> = {
  MISSING_REQUIRED_FIELD: "bad",
  TOTAL_MISMATCH: "bad",
  SUBTOTAL_MISMATCH: "bad",
  INVALID_AMOUNT: "bad",
  DUPLICATE_INVOICE: "bad",
  UNGROUNDED_VALUE: "bad",
};

export function ReasonChips({ reasons, max = 3 }: { reasons: string[]; max?: number }) {
  if (!reasons.length) return <span className="text-xs text-ink-3">—</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {reasons.slice(0, max).map((r) => (
        <Badge key={r} tone={REASON_TONE[r] ?? "warn"}>
          {humanize(r)}
        </Badge>
      ))}
      {reasons.length > max && <span className="text-xs text-ink-2">+{reasons.length - max}</span>}
    </span>
  );
}

export function RecordsTable({ fixed = {}, showStatusFilter = true, exportable = true }: { fixed?: Record<string, string>; showStatusFilter?: boolean; exportable?: boolean }) {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const get = (k: string) => fixed[k] ?? params.get(k) ?? "";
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

  const filters = {
    status: get("status"),
    record_type: get("record_type"),
    currency: get("currency"),
    issue: get("issue"),
    q: params.get("q") ?? "",
    date_from: get("date_from"),
    date_to: get("date_to"),
    min_total: get("min_total"),
    max_total: get("max_total"),
    supplier: get("supplier"),
    kind: get("kind"),
    days: get("days"),
    sort: get("sort") || "newest",
  };
  const chips = [
    ...(filters.days ? [{ key: "days", label: `Uploaded: ${rangeLabel(Number(filters.days)).toLowerCase()}`, onClear: () => set({ days: null }) }] : []),
    ...(filters.kind ? [{ key: "kind", label: `From ${kindLabel(filters.kind).toLowerCase()}`, onClear: () => set({ kind: null }) }] : []),
    ...(filters.supplier ? [{ key: "supplier", label: `Supplier: ${filters.supplier}`, onClear: () => set({ supplier: null }) }] : []),
  ].filter((c) => !(c.key in fixed));
  const query = useQuery({
    queryKey: ["records", filters, page],
    queryFn: () => api<PageOf<RecordSummary>>(`/invoices${qs({ ...filters, page, page_size: 25 })}`),
    placeholderData: (prev) => prev,
  });

  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 px-4 py-3">
        <TextInput value={q} onChange={(e) => setQ(e.target.value)} placeholder="Invoice no., supplier, customer…" label="Filter records" className="w-60" />
        {showStatusFilter && (
          <Select
            label="Status"
            value={filters.status}
            onChange={(v) => set({ status: v })}
            options={[
              { value: "", label: "Any status" },
              { value: "valid", label: "Valid" },
              { value: "needs_review", label: "Needs review" },
              { value: "approved", label: "Approved" },
              { value: "rejected", label: "Rejected" },
            ]}
          />
        )}
        <Select
          label="Record type"
          value={filters.record_type}
          onChange={(v) => set({ record_type: v })}
          options={[
            { value: "", label: "Invoices & ledger rows" },
            { value: "invoice", label: "Invoices" },
            { value: "ledger_entry", label: "Ledger rows" },
          ]}
        />
        <Select
          label="Issue"
          value={filters.issue}
          onChange={(v) => set({ issue: v })}
          options={[
            { value: "", label: "Any issue" },
            ...[
              "TOTAL_MISMATCH",
              "SUBTOTAL_MISMATCH",
              "MISSING_REQUIRED_FIELD",
              "DUPLICATE_INVOICE",
              "POSSIBLE_DUPLICATE",
              "CROSS_DOC_MISMATCH",
              "LOW_CONFIDENCE",
              "OCR_LOW_QUALITY",
              "UNGROUNDED_VALUE",
              "LINE_ITEM_MATH",
              "TAX_RATE_UNUSUAL",
              "FUTURE_DATE",
            ].map((c) => ({ value: c, label: humanize(c) })),
          ]}
        />
        <TextInput value={filters.currency} onChange={(e) => set({ currency: e.target.value.toUpperCase().slice(0, 3) })} placeholder="CUR" label="Currency" className="w-20" />
        <Select
          label="Sort"
          value={filters.sort}
          onChange={(v) => set({ sort: v })}
          options={[
            { value: "newest", label: "Newest first" },
            { value: "date_desc", label: "Invoice date ↓" },
            { value: "date_asc", label: "Invoice date ↑" },
            { value: "total_desc", label: "Total ↓" },
            { value: "total_asc", label: "Total ↑" },
            { value: "confidence", label: "Lowest confidence" },
            { value: "supplier", label: "Supplier A–Z" },
          ]}
        />
        {exportable && (
          <a
            href={`${API_BASE}/invoices/export.csv${qs({ ...filters })}`}
            className="ml-auto inline-flex h-9 items-center gap-1.5 rounded-lg border border-line-strong/80 bg-surface px-3 text-sm shadow-sm hover:bg-surface-2"
          >
            <Download className="size-4" aria-hidden /> Export CSV
          </a>
        )}
      </div>
      {chips.length > 0 && (
        <div className="px-4 pb-3">
          <FilterChips items={chips} onClearAll={() => set({ days: null, kind: null, supplier: null })} />
        </div>
      )}
      {query.isLoading ? (
        <Loading />
      ) : query.error ? (
        <div className="p-4">
          <ErrorNote error={query.error} />
        </div>
      ) : query.data!.items.length === 0 ? (
        <EmptyState icon={<Table2 className="size-8" aria-hidden />} title="No records match these filters" />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-y border-line bg-surface-2/60 text-left text-xs text-ink-2">
                <th className="px-4 py-2 font-medium">Invoice</th>
                <th className="px-3 py-2 font-medium">Supplier</th>
                <th className="px-3 py-2 font-medium">Date</th>
                <th className="px-3 py-2 text-right font-medium">Total</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Reasons</th>
                <th className="px-4 py-2 font-medium">Confidence</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {query.data!.items.map((r) => (
                <tr key={r.id} className="cursor-pointer hover:bg-surface-2/70" onClick={() => router.push(`/documents/${r.document_id}?record=${r.id}`)}>
                  <td className="px-4 py-2.5">
                    <Link href={`/documents/${r.document_id}?record=${r.id}`} onClick={(e) => e.stopPropagation()} className="font-medium hover:underline">
                      {r.invoice_number ?? <span className="italic text-ink-3">no number</span>}
                    </Link>
                    <div className="max-w-[14rem] truncate text-xs text-ink-2" title={r.filename ?? ""}>
                      {r.record_type === "ledger_entry" ? `Ledger ${r.source_ref ?? ""}` : r.filename}
                    </div>
                  </td>
                  <td className="max-w-[16rem] truncate px-3 py-2.5">{r.supplier_name ?? <span className="text-ink-3">—</span>}</td>
                  <td className="tnum whitespace-nowrap px-3 py-2.5 text-ink-2">{date(r.invoice_date)}</td>
                  <td className="tnum whitespace-nowrap px-3 py-2.5 text-right">{money(r.total, r.currency)}</td>
                  <td className="px-3 py-2.5">
                    <RecordStatusBadge status={r.status} />
                  </td>
                  <td className="px-3 py-2.5">
                    <ReasonChips reasons={r.review_reasons} />
                  </td>
                  <td className="px-4 py-2.5">
                    <Confidence value={r.confidence} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {query.data && <Pagination page={page} pageSize={25} total={query.data.total} onPage={(p) => set({ page: p })} />}
    </Card>
  );
}
