"use client";

import { ArrowDownRight, ArrowUpRight, BarChart3, Minus, Table as TableIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { cx } from "./ui";

/* Charts follow the dataviz method: thin marks (<=24px) with 4px rounded data-ends anchored to a
   square baseline, a 2px surface gap between fills, hairline recessive grid, per-mark hover/focus
   tooltips (value first), text in text tokens only (never the series colour), a legend for two or
   more series, and a table view for every chart. Colours come from the validated tokens in
   globals.css: --series-N for identity, --ord-N for ordered buckets, status colours for states. */

const NEAR_BLACK = "#1b1726";

/** A y-scale for counts: whole-number ticks on a 1-2-5 (or 25) step, about four intervals. */
function niceScale(v: number): { max: number; ticks: number[] } {
  const raw = Math.max(v, 1) / 4;
  const exp = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * exp).find((c) => c >= raw && Number.isInteger(c)) ?? 10 * exp;
  const s = Math.max(1, step);
  const max = Math.max(s, Math.ceil(v / s) * s);
  const ticks: number[] = [];
  for (let t = 0; t <= max + 1e-9; t += s) ticks.push(t);
  return { max, ticks };
}

function fmt(n: number): string {
  return new Intl.NumberFormat("en-US").format(n);
}

function fmtTick(n: number): string {
  if (n >= 10_000) return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);
  return fmt(n);
}

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

function Tip({ children, className, style, id }: { children: ReactNode; className?: string; style?: React.CSSProperties; id?: string }) {
  return (
    <div
      id={id}
      role="tooltip"
      className={cx("pointer-events-none absolute z-20 min-w-32 rounded-lg border border-line bg-surface px-3 py-2 text-xs shadow-lg", className)}
      style={style}
    >
      {children}
    </div>
  );
}

/** One report visual: a titled tile with a chart / table switch. Data refreshing keeps the frame and dims the body. */
export function ChartFrame({
  title,
  subtitle,
  table,
  children,
  empty,
  busy,
  actions,
  footer,
  className,
}: {
  title: string;
  subtitle?: ReactNode;
  table?: ReactNode;
  children: ReactNode;
  empty?: boolean;
  busy?: boolean;
  actions?: ReactNode;
  footer?: ReactNode;
  className?: string;
}) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={cx("flex min-w-0 flex-col rounded-xl border border-line bg-surface shadow-card", className)} aria-busy={busy || undefined}>
      <div className="flex items-start justify-between gap-3 px-4 pt-3.5">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold text-ink">{title}</h2>
          {subtitle && <p className="mt-0.5 text-xs text-ink-2">{subtitle}</p>}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {actions}
          {!empty && table && (
            <button
              type="button"
              onClick={() => setAsTable((t) => !t)}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-ink-2 hover:bg-surface-2 hover:text-ink"
              aria-pressed={asTable}
              title={asTable ? "Show as a chart" : "Show as a table"}
            >
              {asTable ? <BarChart3 className="size-3.5" aria-hidden /> : <TableIcon className="size-3.5" aria-hidden />}
              {asTable ? "Chart" : "Table"}
            </button>
          )}
        </div>
      </div>
      <div className={cx("min-w-0 flex-1 px-4 pb-4 pt-3 transition-opacity duration-200", busy && "opacity-55")}>{asTable ? table : children}</div>
      {footer && <div className="border-t border-line px-4 py-2.5 text-xs">{footer}</div>}
    </section>
  );
}

/** A plain data table for a chart's table view. */
export function DataTable({ head, rows, align }: { head: string[]; rows: ReactNode[][]; align?: ("left" | "right")[] }) {
  return (
    <div className="max-h-80 overflow-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-ink-2">
            {head.map((h, i) => (
              <th key={h} className={cx("py-1 pr-2 font-medium", align?.[i] === "right" && "pr-0 text-right")}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="tnum">
          {rows.map((r, ri) => (
            <tr key={ri} className="border-t border-line">
              {r.map((c, i) => (
                <td key={i} className={cx("py-1 pr-2", align?.[i] === "right" && "pr-0 text-right")}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export interface LegendItem {
  key: string;
  label: string;
  color: string;
}

/** Legend: a swatch beside text in text colour. With onPick, each entry also filters the report. */
export function Legend({ items, active, onPick, pickHint }: { items: LegendItem[]; active?: string | null; onPick?: (key: string) => void; pickHint?: string }) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
      {items.map((it) => {
        const dim = !!active && active !== it.key;
        const body = (
          <>
            <span className="size-2.5 shrink-0 rounded-[3px]" style={{ background: it.color }} aria-hidden />
            {it.label}
          </>
        );
        return (
          <li key={it.key} className={cx("transition-opacity", dim && "opacity-45")}>
            {onPick ? (
              <button
                type="button"
                onClick={() => onPick(it.key)}
                aria-pressed={active === it.key}
                title={pickHint}
                className="-mx-1 inline-flex items-center gap-1.5 rounded px-1 py-0.5 hover:bg-surface-2 hover:text-ink"
              >
                {body}
              </button>
            ) : (
              <span className="inline-flex items-center gap-1.5">{body}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function YGrid({ ticks, max, height, showLabels = true }: { ticks: number[]; max: number; height: number; showLabels?: boolean }) {
  return (
    <div className="absolute inset-x-0 top-0" style={{ height }} aria-hidden>
      {ticks.map((t) => (
        <div key={t} className="absolute inset-x-0 flex items-center" style={{ bottom: `${(t / max) * 100}%` }}>
          <span className={cx("tnum w-9 shrink-0 -translate-y-px pr-2 text-right text-[11px] leading-none text-ink-2", !showLabels && "invisible")}>{fmtTick(t)}</span>
          <div className={cx("h-px flex-1", t === 0 ? "bg-[var(--axis)]" : "bg-[var(--grid)]")} />
        </div>
      ))}
    </div>
  );
}

/** Show every k-th axis label so labels keep about 64px each at the chart's current width. */
function labelStep(n: number, width: number): number {
  const fit = width > 0 ? Math.max(2, Math.floor((width - 36) / 64)) : 7;
  return n > fit ? Math.ceil(n / fit) : 1;
}

function tipShift(i: number, n: number): string {
  return i > n * 0.7 ? "-90%" : i < n * 0.3 ? "-10%" : "-50%";
}

export interface ColumnDatum {
  key: string;
  label: string; // axis label (short)
  title: string; // tooltip title (full)
  value: number;
  extra?: string; // secondary line in tooltip
  color?: string; // per-column colour (ordinal buckets); defaults to --series-1
}

/** Columns for one series. With `labels`, every column carries its value on the cap and the axis keeps only its baseline. */
export function ColumnChart({ data, unit, height = 180, labels = false }: { data: ColumnDatum[]; unit: string; height?: number; labels?: boolean }) {
  const [hover, setHover] = useState<number | null>(null);
  const scale = niceScale(Math.max(0, ...data.map((d) => d.value)));
  const max = scale.max;
  const ticks = labels ? [0] : scale.ticks;
  const [box, width] = useWidth<HTMLDivElement>();
  const labelEvery = labelStep(data.length, width); // counted back from the newest column, so it is always labelled
  const narrow = width > 0 && (width - 36) / data.length < 40; // then the last label ends at the plot's edge
  const id = useId();
  const top = labels ? 18 : 0;
  return (
    <div ref={box} className="relative select-none" style={{ height: height + 22 + top }}>
      <div className="absolute inset-x-0" style={{ top }}>
        <YGrid ticks={ticks} max={max} height={height} showLabels={!labels} />
      </div>
      <div className="absolute bottom-[22px] left-9 right-0 flex items-end" style={{ height }} role="list" aria-label={`Chart: ${unit}`}>
        {data.map((d, i) => {
          const h = max ? (d.value / max) * height : 0;
          return (
            <div
              key={d.key}
              role="listitem"
              tabIndex={0}
              aria-describedby={hover === i ? `${id}-tip` : undefined}
              aria-label={`${d.title}: ${fmt(d.value)} ${unit}`}
              onPointerEnter={() => setHover(i)}
              onPointerLeave={() => setHover((x) => (x === i ? null : x))}
              onFocus={() => setHover(i)}
              onBlur={() => setHover((x) => (x === i ? null : x))}
              className="relative flex h-full flex-1 items-end justify-center px-[1px] outline-none"
            >
              <div
                className={cx("w-full max-w-6 rounded-t-[4px] transition-opacity", hover !== null && hover !== i && "opacity-55")}
                style={{ height: Math.max(h, d.value > 0 ? 2 : 0), background: d.color ?? "var(--series-1)" }}
              />
              {labels && (
                <span className="tnum absolute text-xs font-medium text-ink" style={{ bottom: h + 4 }}>
                  {fmtTick(d.value)}
                </span>
              )}
              {(data.length - 1 - i) % labelEvery === 0 && (
                <span className={cx("absolute -bottom-[20px] whitespace-nowrap text-[11px] text-ink-2", i === data.length - 1 && narrow && "right-0")}>{d.label}</span>
              )}
              {hover === i && (
                <Tip id={`${id}-tip`} style={{ bottom: Math.min(h + (labels ? 24 : 8), height - 10), left: "50%", transform: `translateX(${tipShift(i, data.length)})` }}>
                  <div className="tnum text-sm font-semibold text-ink">
                    {fmt(d.value)} <span className="font-normal text-ink-2">{unit}</span>
                  </div>
                  <div className="text-ink-2">{d.title}</div>
                  {d.extra && <div className="text-ink-2">{d.extra}</div>}
                </Tip>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export interface StackDatum {
  key: string;
  label: string;
  title: string;
  values: Record<string, number>;
  extra?: string;
}

/** Stacked columns: one column per period, one block per series, a 2px surface gap between blocks. */
export function StackedColumnChart({ data, series, unit, height = 200 }: { data: StackDatum[]; series: LegendItem[]; unit: string; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const totals = data.map((d) => series.reduce((a, s) => a + (d.values[s.key] ?? 0), 0));
  const { max, ticks } = niceScale(Math.max(0, ...totals));
  const [box, width] = useWidth<HTMLDivElement>();
  const labelEvery = labelStep(data.length, width); // counted back from the newest column, so it is always labelled
  const narrow = width > 0 && (width - 36) / data.length < 40; // then the last label ends at the plot's edge
  const id = useId();
  return (
    <div ref={box} className="relative select-none" style={{ height: height + 22 }}>
      <YGrid ticks={ticks} max={max} height={height} />
      <div className="absolute bottom-[22px] left-9 right-0 flex items-end" style={{ height }} role="list" aria-label={`Chart: ${unit} by ${series.map((s) => s.label).join(", ")}`}>
        {data.map((d, i) => {
          const parts = series.map((s) => ({ ...s, v: d.values[s.key] ?? 0 })).filter((p) => p.v > 0);
          const total = totals[i];
          const h = max ? (total / max) * height : 0;
          return (
            <div
              key={d.key}
              role="listitem"
              tabIndex={0}
              aria-describedby={hover === i ? `${id}-tip` : undefined}
              aria-label={`${d.title}: ${fmt(total)} ${unit}${parts.length ? ` (${parts.map((p) => `${p.label} ${fmt(p.v)}`).join(", ")})` : ""}`}
              onPointerEnter={() => setHover(i)}
              onPointerLeave={() => setHover((x) => (x === i ? null : x))}
              onFocus={() => setHover(i)}
              onBlur={() => setHover((x) => (x === i ? null : x))}
              className="relative flex h-full flex-1 items-end justify-center px-[1px] outline-none"
            >
              <div
                className={cx("flex w-full max-w-6 flex-col-reverse transition-opacity", hover !== null && hover !== i && "opacity-55")}
                style={{ height: total > 0 ? Math.max(h, 2) : 0 }}
              >
                {parts.map((p, pi) => (
                  <div
                    key={p.key}
                    className={cx("w-full shrink-0 box-border", pi === parts.length - 1 && "rounded-t-[4px]")}
                    style={{
                      height: total ? `${(p.v / total) * 100}%` : 0,
                      minHeight: pi > 0 ? 3 : 1,
                      background: p.color,
                      borderBottom: pi > 0 ? "2px solid var(--surface)" : undefined, // the gap to the block below
                    }}
                  />
                ))}
              </div>
              {(data.length - 1 - i) % labelEvery === 0 && (
                <span className={cx("absolute -bottom-[20px] whitespace-nowrap text-[11px] text-ink-2", i === data.length - 1 && narrow && "right-0")}>{d.label}</span>
              )}
              {hover === i && (
                <Tip id={`${id}-tip`} style={{ bottom: Math.min(h + 8, height - 10), left: "50%", transform: `translateX(${tipShift(i, data.length)})` }}>
                  <div className="tnum text-sm font-semibold text-ink">
                    {fmt(total)} <span className="font-normal text-ink-2">{unit}</span>
                  </div>
                  <div className="mb-1 text-ink-2">{d.title}</div>
                  {series.map((s) => (
                    <div key={s.key} className="flex items-center gap-1.5 text-ink-2">
                      <span className="size-2 rounded-[2px]" style={{ background: s.color }} aria-hidden />
                      <span className="flex-1">{s.label}</span>
                      <span className="tnum text-ink">{fmt(d.values[s.key] ?? 0)}</span>
                    </div>
                  ))}
                  {d.extra && <div className="mt-1 text-ink-2">{d.extra}</div>}
                </Tip>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export interface BarDatum {
  key: string;
  label: ReactNode;
  value: number;
  tooltip?: string;
  extra?: string;
}

/** Ranked horizontal bars for one series; the value sits at the bar's tip. */
export function BarList({ data, unit, color = "var(--series-1)", labelWidth = "13rem" }: { data: BarDatum[]; unit: string; color?: string; labelWidth?: string }) {
  const [hover, setHover] = useState<string | null>(null);
  const max = Math.max(1, ...data.map((d) => d.value));
  return (
    <ul className="space-y-2.5">
      {data.map((d) => (
        <li
          key={d.key}
          tabIndex={0}
          onPointerEnter={() => setHover(d.key)}
          onPointerLeave={() => setHover((x) => (x === d.key ? null : x))}
          onFocus={() => setHover(d.key)}
          onBlur={() => setHover((x) => (x === d.key ? null : x))}
          aria-label={`${d.tooltip ?? d.key}: ${fmt(d.value)} ${unit}`}
          className="relative grid items-center gap-3 outline-none"
          style={{ gridTemplateColumns: `minmax(0,${labelWidth}) 1fr` }}
        >
          <div className="min-w-0 truncate text-xs text-ink">{d.label}</div>
          <div className="flex min-w-0 items-center gap-2">
            <div
              className={cx("h-2.5 rounded-r-[4px] transition-opacity", hover && hover !== d.key && "opacity-55")}
              style={{ width: `${Math.max((d.value / max) * 88, 1.5)}%`, background: color }}
            />
            <span className="tnum shrink-0 text-xs text-ink-2">{fmt(d.value)}</span>
          </div>
          {hover === d.key && (d.tooltip || d.extra) && (
            <Tip className="max-w-xs" style={{ left: `calc(${labelWidth} + 0.75rem)`, top: "1.25rem" }}>
              <div className="tnum text-sm font-semibold text-ink">
                {fmt(d.value)} <span className="font-normal text-ink-2">{unit}</span>
              </div>
              {d.tooltip && <div className="text-ink-2">{d.tooltip}</div>}
              {d.extra && <div className="text-ink-2">{d.extra}</div>}
            </Tip>
          )}
        </li>
      ))}
    </ul>
  );
}

export interface Part {
  key: string;
  label: string;
  value: number;
  color: string;
  /** Label colour inside the block, chosen by the fill's luminance: the same two in both modes. */
  ink: "white" | "dark";
  icon?: ReactNode;
  href?: string;
}

/** Tall segmented bar (28px): one whole split into parts, each block printing its share where it fits.
    The legend beneath names the parts in block order, with their counts. */
export function SegmentedBar({ parts, unit, label }: { parts: Part[]; unit: string; label: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<string | null>(null);
  const total = parts.reduce((a, p) => a + p.value, 0);
  const shown = parts.filter((p) => p.value > 0);
  const share = (v: number) => (total ? v / total : 0);
  const pctText = (v: number) => {
    const s = share(v) * 100;
    return s > 0 && s < 1 ? "<1%" : `${Math.round(s)}%`;
  };
  return (
    <div>
      <div
        ref={ref}
        className="flex h-7 w-full gap-[2px]"
        role="list"
        aria-label={`${label}: ${shown.map((p) => `${p.label} ${fmt(p.value)} (${pctText(p.value)})`).join(", ") || "none"}`}
      >
        {total === 0 && <div className="h-full w-full rounded-[4px] bg-surface-3" aria-hidden />}
        {shown.map((p) => {
          const fits = share(p.value) * width >= 40;
          return (
            <div
              key={p.key}
              role="listitem"
              tabIndex={0}
              aria-label={`${p.label}: ${fmt(p.value)} ${unit}, ${pctText(p.value)}`}
              onPointerEnter={() => setHover(p.key)}
              onPointerLeave={() => setHover((x) => (x === p.key ? null : x))}
              onFocus={() => setHover(p.key)}
              onBlur={() => setHover((x) => (x === p.key ? null : x))}
              className={cx("relative flex min-w-[3px] items-center rounded-[4px] px-2 outline-none transition-opacity", hover && hover !== p.key && "opacity-60")}
              style={{ flexGrow: p.value, flexBasis: 0, background: p.color }}
            >
              {fits && (
                <span className="tnum text-xs font-semibold" style={{ color: p.ink === "white" ? "#ffffff" : NEAR_BLACK }}>
                  {pctText(p.value)}
                </span>
              )}
              {hover === p.key && (
                <Tip style={{ bottom: "calc(100% + 6px)", left: 0 }}>
                  <div className="tnum text-sm font-semibold text-ink">
                    {fmt(p.value)} <span className="font-normal text-ink-2">{unit}</span>
                  </div>
                  <div className="text-ink-2">
                    {p.label} · {pctText(p.value)}
                  </div>
                </Tip>
              )}
            </div>
          );
        })}
      </div>
      <ul className="mt-3 grid gap-1.5">
        {parts.map((p) => {
          const row = (
            <>
              <span className="size-2.5 shrink-0 rounded-[3px]" style={{ background: p.color }} aria-hidden />
              {p.icon}
              <span className="flex-1 truncate">{p.label}</span>
              <span className="tnum text-ink">{fmt(p.value)}</span>
            </>
          );
          return (
            <li key={p.key} className="text-xs text-ink-2">
              {p.href ? (
                <Link href={p.href} className="-mx-1.5 flex items-center gap-1.5 rounded-md px-1.5 py-0.5 hover:bg-surface-2 hover:text-ink">
                  {row}
                </Link>
              ) : (
                <div className="flex items-center gap-1.5 py-0.5">{row}</div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Sparkline: the trend in a quiet step of the accent ramp, the current period marked in the accent. */
export function Sparkline({ values, labels, unit, height = 34 }: { values: number[]; labels: string[]; unit: string; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const n = values.length;
  if (n < 2) return <div style={{ height }} aria-hidden />;
  const max = Math.max(1, ...values);
  const x = (i: number) => (i / (n - 1)) * 100;
  const y = (v: number) => 100 - (v / max) * 88 - 4;
  const line = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(" ");
  const area = `${line} L100,100 L0,100 Z`;
  const at = hover ?? n - 1;
  return (
    <div
      className="relative"
      style={{ height }}
      onPointerMove={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        setHover(Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left) / r.width) * (n - 1)))));
      }}
      onPointerLeave={() => setHover(null)}
      role="img"
      aria-label={`Trend: ${labels[0]} to ${labels[n - 1]}, latest ${fmt(values[n - 1])} ${unit}, highest ${fmt(Math.max(...values))}`}
    >
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 h-full w-full overflow-visible" aria-hidden>
        <path d={area} fill="var(--ord-3)" opacity="0.12" />
        <path d={line} fill="none" stroke="var(--ord-2)" strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round" />
      </svg>
      <span
        className="absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-surface"
        style={{ left: `${x(at)}%`, top: `${y(values[at])}%`, background: "var(--accent)" }}
        aria-hidden
      />
      {hover !== null && (
        <Tip className="min-w-0 whitespace-nowrap px-2 py-1" style={{ bottom: "100%", left: `${x(at)}%`, transform: `translateX(${tipShift(at, n)})` }}>
          <span className="tnum font-semibold text-ink">{fmt(values[at])}</span> <span className="text-ink-2">{labels[at]}</span>
        </Tip>
      )}
    </div>
  );
}

export interface Delta {
  current: number;
  previous: number;
  period: string; // "previous 30 days"
}

function DeltaLine({ d }: { d: Delta }) {
  const diff = d.current - d.previous;
  const Icon = diff > 0 ? ArrowUpRight : diff < 0 ? ArrowDownRight : Minus;
  const rel = d.previous > 0 ? ` (${diff >= 0 ? "+" : "−"}${Math.round((Math.abs(diff) / d.previous) * 100)}%)` : "";
  return (
    <div className="text-xs leading-snug text-ink-2" title={`${fmt(d.previous)} in the ${d.period}`}>
      <Icon className="-mt-0.5 mr-0.5 inline size-3.5" aria-hidden />
      <span className="tnum font-medium text-ink">{diff === 0 ? "No change" : `${diff > 0 ? "+" : "−"}${fmt(Math.abs(diff))}${rel}`}</span> vs {d.period}
    </div>
  );
}

/** Report card for one figure: label, value, an optional comparison with a named period, and a trend or meter. */
export function KpiCard({
  label,
  value,
  hint,
  icon,
  tint = "accent",
  delta,
  trend,
  meter,
  href,
  className,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon?: ReactNode;
  tint?: "accent" | "coral" | "sky" | "peach";
  delta?: Delta | null;
  trend?: { values: number[]; labels: string[]; unit: string } | null;
  meter?: { value: number; label: string } | null;
  href?: string;
  className?: string;
}) {
  const chip = {
    accent: "bg-accent-soft text-accent-ink",
    coral: "bg-coral-soft text-coral-ink",
    sky: "bg-sky-soft text-accent-ink",
    peach: "bg-peach-soft text-coral-ink",
  }[tint];
  const body = (
    <>
      <div className="flex items-center gap-2">
        {icon && <span className={cx("inline-flex size-7 shrink-0 items-center justify-center rounded-lg", chip)}>{icon}</span>}
        <span className="text-xs font-medium text-ink-2">{label}</span>
      </div>
      <div className="mt-2 text-[28px] font-semibold leading-none tracking-tight text-ink">{value}</div>
      <div className="mt-2 min-h-4">{delta ? <DeltaLine d={delta} /> : hint ? <div className="text-xs leading-snug text-ink-2">{hint}</div> : null}</div>
      {delta && hint && <div className="mt-0.5 text-xs leading-snug text-ink-2">{hint}</div>}
      {trend && trend.values.length > 1 && (
        <div className="mt-auto pt-2">
          <Sparkline values={trend.values} labels={trend.labels} unit={trend.unit} />
        </div>
      )}
      {meter && (
        <div className="mt-auto pt-3" title={meter.label}>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--ord-1)]/35" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(meter.value * 100)} aria-label={meter.label}>
            <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(0, Math.min(1, meter.value)) * 100}%` }} />
          </div>
        </div>
      )}
    </>
  );
  const cls = cx("flex min-w-0 flex-col rounded-xl border border-line bg-surface px-4 py-3.5 shadow-card", className);
  return href ? (
    <Link href={href} className={cx(cls, "transition-colors hover:border-line-strong")}>
      {body}
    </Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}

/** Kept for pages that show a single figure without a trend. */
export function StatTile({ label, value, hint, icon }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="rounded-xl border border-line bg-surface px-4 py-3 shadow-card">
      <div className="flex items-center gap-1.5 text-xs text-ink-2">
        {icon}
        {label}
      </div>
      <div className="mt-1 text-2xl font-semibold tracking-tight text-ink">{value}</div>
      {hint && <div className="mt-0.5 text-xs text-ink-2">{hint}</div>}
    </div>
  );
}
