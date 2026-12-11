"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Download, MinusCircle, XCircle } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { StatTile } from "@/components/charts";
import { Card, cx, ErrorNote, Loading, PageHeader, Tabs } from "@/components/ui";
import { api, API_BASE } from "@/lib/api";
import { dateTime, fieldLabel, money, pct } from "@/lib/format";
import type { Reconciliation, RecRow, RecSide } from "@/lib/types";

const STATUS = {
  matched: { label: "Matched", icon: <CheckCircle2 className="size-4 text-good" aria-hidden />, color: "var(--good)" },
  mismatched: { label: "Mismatched", icon: <XCircle className="size-4 text-bad" aria-hidden />, color: "var(--bad)" },
  missing_in_right: { label: "Only on left", icon: <MinusCircle className="size-4 text-warn" aria-hidden />, color: "var(--warn)" },
  missing_in_left: { label: "Only on right", icon: <AlertTriangle className="size-4 text-serious" aria-hidden />, color: "var(--serious)" },
} as const;

function Side({ s }: { s: RecSide | null }) {
  if (!s) return <span className="text-xs italic text-ink-3">no counterpart</span>;
  return (
    <Link href={`/documents/${s.document_id}?record=${s.invoice_id}`} className="block min-w-0 hover:underline">
      <div className="truncate font-medium">{s.invoice_number ?? "no number"}</div>
      <div className="truncate text-xs text-ink-2">
        {s.filename}
        {s.source_ref ? ` · ${s.source_ref}` : s.page ? ` · p.${s.page}` : ""}
      </div>
    </Link>
  );
}

export default function ReconciliationPage() {
  const { id } = useParams<{ id: string }>();
  const [tab, setTab] = useState<"all" | RecRow["status"]>("all");
  const q = useQuery({ queryKey: ["reconciliation", id], queryFn: () => api<Reconciliation>(`/reconciliations/${id}`) });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const r = q.data!;
  const s = r.summary;
  const rows = (r.results ?? []).filter((x) => tab === "all" || x.status === tab);
  const parts = (["matched", "mismatched", "missing_in_right", "missing_in_left"] as const).map((k) => ({ k, n: s[k] }));
  const totalRows = parts.reduce((a, p) => a + p.n, 0) || 1;

  return (
    <div>
      <PageHeader
        back={{ href: "/reconcile", label: "Cross-verification" }}
        title={r.name}
        subtitle={`Run ${dateTime(r.created_at)} · ${s.left_records} records on the left, ${s.right_records} on the right`}
        actions={
          <a href={`${API_BASE}/reconciliations/${id}/export.csv`} className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line-strong/70 bg-surface px-3 text-sm shadow-sm hover:bg-surface-2">
            <Download className="size-4" aria-hidden /> Export CSV
          </a>
        }
      />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label="Match rate" value={pct(s.match_rate)} hint={`${s.matched} fully matched`} />
        <StatTile label="Mismatched" value={s.mismatched} hint={Object.entries(s.mismatches_by_field ?? {}).map(([f, n]) => `${fieldLabel(f)} ${n}`).join(" · ") || "no field differences"} />
        <StatTile label="Unmatched" value={s.missing_in_left + s.missing_in_right} hint={`${s.missing_in_right} only left · ${s.missing_in_left} only right`} />
        <StatTile label="Amount in dispute" value={disputedValue(s.disputed_by_currency)} hint={totalsHint(s)} />
      </div>

      {/* tall segmented bar: one whole split into outcome states (status colours + icon + label legend) */}
      <Card className="mt-3 px-4 py-3">
        <div className="flex h-7 w-full gap-[2px]" role="img" aria-label={parts.map((p) => `${STATUS[p.k].label}: ${p.n}`).join(", ")}>
          {parts
            .filter((p) => p.n > 0)
            .map((p) => {
              const share = p.n / totalRows;
              return (
                <div
                  key={p.k}
                  title={`${STATUS[p.k].label}: ${p.n} (${pct(share)})`}
                  className="flex items-center rounded-[4px] px-2 text-xs font-medium"
                  style={{ width: `${share * 100}%`, background: STATUS[p.k].color, color: p.k === "missing_in_right" ? "#0b0b0b" : "#ffffff" }}
                >
                  {share > 0.08 ? pct(share) : ""}
                </div>
              );
            })}
        </div>
        <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-2">
          {parts.map((p) => (
            <span key={p.k} className="inline-flex items-center gap-1.5">
              {STATUS[p.k].icon}
              {STATUS[p.k].label} <span className="tnum text-ink">{p.n}</span>
            </span>
          ))}
        </div>
      </Card>

      <Card className="mt-3">
        <div className="px-4 pt-3">
          <Tabs
            value={tab}
            onChange={setTab}
            items={[
              { value: "all", label: "All", count: r.results?.length ?? 0 },
              { value: "mismatched", label: "Mismatched", count: s.mismatched },
              { value: "missing_in_right", label: "Only left", count: s.missing_in_right },
              { value: "missing_in_left", label: "Only right", count: s.missing_in_left },
              { value: "matched", label: "Matched", count: s.matched },
            ]}
          />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-ink-2">
                <th className="px-4 py-2 font-medium">Result</th>
                <th className="px-3 py-2 font-medium">Left</th>
                <th className="px-3 py-2 text-right font-medium">Left total</th>
                <th className="px-3 py-2 font-medium">Right</th>
                <th className="px-3 py-2 text-right font-medium">Right total</th>
                <th className="px-4 py-2 font-medium">Differences</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((row, i) => (
                <tr key={i} className={cx(row.status === "mismatched" && "bg-bad-soft/40")}>
                  <td className="px-4 py-2.5">
                    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                      {STATUS[row.status].icon} {STATUS[row.status].label}
                    </span>
                    {row.match_method && <div className="text-[11px] text-ink-3">by {row.match_method.replace(/_/g, " ")}</div>}
                  </td>
                  <td className="max-w-[16rem] px-3 py-2.5">
                    <Side s={row.left} />
                  </td>
                  <td className="tnum whitespace-nowrap px-3 py-2.5 text-right">{row.left ? money(row.left.total, row.left.currency) : "—"}</td>
                  <td className="max-w-[16rem] px-3 py-2.5">
                    <Side s={row.right} />
                  </td>
                  <td className="tnum whitespace-nowrap px-3 py-2.5 text-right">{row.right ? money(row.right.total, row.right.currency) : "—"}</td>
                  <td className="px-4 py-2.5 text-xs">
                    {row.differences.filter((d) => d.status !== "match").length === 0 ? (
                      <span className="text-ink-3">—</span>
                    ) : (
                      <ul className="space-y-0.5">
                        {row.differences
                          .filter((d) => d.status !== "match")
                          .map((d) => (
                            <li key={d.field}>
                              <span className="font-medium">{fieldLabel(d.field)}</span>: <span className="tnum">{String(d.left ?? "—")}</span> vs{" "}
                              <span className="tnum">{String(d.right ?? "—")}</span>
                              {d.note && <span className="text-ink-2"> ({d.note})</span>}
                            </li>
                          ))}
                      </ul>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}

/** Differences on mismatched totals, per currency: amounts in different currencies are never added together. */
function disputedValue(d: Record<string, string> | undefined) {
  const entries = Object.entries(d ?? {});
  if (!entries.length) return money("0.00");
  if (entries.length > 2) return `${entries.length} currencies`;
  return entries.map(([c, v]) => money(v, c === "?" ? null : c)).join(" · ");
}

function totalsHint(s: Reconciliation["summary"]) {
  const t = Object.entries(s.totals_by_currency ?? {});
  if (s.currency && s.left_total != null) return `left ${money(s.left_total, s.currency)} · right ${money(s.right_total ?? null, s.currency)}`;
  if (t.length) return `on mismatched totals · ${t.length} ${t.length === 1 ? "currency" : "currencies"} compared separately`;
  return "on mismatched totals";
}

