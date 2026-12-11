"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, FileText, Upload } from "lucide-react";
import Link from "next/link";
import { BarList, ChartFrame, ColumnChart, StatTile } from "@/components/charts";
import { Card, CardHeader, DocStatusBadge, EmptyState, ErrorNote, Loading, SeverityIcon } from "@/components/ui";
import { api } from "@/lib/api";
import { ago, compact, date, duration, fileKind, humanize, money, pct } from "@/lib/format";
import { canEdit, useMe } from "@/lib/hooks";
import type { DocumentItem, PageOf, Stats } from "@/lib/types";

export default function DashboardPage() {
  const { data: me } = useMe();
  const stats = useQuery({ queryKey: ["stats"], queryFn: () => api<Stats>("/stats"), refetchInterval: 10_000 });
  const recent = useQuery({
    queryKey: ["documents", "recent"],
    queryFn: () => api<PageOf<DocumentItem>>("/documents?page_size=8&sort=newest"),
    refetchInterval: 5_000,
  });

  if (stats.isLoading) return <Loading />;
  if (stats.error) return <ErrorNote error={stats.error} />;
  const s = stats.data!;
  const empty = s.documents.total === 0;
  const awaiting = s.records.by_status.needs_review ?? 0;
  const days = s.processing.by_day.map((d) => ({
    key: d.day,
    label: date(d.day).split(" ").slice(0, 2).join(" "),
    title: date(d.day),
    value: d.documents,
    extra: `${d.pages.toLocaleString("en-US")} pages`,
  }));
  const topIssues = s.issues.slice(0, 8);

  return (
    <div className={stats.isFetching && !stats.isLoading ? "transition-opacity" : undefined}>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
          <p className="mt-1 text-sm text-ink-2">Processing, validation and review across all documents.</p>
        </div>
        {canEdit(me) && (
          <Link href="/upload" className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent px-3.5 text-sm font-medium text-white shadow-sm hover:bg-accent-hover">
            <Upload className="size-4" aria-hidden /> Upload documents
          </Link>
        )}
      </div>

      {empty ? (
        <Card>
          <EmptyState
            icon={<FileText className="size-9" aria-hidden />}
            title="No documents yet"
            action={
              canEdit(me) ? (
                <Link href="/upload" className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent px-3.5 text-sm font-medium text-white">
                  <Upload className="size-4" aria-hidden /> Upload your first documents
                </Link>
              ) : undefined
            }
          >
            Upload invoices, receipts, scans, photos or spreadsheets. Verity extracts the key fields, checks the arithmetic,
            spots duplicates and cross-checks records between documents.
          </EmptyState>
        </Card>
      ) : (
        <>
          <div className="grid gap-3 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,2fr)]">
            <div className="rounded-lg border border-line bg-surface px-5 py-4">
              <div className="text-xs text-ink-2">Documents processed</div>
              <div className="mt-1 text-5xl font-semibold tracking-tight text-ink">{compact(s.documents.total)}</div>
              <div className="mt-2 text-sm text-ink-2">
                {s.documents.pages.toLocaleString("en-US")} pages · {s.documents.ocr_pages.toLocaleString("en-US")} read with OCR
              </div>
              <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
                {Object.entries(s.documents.by_type).map(([t, n]) => (
                  <span key={t}>
                    {fileKind(t)} <span className="tnum text-ink">{n}</span>
                  </span>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
              <StatTile label="Records extracted" value={compact(s.records.total)} hint={`${s.records.by_type.ledger_entry ?? 0} ledger rows`} />
              <StatTile label="Straight-through" value={pct(s.records.straight_through_rate)} hint="valid without human review" />
              <StatTile
                label="Awaiting review"
                value={
                  <Link href="/review" className="hover:underline">
                    {compact(awaiting)}
                  </Link>
                }
                hint={`${s.records.by_status.approved ?? 0} approved · ${s.records.by_status.rejected ?? 0} rejected`}
              />
              <StatTile label="Success rate" value={pct(s.documents.success_rate, 1)} hint={`${s.documents.by_status.failed ?? 0} failed documents`} />
              <StatTile label="Median time per document" value={duration(s.processing.p50_ms)} hint={`p95 ${duration(s.processing.p95_ms)}`} />
              <StatTile label="Average time per page" value={duration(s.processing.avg_ms_per_page)} hint={`${s.processing.documents_measured} documents measured`} />
            </div>
          </div>

          <div className="mt-3 grid gap-3 lg:grid-cols-2">
            <ChartFrame
              title="Documents processed per day"
              subtitle="Last 14 days"
              table={
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs text-ink-2">
                      <th className="py-1 font-medium">Day</th>
                      <th className="py-1 text-right font-medium">Documents</th>
                      <th className="py-1 text-right font-medium">Pages</th>
                    </tr>
                  </thead>
                  <tbody className="tnum">
                    {s.processing.by_day.map((d) => (
                      <tr key={d.day} className="border-t border-line">
                        <td className="py-1">{date(d.day)}</td>
                        <td className="py-1 text-right">{d.documents}</td>
                        <td className="py-1 text-right">{d.pages}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              }
            >
              <ColumnChart data={days} unit="documents" />
            </ChartFrame>
            <ChartFrame
              title="Most frequent validation issues"
              subtitle="Open issues on extracted records"
              empty={topIssues.length === 0}
              table={
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs text-ink-2">
                      <th className="py-1 font-medium">Issue</th>
                      <th className="py-1 font-medium">Severity</th>
                      <th className="py-1 text-right font-medium">Count</th>
                    </tr>
                  </thead>
                  <tbody>
                    {topIssues.map((i) => (
                      <tr key={i.code + i.severity} className="border-t border-line">
                        <td className="py-1">{humanize(i.code)}</td>
                        <td className="py-1 capitalize">{i.severity}</td>
                        <td className="tnum py-1 text-right">{i.count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              }
            >
              {topIssues.length === 0 ? (
                <p className="py-10 text-center text-sm text-ink-2">No issues found. Every record passed validation.</p>
              ) : (
                <BarList
                  unit="records"
                  data={topIssues.map((i) => ({
                    key: i.code + i.severity,
                    value: i.count,
                    tooltip: i.description,
                    label: (
                      <Link href={`/records?issue=${i.code}`} className="inline-flex items-center gap-1.5 hover:underline">
                        <SeverityIcon severity={i.severity} className="size-3.5" />
                        {humanize(i.code)}
                      </Link>
                    ),
                  }))}
                />
              )}
            </ChartFrame>
          </div>

          <div className="mt-3 grid gap-3 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            <Card>
              <CardHeader
                title="Recent documents"
                actions={
                  <Link href="/documents" className="inline-flex items-center gap-1 text-xs text-accent-ink hover:underline">
                    All documents <ArrowRight className="size-3.5" aria-hidden />
                  </Link>
                }
              />
              <ul className="divide-y divide-line">
                {recent.data?.items.map((d) => (
                  <li key={d.id}>
                    <Link href={`/documents/${d.id}`} className="flex items-center gap-3 px-4 py-2.5 hover:bg-surface-2">
                      <FileText className="size-4 shrink-0 text-ink-3" aria-hidden />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm text-ink">{d.filename}</div>
                        <div className="text-xs text-ink-2">
                          {fileKind(d.file_type)} · {d.page_count ?? "–"} page{d.page_count === 1 ? "" : "s"} · {d.invoice_count} record
                          {d.invoice_count === 1 ? "" : "s"} · {ago(d.created_at)}
                        </div>
                      </div>
                      <DocStatusBadge status={d.status} stage={d.stage} />
                    </Link>
                  </li>
                ))}
              </ul>
            </Card>
            <div className="space-y-3">
              <Card>
                <CardHeader title="Pipeline" subtitle="Background job queue" />
                <dl className="grid grid-cols-2 gap-3 px-4 py-3 text-sm">
                  {(["queued", "running", "succeeded", "failed"] as const).map((k) => (
                    <div key={k}>
                      <dt className="text-xs capitalize text-ink-2">{k}</dt>
                      <dd className="tnum font-medium">{s.queue.by_status[k] ?? 0}</dd>
                    </div>
                  ))}
                </dl>
                {s.queue.oldest_queued_s !== null && (
                  <p className="border-t border-line px-4 py-2 text-xs text-ink-2">Oldest queued job waiting {duration(s.queue.oldest_queued_s * 1000)}</p>
                )}
                {s.recent_failures.length > 0 && (
                  <div className="border-t border-line px-4 py-2">
                    <div className="mb-1 text-xs font-medium text-ink-2">Recent failures</div>
                    <ul className="space-y-1">
                      {s.recent_failures.map((f) => (
                        <li key={f.id} className="text-xs">
                          <Link href={`/documents/${f.id}`} className="text-ink hover:underline">
                            {f.filename}
                          </Link>
                          <span className="text-ink-2"> · {humanize(f.error_code)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </Card>
              {s.amounts.length > 0 && (
                <Card>
                  <CardHeader title="Invoice value by currency" subtitle="Excludes rejected records" />
                  <table className="w-full text-sm">
                    <tbody className="tnum">
                      {s.amounts.slice(0, 6).map((a) => (
                        <tr key={a.currency} className="border-t border-line first:border-t-0">
                          <td className="px-4 py-1.5 text-ink-2">{a.currency}</td>
                          <td className="px-2 py-1.5 text-right text-ink-2">{a.count}</td>
                          <td className="px-4 py-1.5 text-right font-medium">{money(a.total, a.currency === "unknown" ? null : a.currency)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Card>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
