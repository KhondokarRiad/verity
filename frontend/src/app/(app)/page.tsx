"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  CircleSlash,
  Clock3,
  FileStack,
  FileText,
  Gauge,
  Layers,
  ListChecks,
  RotateCcw,
  ShieldCheck,
  SlidersHorizontal,
  Timer,
  Upload,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, type ReactNode } from "react";
import { BarList, ChartFrame, ColumnChart, DataTable, KpiCard, Legend, SegmentedBar, StackedColumnChart, type Part } from "@/components/charts";
import { Card, cx, DocStatusBadge, EmptyState, ErrorNote, Loading, Segmented, SeverityIcon } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { ago, compact, date, duration, fileKind, humanize, KINDS, kindLabel, money, pct, rangeLabel } from "@/lib/format";
import { canEdit, useMe } from "@/lib/hooks";
import type { DocumentItem, FileKindKey, PageOf, Stats } from "@/lib/types";

const RANGES = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
  { value: "365", label: "12 months" },
  { value: "", label: "All time" },
];

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const n0 = (n: number) => n.toLocaleString("en-US");

function bucketLabel(start: string, bucket: "day" | "week" | "month") {
  const [y, m, d] = start.split("-").map(Number);
  if (bucket === "month") return { short: m === 1 ? `${MONTHS[0]} ${String(y).slice(2)}` : MONTHS[m - 1], long: `${MONTH_NAMES[m - 1]} ${y}` };
  if (bucket === "week") return { short: `${d} ${MONTHS[m - 1]}`, long: `Week of ${date(start)}` };
  return { short: `${d} ${MONTHS[m - 1]}`, long: date(start) };
}

function confAxis(b: { min: number; max: number }): string {
  if (b.min <= 0) return `<${Math.round(b.max * 100)}%`;
  if (b.max >= 1) return `≥${Math.round(b.min * 100)}%`;
  return `${Math.round(b.min * 100)}–${Math.round(b.max * 100)}%`;
}

export default function DashboardPage() {
  return (
    <Suspense fallback={<Loading />}>
      <Dashboard />
    </Suspense>
  );
}

function Dashboard() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { data: me } = useMe();

  const rawDays = params.get("days") ?? "";
  const daysParam = /^[1-9]\d{0,3}$/.test(rawDays) && Number(rawDays) <= 3650 ? rawDays : ""; // what the API accepts
  const days = daysParam ? Number(daysParam) : null;
  const kindParam = params.get("kind") ?? "";
  const kind = (KINDS.some((k) => k.key === kindParam) ? kindParam : "") as FileKindKey | "";
  const filtered = !!days || !!kind;
  const scope = { days, kind: kind || null };

  const setFilter = (patch: { days?: string; kind?: string }) => {
    const next = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    const q = next.toString();
    router.replace(q ? `${pathname}?${q}` : pathname, { scroll: false });
  };

  const stats = useQuery({
    queryKey: ["stats", days, kind],
    queryFn: () => api<Stats>(`/stats${qs(scope)}`),
    refetchInterval: 10_000,
    placeholderData: (prev) => prev,
  });
  const recent = useQuery({
    queryKey: ["documents", "recent", days, kind],
    queryFn: () => api<PageOf<DocumentItem>>(`/documents${qs({ page_size: 8, sort: "newest", ...scope })}`),
    refetchInterval: 5_000,
    placeholderData: (prev) => prev,
  });

  if (stats.isLoading) return <Loading />;
  if (stats.error) return <ErrorNote error={stats.error} />;
  const s = stats.data!;
  const legacy = !s.scope; // an API without report filters (before 1.1)
  const linkScope = legacy ? {} : scope; // an older API would ignore the filters, so links carry none
  const docsHref = (extra: Record<string, string> = {}) => `/documents${qs({ ...extra, ...linkScope })}`;
  const recordsHref = (extra: Record<string, string> = {}) => `/records${qs({ ...extra, ...linkScope })}`;
  const busy = stats.isFetching && stats.isPlaceholderData;
  const queued = s.queue.by_status.queued ?? 0;
  const running = s.queue.by_status.running ?? 0;

  const header = (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-[22px] font-semibold tracking-tight text-ink">Overview</h1>
        <p className="mt-1 text-sm text-ink-2">
          {filtered && !legacy
            ? `${kind ? kindLabel(kind) : "Documents"} uploaded ${days ? `in the ${rangeLabel(days).toLowerCase()}` : "at any time"}`
            : "Processing, validation and review across all documents."}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Link
          href="/jobs"
          className="inline-flex h-9 items-center gap-2 rounded-full border border-line bg-surface/80 px-3 text-xs text-ink-2 shadow-sm hover:text-ink"
          title="Background job queue, live (not affected by the filters)"
        >
          <span className={cx("size-2 rounded-full", running ? "animate-pulse bg-good" : "bg-neutral-fill")} aria-hidden />
          Live queue
          <span className="tnum text-ink">{n0(queued)}</span> waiting ·<span className="tnum text-ink">{n0(running)}</span> running
        </Link>
        {canEdit(me) && (
          <Link href="/upload" className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-accent px-3.5 text-sm font-medium text-white shadow-sm shadow-accent/20 hover:bg-accent-hover">
            <Upload className="size-4" aria-hidden /> Upload documents
          </Link>
        )}
      </div>
    </div>
  );

  if (s.documents.total === 0 && !filtered) {
    return (
      <div>
        {header}
        <Card>
          <EmptyState
            icon={<FileText className="size-9" aria-hidden />}
            title="No documents yet"
            action={
              canEdit(me) ? (
                <Link href="/upload" className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-accent px-3.5 text-sm font-medium text-white">
                  <Upload className="size-4" aria-hidden /> Upload your first documents
                </Link>
              ) : undefined
            }
          >
            Upload invoices, receipts, scans, photos or spreadsheets. Verity extracts the key fields, checks the arithmetic, spots duplicates and
            cross-checks records between documents.
          </EmptyState>
        </Card>
      </div>
    );
  }

  const rangeOptions = RANGES.some((r) => r.value === daysParam) ? RANGES : [...RANGES.slice(0, -1), { value: daysParam, label: `${days} days` }, RANGES[RANGES.length - 1]];
  const slicers = (
    <div className="mb-4 flex flex-wrap items-center gap-x-5 gap-y-2.5 rounded-xl border border-line bg-surface/80 px-4 py-2.5 shadow-card backdrop-blur">
      <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink">
        <SlidersHorizontal className="size-3.5 text-accent-ink" aria-hidden /> Filters
      </span>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-ink-2">Uploaded</span>
        <Segmented label="Date uploaded" value={daysParam} onChange={(v) => setFilter({ days: v })} options={rangeOptions} disabled={legacy} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-ink-2">File type</span>
        <Segmented
          label="File type"
          value={kind}
          onChange={(v) => setFilter({ kind: v })}
          options={[{ value: "" as const, label: "All" }, ...KINDS.map((k) => ({ value: k.key, label: k.plural, swatch: k.color }))]}
          disabled={legacy}
        />
      </div>
      <div className="ml-auto flex items-center gap-3 text-xs text-ink-2">
        {legacy ? (
          <span>Filters arrive with the next server update; showing all documents.</span>
        ) : (
          <span className="tnum">
            {n0(s.documents.total)} document{s.documents.total === 1 ? "" : "s"} · {n0(s.records.total)} record{s.records.total === 1 ? "" : "s"}
          </span>
        )}
        {filtered && (
          <button type="button" onClick={() => setFilter({ days: "", kind: "" })} className="inline-flex items-center gap-1 font-medium text-accent-ink hover:underline">
            <RotateCcw className="size-3" aria-hidden /> Reset
          </button>
        )}
      </div>
    </div>
  );

  if (s.documents.total === 0) {
    return (
      <div>
        {header}
        {slicers}
        <Card>
          <EmptyState
            icon={<FileText className="size-9" aria-hidden />}
            title="Nothing uploaded with these filters"
            action={
              <button type="button" onClick={() => setFilter({ days: "", kind: "" })} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-line-strong/80 bg-surface px-3.5 text-sm font-medium text-ink shadow-sm hover:bg-surface-2">
                <RotateCcw className="size-4" aria-hidden /> Show all documents
              </button>
            }
          >
            No {kind ? kindLabel(kind).toLowerCase() : "documents"} were uploaded {days ? `in the ${rangeLabel(days).toLowerCase()}` : "yet"}.
          </EmptyState>
        </Card>
      </div>
    );
  }

  // ----- figures -----
  const ds = s.documents.by_status;
  const rs = s.records.by_status;
  const awaiting = rs.needs_review ?? 0;
  const failed = ds.failed ?? 0;
  const points = s.series?.points ?? [];
  const bucket = s.series?.bucket ?? "day";
  const labels = points.map((p) => bucketLabel(p.start, bucket));
  const prev = s.previous;
  const period = prev ? `previous ${prev.days === 365 ? "12 months" : `${prev.days} days`}` : "";
  const series = KINDS.map((k) => ({ key: k.key, label: k.plural, color: k.color }));

  const docParts: Part[] = [
    { key: "completed", label: "Completed", value: ds.completed ?? 0, color: "var(--good)", ink: "dark", icon: <CheckCircle2 className="size-3.5 text-good-ink" aria-hidden />, href: docsHref({ status: "completed" }) },
    { key: "needs_review", label: "Needs review", value: ds.needs_review ?? 0, color: "var(--warn)", ink: "dark", icon: <AlertTriangle className="size-3.5 text-warn-ink" aria-hidden />, href: docsHref({ status: "needs_review" }) },
    { key: "failed", label: "Failed", value: failed, color: "var(--bad)", ink: "white", icon: <XCircle className="size-3.5 text-bad-ink" aria-hidden />, href: docsHref({ status: "failed" }) },
    { key: "active", label: "In progress", value: (ds.queued ?? 0) + (ds.processing ?? 0), color: "var(--neutral-fill)", ink: "dark", icon: <Clock3 className="size-3.5 text-ink-2" aria-hidden />, href: docsHref({ status: "active" }) },
  ];
  const recParts: Part[] = [
    { key: "valid", label: "Valid, no review needed", value: rs.valid ?? 0, color: "var(--good)", ink: "dark", icon: <CheckCircle2 className="size-3.5 text-good-ink" aria-hidden />, href: recordsHref({ status: "valid" }) },
    { key: "approved", label: "Approved by a reviewer", value: rs.approved ?? 0, color: "var(--accent)", ink: "white", icon: <ShieldCheck className="size-3.5 text-accent-ink" aria-hidden />, href: recordsHref({ status: "approved" }) },
    { key: "needs_review", label: "Needs review", value: awaiting, color: "var(--warn)", ink: "dark", icon: <AlertTriangle className="size-3.5 text-warn-ink" aria-hidden />, href: recordsHref({ status: "needs_review" }) },
    { key: "rejected", label: "Rejected", value: rs.rejected ?? 0, color: "var(--neutral-fill)", ink: "dark", icon: <CircleSlash className="size-3.5 text-ink-2" aria-hidden />, href: recordsHref({ status: "rejected" }) },
  ];
  const topIssues = s.issues.slice(0, 8);
  const conf = s.records.by_confidence ?? [];
  const suppliers = s.suppliers ?? [];

  return (
    <div>
      {header}
      {slicers}

      {/* KPI cards */}
      <div className={cx("grid grid-cols-2 gap-3 transition-opacity md:grid-cols-3 xl:grid-cols-6", busy && "opacity-55")}>
        <KpiCard
          label="Documents"
          icon={<FileStack className="size-4" aria-hidden />}
          value={compact(s.documents.total)}
          delta={prev ? { current: s.documents.total, previous: prev.documents, period } : null}
          hint={`${n0(s.documents.pages)} pages · ${n0(s.documents.ocr_pages)} read with OCR`}
          trend={points.length > 1 ? { values: points.map((p) => p.documents), labels: labels.map((l) => l.long), unit: "documents" } : null}
          href={docsHref()}
        />
        <KpiCard
          label="Records extracted"
          tint="coral"
          icon={<Layers className="size-4" aria-hidden />}
          value={compact(s.records.total)}
          delta={prev ? { current: s.records.total, previous: prev.records, period } : null}
          hint={`${n0(s.records.by_type.invoice ?? 0)} invoices · ${n0(s.records.by_type.ledger_entry ?? 0)} ledger rows`}
          trend={points.length > 1 ? { values: points.map((p) => p.records), labels: labels.map((l) => l.long), unit: "records" } : null}
          href={recordsHref()}
        />
        <KpiCard
          label="Straight-through"
          tint="sky"
          icon={<Gauge className="size-4" aria-hidden />}
          value={pct(s.records.straight_through_rate)}
          hint="Valid without human review"
          meter={s.records.straight_through_rate !== null ? { value: s.records.straight_through_rate, label: `${pct(s.records.straight_through_rate)} of records valid without review` } : null}
        />
        <KpiCard
          label="Awaiting review"
          tint="peach"
          icon={<ListChecks className="size-4" aria-hidden />}
          value={compact(awaiting)}
          hint={`${n0(rs.approved ?? 0)} approved · ${n0(rs.rejected ?? 0)} rejected`}
          href={filtered ? recordsHref({ status: "needs_review" }) : "/review"}
        />
        <KpiCard
          label="Success rate"
          icon={<ShieldCheck className="size-4" aria-hidden />}
          value={pct(s.documents.success_rate, 1)}
          hint={`${n0(failed)} failed document${failed === 1 ? "" : "s"}`}
          meter={s.documents.success_rate !== null ? { value: s.documents.success_rate, label: `${pct(s.documents.success_rate, 1)} of finished documents succeeded` } : null}
          href={failed ? docsHref({ status: "failed" }) : undefined}
        />
        <KpiCard
          label="Time per document"
          tint="coral"
          icon={<Timer className="size-4" aria-hidden />}
          value={duration(s.processing.p50_ms)}
          hint={`Median · p95 ${duration(s.processing.p95_ms)}`}
        />
      </div>

      {/* Volume and outcomes */}
      <div className="mt-3 grid gap-3 xl:grid-cols-12">
        {legacy ? (
          <ChartFrame
            className="xl:col-span-8"
            title="Documents processed per day"
            subtitle="Last 14 days"
            table={
              <DataTable
                head={["Day", "Documents", "Pages"]}
                align={["left", "right", "right"]}
                rows={s.processing.by_day.map((d) => [date(d.day), n0(d.documents), n0(d.pages)])}
              />
            }
          >
            <ColumnChart
              unit="documents"
              height={220}
              data={s.processing.by_day.map((d) => ({ key: d.day, label: date(d.day).split(" ").slice(0, 2).join(" "), title: date(d.day), value: d.documents, extra: `${n0(d.pages)} pages` }))}
            />
          </ChartFrame>
        ) : (
          <ChartFrame
            className="xl:col-span-8"
            busy={busy}
            title="Documents uploaded, by file type"
            subtitle={`${rangeLabel(days)} · one column per ${bucket}`}
            table={
              <DataTable
                head={[bucket === "day" ? "Day" : bucket === "week" ? "Week of" : "Month", ...KINDS.map((k) => k.plural), "Total", "Pages", "Records"]}
                align={["left", "right", "right", "right", "right", "right", "right"]}
                rows={points.map((p, i) => [labels[i].long, ...KINDS.map((k) => n0(p.by_kind[k.key] ?? 0)), n0(p.documents), n0(p.pages), n0(p.records)])}
              />
            }
          >
            <div className="mb-3">
              <Legend items={series} active={kind || null} onPick={(k) => setFilter({ kind: kind === k ? "" : k })} pickHint="Filter the whole report to this file type" />
            </div>
            <StackedColumnChart
              unit="documents"
              height={290}
              series={series}
              data={points.map((p, i) => ({ key: p.start, label: labels[i].short, title: labels[i].long, values: p.by_kind, extra: `${n0(p.pages)} pages · ${n0(p.records)} records` }))}
            />
          </ChartFrame>
        )}
        <ChartFrame
          className="xl:col-span-4"
          busy={busy}
          title="Outcomes"
          subtitle="Share of documents and of extracted records in each state"
          table={
            <DataTable
              head={["State", "Count", "Share"]}
              align={["left", "right", "right"]}
              rows={[
                ...docParts.map((p) => [`Documents: ${p.label}`, n0(p.value), pct(s.documents.total ? p.value / s.documents.total : null)]),
                ...recParts.map((p) => [`Records: ${p.label}`, n0(p.value), pct(s.records.total ? p.value / s.records.total : null)]),
              ]}
            />
          }
        >
          <div className="space-y-5">
            <div>
              <div className="mb-2 flex items-baseline justify-between text-xs">
                <span className="font-medium text-ink">Documents</span>
                <span className="tnum text-ink-2">{n0(s.documents.total)}</span>
              </div>
              <SegmentedBar label="Documents by status" unit="documents" parts={docParts} />
            </div>
            <div>
              <div className="mb-2 flex items-baseline justify-between text-xs">
                <span className="font-medium text-ink">Records</span>
                <span className="tnum text-ink-2">{n0(s.records.total)}</span>
              </div>
              <SegmentedBar label="Records by status" unit="records" parts={recParts} />
            </div>
          </div>
        </ChartFrame>
      </div>

      {/* Quality */}
      <div className="mt-3 grid gap-3 xl:grid-cols-12">
        <ChartFrame
          className="xl:col-span-5"
          busy={busy}
          title="Most frequent validation issues"
          subtitle="Records with each issue · select one to see them"
          empty={topIssues.length === 0}
          table={
            <DataTable
              head={["Issue", "Severity", "Records"]}
              align={["left", "left", "right"]}
              rows={topIssues.map((i) => [humanize(i.code), <span key="s" className="capitalize">{i.severity}</span>, n0(i.count)])}
            />
          }
        >
          {topIssues.length === 0 ? (
            <p className="py-10 text-center text-sm text-ink-2">No issues found. Every record passed validation.</p>
          ) : (
            <BarList
              unit="records"
              labelWidth="12rem"
              data={topIssues.map((i) => ({
                key: i.code + i.severity,
                value: i.count,
                tooltip: i.description,
                label: (
                  <Link href={recordsHref({ issue: i.code })} className="inline-flex items-center gap-1.5 hover:underline">
                    <SeverityIcon severity={i.severity} className="size-3.5" />
                    {humanize(i.code)}
                  </Link>
                ),
              }))}
            />
          )}
        </ChartFrame>
        <ChartFrame
          className="xl:col-span-4"
          busy={busy}
          title="Extraction confidence"
          subtitle="Records by the extractor's confidence"
          empty={conf.length === 0}
          table={<DataTable head={["Confidence", "Records"]} align={["left", "right"]} rows={conf.map((b) => [b.label, n0(b.count)])} />}
        >
          {conf.length === 0 ? (
            <p className="py-10 text-center text-sm text-ink-2">Available after the next server update.</p>
          ) : (
            <ColumnChart
              unit="records"
              labels
              height={170}
              data={conf.map((b, i) => ({ key: b.label, label: confAxis(b), title: `Confidence ${b.label.toLowerCase()}`, value: b.count, color: `var(--ord-${i + 1})` }))}
            />
          )}
        </ChartFrame>
        <ChartFrame className="xl:col-span-3" busy={busy} title="Processing time" subtitle={`Per document · ${n0(s.processing.documents_measured)} measured`}>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-4">
            <Figure label="Median" value={duration(s.processing.p50_ms)} />
            <Figure label="95th percentile" value={duration(s.processing.p95_ms)} />
            <Figure label="Average" value={duration(s.processing.avg_ms)} />
            <Figure label="Average per page" value={duration(s.processing.avg_ms_per_page)} />
            <Figure label="Pages read" value={compact(s.documents.pages)} />
            <Figure label="Pages needing OCR" value={pct(s.documents.pages ? s.documents.ocr_pages / s.documents.pages : null)} />
          </dl>
        </ChartFrame>
      </div>

      {/* Money and health */}
      <div className="mt-3 grid gap-3 xl:grid-cols-12">
        <ChartFrame
          className="xl:col-span-4"
          busy={busy}
          title="Top suppliers"
          subtitle="Invoices per supplier · excludes rejected"
          empty={suppliers.length === 0}
          table={
            <DataTable
              head={["Supplier", "Invoices", "Total"]}
              align={["left", "right", "right"]}
              rows={suppliers.map((v) => [v.name, n0(v.count), v.total && v.currency ? money(v.total, v.currency) : "Several currencies"])}
            />
          }
        >
          {suppliers.length === 0 ? (
            <p className="py-10 text-center text-sm text-ink-2">{legacy ? "Available after the next server update." : "No supplier names extracted yet."}</p>
          ) : (
            <BarList
              unit="invoices"
              labelWidth="9.5rem"
              data={suppliers.map((v) => ({
                key: v.name,
                value: v.count,
                tooltip: v.name,
                extra: v.total && v.currency ? `${money(v.total, v.currency)} in total` : "Invoices in several currencies",
                label: (
                  <Link href={recordsHref({ supplier: v.name, record_type: "invoice" })} className="hover:underline" title={v.name}>
                    {v.name}
                  </Link>
                ),
              }))}
            />
          )}
        </ChartFrame>
        <ChartFrame
          className="xl:col-span-4"
          busy={busy}
          title="Invoice value by currency"
          subtitle="Totals stay in their own currency · excludes rejected"
          empty={s.amounts.length === 0}
        >
          {s.amounts.length === 0 ? (
            <p className="py-10 text-center text-sm text-ink-2">No invoice totals yet.</p>
          ) : (
            <CurrencyTable amounts={s.amounts} href={(c) => recordsHref({ currency: c, record_type: "invoice" })} />
          )}
        </ChartFrame>
        <ChartFrame
          className="xl:col-span-4"
          title="Pipeline health"
          subtitle="Job queue right now · failures within the filters"
          footer={
            <Link href="/jobs" className="inline-flex items-center gap-1 text-accent-ink hover:underline">
              Open the job queue <ArrowRight className="size-3.5" aria-hidden />
            </Link>
          }
        >
          <dl className="grid grid-cols-4 gap-2">
            {(["queued", "running", "succeeded", "failed"] as const).map((k) => (
              <div key={k} className="rounded-lg bg-surface-2 px-2.5 py-2">
                <dt className="text-[11px] capitalize text-ink-2">{k}</dt>
                <dd className="tnum text-base font-semibold text-ink">{compact(s.queue.by_status[k] ?? 0)}</dd>
              </div>
            ))}
          </dl>
          {s.queue.oldest_queued_s !== null && <p className="mt-2 text-xs text-ink-2">Oldest waiting job: {duration(s.queue.oldest_queued_s * 1000)}</p>}
          <div className="mt-3">
            <div className="mb-1.5 text-xs font-medium text-ink">Recent failures</div>
            {s.recent_failures.length === 0 ? (
              <p className="flex items-center gap-1.5 text-xs text-ink-2">
                <CheckCircle2 className="size-3.5 text-good-ink" aria-hidden /> None
              </p>
            ) : (
              <ul className="space-y-1.5">
                {s.recent_failures.map((f) => (
                  <li key={f.id} className="flex items-start gap-1.5 text-xs">
                    <XCircle className="mt-px size-3.5 shrink-0 text-bad" aria-hidden />
                    <span className="min-w-0">
                      <Link href={`/documents/${f.id}`} className="break-all text-ink hover:underline">
                        {f.filename}
                      </Link>
                      <span className="text-ink-2"> · {humanize(f.error_code)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </ChartFrame>
      </div>

      {/* Latest documents */}
      <ChartFrame
        className="mt-3"
        title="Latest documents"
        subtitle={filtered ? "The newest uploads within the filters" : "The newest uploads"}
        footer={
          <Link href={docsHref()} className="inline-flex items-center gap-1 text-accent-ink hover:underline">
            All {filtered ? "matching " : ""}documents <ArrowRight className="size-3.5" aria-hidden />
          </Link>
        }
      >
        <div className="-mx-4 -mb-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-y border-line bg-surface-2/60 text-left text-xs text-ink-2">
                <th className="px-4 py-2 font-medium">Document</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="w-20 px-3 py-2 text-right font-medium">Pages</th>
                <th className="w-20 px-3 py-2 text-right font-medium">Records</th>
                <th className="w-28 px-4 py-2 text-right font-medium">Uploaded</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {recent.data?.items.map((d) => (
                <tr key={d.id} className="hover:bg-surface-2/70">
                  <td className="max-w-0 px-4 py-2">
                    <Link href={`/documents/${d.id}`} className="flex min-w-0 items-center gap-2.5">
                      <KindDot type={d.file_type} />
                      <span className="truncate text-ink hover:underline">{d.filename}</span>
                      <span className="shrink-0 text-xs text-ink-2">{fileKind(d.file_type)}</span>
                    </Link>
                  </td>
                  <td className="px-3 py-2">
                    <DocStatusBadge status={d.status} stage={d.stage} />
                  </td>
                  <td className="tnum px-3 py-2 text-right text-ink-2">{d.page_count ?? "–"}</td>
                  <td className="tnum px-3 py-2 text-right text-ink-2">{d.invoice_count}</td>
                  <td className="whitespace-nowrap px-4 py-2 text-right text-xs text-ink-2">{ago(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </ChartFrame>
    </div>
  );
}

function Figure({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="truncate text-xs text-ink-2">{label}</dt>
      <dd className="mt-0.5 text-lg font-semibold tracking-tight text-ink">{value}</dd>
    </div>
  );
}

/** The kind's series colour as a small mark beside the file name, matching the uploads chart. */
function KindDot({ type }: { type: string }) {
  const k = type === "pdf" ? KINDS[0] : type === "image" ? KINDS[1] : KINDS[2];
  return <span className="size-2.5 shrink-0 rounded-[3px]" style={{ background: k.color }} title={k.label} aria-hidden />;
}

/** A table visual: amounts never share an axis across currencies, so the bar shows the record count only. */
function CurrencyTable({ amounts, href }: { amounts: Stats["amounts"]; href: (currency: string) => string }) {
  const max = Math.max(1, ...amounts.map((a) => a.count));
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left text-xs text-ink-2">
          <th className="pb-1.5 font-medium">Currency</th>
          <th className="pb-1.5 font-medium">Invoices</th>
          <th className="pb-1.5 text-right font-medium">Total</th>
        </tr>
      </thead>
      <tbody>
        {amounts.slice(0, 7).map((a) => (
          <tr key={a.currency} className="border-t border-line">
            <td className="py-1.5 pr-2">
              {a.currency === "unknown" ? (
                <span className="text-ink-2">Not stated</span>
              ) : (
                <Link href={href(a.currency)} className="font-medium text-ink hover:underline">
                  {a.currency}
                </Link>
              )}
            </td>
            <td className="w-[40%] py-1.5 pr-3">
              <div className="flex items-center gap-2">
                <div className="h-2 rounded-r-[4px]" style={{ width: `${Math.max((a.count / max) * 75, 3)}%`, background: "var(--series-1)" }} aria-hidden />
                <span className="tnum text-xs text-ink-2">{n0(a.count)}</span>
              </div>
            </td>
            <td className="tnum py-1.5 text-right font-medium text-ink">{money(a.total, a.currency === "unknown" ? null : a.currency)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
