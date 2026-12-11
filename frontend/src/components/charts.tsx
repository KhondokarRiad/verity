"use client";

import { BarChart3, Table as TableIcon } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { cx } from "./ui";

/* Charts follow the dataviz method: thin marks (<=24px) with 4px rounded data-ends
   anchored to a square baseline, hairline recessive grid, per-mark hover/focus
   tooltips (value first), text in text tokens only, and a table view for every chart. */

function niceMax(v: number): number {
  if (v <= 4) return 4;
  const exp = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 2.5, 4, 5, 10]) {
    if (m * exp >= v) return m * exp;
  }
  return 10 * exp;
}

function fmtTick(n: number): string {
  if (n >= 10_000) return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);
  return new Intl.NumberFormat("en-US").format(n);
}

export function ChartFrame({ title, subtitle, table, children, empty }: { title: string; subtitle?: ReactNode; table: ReactNode; children: ReactNode; empty?: boolean }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className="rounded-lg border border-line bg-surface">
      <div className="flex items-start justify-between gap-3 px-4 pt-3">
        <div>
          <h2 className="text-sm font-semibold text-ink">{title}</h2>
          {subtitle && <p className="mt-0.5 text-xs text-ink-2">{subtitle}</p>}
        </div>
        {!empty && (
          <button
            onClick={() => setAsTable((t) => !t)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-ink-2 hover:bg-surface-2 hover:text-ink"
            aria-pressed={asTable}
          >
            {asTable ? <BarChart3 className="size-3.5" aria-hidden /> : <TableIcon className="size-3.5" aria-hidden />}
            {asTable ? "Chart" : "Table"}
          </button>
        )}
      </div>
      <div className="px-4 pb-4 pt-3">{asTable ? table : children}</div>
    </section>
  );
}

export interface ColumnDatum {
  key: string;
  label: string; // axis label (short)
  title: string; // tooltip title (full)
  value: number;
  extra?: string; // secondary line in tooltip
}

export function ColumnChart({ data, unit, height = 180 }: { data: ColumnDatum[]; unit: string; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = niceMax(Math.max(0, ...data.map((d) => d.value)));
  const ticks = [0, max / 4, max / 2, (3 * max) / 4, max];
  const labelEvery = data.length > 10 ? Math.ceil(data.length / 7) : 1;
  const id = useId();
  return (
    <div className="relative select-none" style={{ height: height + 22 }}>
      {/* y grid + ticks */}
      <div className="absolute inset-x-0 top-0" style={{ height }} aria-hidden>
        {ticks.map((t) => (
          <div key={t} className="absolute inset-x-0 flex items-center" style={{ bottom: `${(t / max) * 100}%` }}>
            <span className="tnum w-9 shrink-0 -translate-y-px pr-2 text-right text-[11px] leading-none text-ink-2">{fmtTick(t)}</span>
            <div className={cx("h-px flex-1", t === 0 ? "bg-[var(--axis)]" : "bg-[var(--grid)]")} />
          </div>
        ))}
      </div>
      {/* columns */}
      <div className="absolute bottom-[22px] left-9 right-0 flex items-end" style={{ height }} role="list" aria-label={`Chart, ${unit} per day`}>
        {data.map((d, i) => {
          const h = max ? (d.value / max) * height : 0;
          return (
            <div
              key={d.key}
              role="listitem"
              tabIndex={0}
              aria-describedby={hover === i ? `${id}-tip` : undefined}
              aria-label={`${d.title}: ${d.value} ${unit}`}
              onPointerEnter={() => setHover(i)}
              onPointerLeave={() => setHover((x) => (x === i ? null : x))}
              onFocus={() => setHover(i)}
              onBlur={() => setHover((x) => (x === i ? null : x))}
              className="relative flex h-full flex-1 items-end justify-center px-[1px] outline-none"
            >
              <div
                className={cx("w-full max-w-6 rounded-t-[4px] transition-opacity", hover !== null && hover !== i && "opacity-60")}
                style={{ height: Math.max(h, d.value > 0 ? 2 : 0), background: "var(--series-1)" }}
              />
              {i % labelEvery === 0 && (
                <span className="tnum absolute -bottom-[20px] whitespace-nowrap text-[11px] text-ink-2">{d.label}</span>
              )}
              {hover === i && (
                <div
                  id={`${id}-tip`}
                  role="tooltip"
                  className="pointer-events-none absolute z-10 min-w-28 rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs shadow-lg"
                  style={{ bottom: Math.min(h + 8, height - 10), left: "50%", transform: `translateX(${i > data.length * 0.7 ? "-90%" : i < data.length * 0.3 ? "-10%" : "-50%"})` }}
                >
                  <div className="tnum text-sm font-semibold text-ink">
                    {d.value.toLocaleString("en-US")} <span className="font-normal text-ink-2">{unit}</span>
                  </div>
                  <div className="text-ink-2">{d.title}</div>
                  {d.extra && <div className="text-ink-3">{d.extra}</div>}
                </div>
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
}

export function BarList({ data, unit }: { data: BarDatum[]; unit: string }) {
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
          aria-label={`${d.tooltip ?? d.key}: ${d.value} ${unit}`}
          className="relative grid grid-cols-[minmax(0,13rem)_1fr] items-center gap-3 outline-none"
        >
          <div className="min-w-0 truncate text-xs text-ink">{d.label}</div>
          <div className="flex items-center gap-2">
            <div
              className={cx("h-2.5 rounded-r-[4px] transition-opacity", hover && hover !== d.key && "opacity-60")}
              style={{ width: `${Math.max((d.value / max) * 100, 1.5)}%`, background: "var(--series-1)" }}
            />
            <span className="tnum shrink-0 text-xs text-ink-2">{d.value.toLocaleString("en-US")}</span>
          </div>
          {hover === d.key && d.tooltip && (
            <div role="tooltip" className="pointer-events-none absolute left-[13.75rem] top-5 z-10 max-w-xs rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs shadow-lg">
              <div className="tnum text-sm font-semibold text-ink">
                {d.value.toLocaleString("en-US")} <span className="font-normal text-ink-2">{unit}</span>
              </div>
              <div className="text-ink-2">{d.tooltip}</div>
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

export function StatTile({ label, value, hint, icon }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="rounded-lg border border-line bg-surface px-4 py-3">
      <div className="flex items-center gap-1.5 text-xs text-ink-2">
        {icon}
        {label}
      </div>
      <div className="mt-1 text-2xl font-semibold tracking-tight text-ink">{value}</div>
      {hint && <div className="mt-0.5 text-xs text-ink-2">{hint}</div>}
    </div>
  );
}
