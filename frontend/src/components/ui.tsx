"use client";

import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleDashed,
  CircleSlash,
  Clock3,
  Info,
  Loader2,
  ShieldCheck,
  X,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { forwardRef } from "react";
import type { DocumentStatus, RecordStatus, Severity } from "@/lib/types";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

type Variant = "primary" | "secondary" | "ghost" | "danger" | "good";
const VARIANTS: Record<Variant, string> = {
  primary: "bg-accent text-white hover:bg-accent-hover border border-transparent shadow-sm shadow-accent/20",
  secondary: "bg-surface text-ink border border-line-strong/80 hover:bg-surface-2 shadow-sm",
  ghost: "bg-transparent text-ink-2 hover:text-ink hover:bg-surface-2 border border-transparent",
  danger: "bg-surface text-bad-ink border border-line-strong/80 hover:bg-bad-soft shadow-sm",
  good: "bg-good-ink text-white hover:opacity-90 border border-transparent shadow-sm",
};

export const Button = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "md"; loading?: boolean; icon?: ReactNode }
>(function Button({ variant = "secondary", size = "md", loading, icon, className, children, disabled, ...rest }, ref) {
  return (
    <button
      ref={ref}
      disabled={disabled || loading}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors select-none",
        "disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap",
        size === "sm" ? "h-7 rounded-md px-2.5 text-xs" : "h-9 px-3.5 text-sm",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    >
      {loading ? <Loader2 className="size-4 animate-spin" aria-hidden /> : icon}
      {children}
    </button>
  );
});

export function Card({ className, children, ...rest }: { className?: string; children: ReactNode } & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cx("rounded-xl border border-line bg-surface shadow-card", className)} {...rest}>
      {children}
    </div>
  );
}

export function CardHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3.5">
      <div className="min-w-0">
        <h2 className="text-sm font-semibold text-ink">{title}</h2>
        {subtitle && <p className="mt-0.5 text-xs text-ink-2">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function PageHeader({ title, subtitle, actions, back }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode; back?: { href: string; label: string } }) {
  return (
    <div className="mb-5">
      {back && (
        <Link href={back.href} className="mb-2 inline-flex items-center gap-1 text-xs text-ink-2 hover:text-ink">
          <ChevronLeft className="size-3.5" aria-hidden /> {back.label}
        </Link>
      )}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="truncate text-[22px] font-semibold tracking-tight text-ink">{title}</h1>
          {subtitle && <div className="mt-1 text-sm text-ink-2">{subtitle}</div>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </div>
  );
}

type Tone = "good" | "warn" | "bad" | "info" | "neutral" | "accent";
const TONES: Record<Tone, { box: string; icon: string }> = {
  good: { box: "bg-good-soft text-ink", icon: "text-good" },
  warn: { box: "bg-warn-soft text-ink", icon: "text-warn" },
  bad: { box: "bg-bad-soft text-ink", icon: "text-bad" },
  info: { box: "bg-info-soft text-ink", icon: "text-info" },
  accent: { box: "bg-accent-soft text-ink", icon: "text-accent-ink" },
  neutral: { box: "bg-surface-2 text-ink-2", icon: "text-ink-3" },
};

export function Badge({ tone = "neutral", icon, children, className, title }: { tone?: Tone; icon?: ReactNode; children: ReactNode; className?: string; title?: string }) {
  const t = TONES[tone];
  return (
    <span title={title} className={cx("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap", t.box, className)}>
      {icon && <span className={cx("inline-flex", t.icon)}>{icon}</span>}
      {children}
    </span>
  );
}

const DOC_STATUS: Record<DocumentStatus, { tone: Tone; label: string; icon: ReactNode }> = {
  queued: { tone: "neutral", label: "Queued", icon: <Clock3 className="size-3.5" aria-hidden /> },
  processing: { tone: "info", label: "Processing", icon: <Loader2 className="size-3.5 animate-spin" aria-hidden /> },
  completed: { tone: "good", label: "Completed", icon: <CheckCircle2 className="size-3.5" aria-hidden /> },
  needs_review: { tone: "warn", label: "Needs review", icon: <AlertTriangle className="size-3.5" aria-hidden /> },
  failed: { tone: "bad", label: "Failed", icon: <XCircle className="size-3.5" aria-hidden /> },
};

export function DocStatusBadge({ status, stage }: { status: DocumentStatus; stage?: string }) {
  const s = DOC_STATUS[status] ?? DOC_STATUS.queued;
  const label = status === "queued" && stage === "retry_scheduled" ? "Retrying" : s.label;
  return (
    <Badge tone={s.tone} icon={s.icon}>
      {label}
    </Badge>
  );
}

const REC_STATUS: Record<RecordStatus, { tone: Tone; label: string; icon: ReactNode }> = {
  valid: { tone: "good", label: "Valid", icon: <CheckCircle2 className="size-3.5" aria-hidden /> },
  needs_review: { tone: "warn", label: "Needs review", icon: <AlertTriangle className="size-3.5" aria-hidden /> },
  approved: { tone: "accent", label: "Approved", icon: <ShieldCheck className="size-3.5" aria-hidden /> },
  rejected: { tone: "neutral", label: "Rejected", icon: <CircleSlash className="size-3.5" aria-hidden /> },
};

export function RecordStatusBadge({ status }: { status: RecordStatus }) {
  const s = REC_STATUS[status] ?? REC_STATUS.needs_review;
  return (
    <Badge tone={s.tone} icon={s.icon}>
      {s.label}
    </Badge>
  );
}

export function SeverityIcon({ severity, className }: { severity: Severity; className?: string }) {
  if (severity === "error") return <XCircle className={cx("size-4 shrink-0 text-bad", className)} aria-label="Error" />;
  if (severity === "warning") return <AlertTriangle className={cx("size-4 shrink-0 text-warn", className)} aria-label="Warning" />;
  return <Info className={cx("size-4 shrink-0 text-info", className)} aria-label="Info" />;
}

export function ProgressBar({ value, tone = "accent", className, label }: { value: number; tone?: "accent" | "good" | "bad" | "warn"; className?: string; label?: string }) {
  const v = Math.max(0, Math.min(1, value));
  const fill = { accent: "bg-accent", good: "bg-good", bad: "bg-bad", warn: "bg-warn" }[tone];
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(v * 100)}
      aria-label={label}
      className={cx("h-1.5 w-full overflow-hidden rounded-full bg-surface-3", className)}
    >
      <div className={cx("h-full rounded-full transition-[width] duration-500", fill)} style={{ width: `${v * 100}%` }} />
    </div>
  );
}

/** Confidence meter: the fill carries severity, the track is a lighter step. */
export function Confidence({ value, showLabel = true }: { value: number; showLabel?: boolean }) {
  const v = Math.max(0, Math.min(1, value || 0));
  const tone = v >= 0.85 ? "bg-good" : v >= 0.6 ? "bg-warn" : "bg-bad";
  const word = v >= 0.85 ? "High" : v >= 0.6 ? "Medium" : "Low";
  return (
    <span className="inline-flex items-center gap-1.5" title={`${word} confidence (${Math.round(v * 100)}%)`}>
      <span className="relative h-1.5 w-10 overflow-hidden rounded-full bg-surface-3" aria-hidden>
        <span className={cx("absolute inset-y-0 left-0 rounded-full", tone)} style={{ width: `${Math.max(v * 100, 6)}%` }} />
      </span>
      {showLabel && <span className="tnum text-xs text-ink-2">{Math.round(v * 100)}%</span>}
      <span className="sr-only">{word} confidence</span>
    </span>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cx("size-5 animate-spin text-ink-3", className)} aria-label="Loading" />;
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-16 text-sm text-ink-2">
      <Spinner /> {label}
    </div>
  );
}

export function EmptyState({ icon, title, children, action }: { icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
      <div className="mb-3 text-ink-3">{icon ?? <CircleDashed className="size-8" aria-hidden />}</div>
      <p className="text-sm font-medium text-ink">{title}</p>
      {children && <div className="mt-1 max-w-md text-sm text-ink-2">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <div role="alert" className="flex items-start gap-2 rounded-lg border border-bad/30 bg-bad-soft px-3 py-2 text-sm text-ink">
      <XCircle className="mt-0.5 size-4 shrink-0 text-bad" aria-hidden />
      <span>{msg}</span>
    </div>
  );
}

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: { value: T; label: ReactNode; count?: number }[] }) {
  return (
    <div role="tablist" className="flex gap-1 border-b border-line">
      {items.map((it) => (
        <button
          key={it.value}
          role="tab"
          aria-selected={value === it.value}
          onClick={() => onChange(it.value)}
          className={cx(
            "-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm transition-colors",
            value === it.value ? "border-accent font-medium text-ink" : "border-transparent text-ink-2 hover:text-ink",
          )}
        >
          {it.label}
          {it.count !== undefined && <span className="tnum rounded-full bg-surface-3 px-1.5 text-xs text-ink-2">{it.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function Pagination({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (total <= pageSize) return <div className="px-4 py-2.5 text-xs text-ink-2">{total} item{total === 1 ? "" : "s"}</div>;
  const from = (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="flex items-center justify-between border-t border-line px-4 py-2.5 text-xs text-ink-2">
      <span className="tnum">
        {from}–{to} of {total}
      </span>
      <div className="flex items-center gap-1">
        <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page" icon={<ChevronLeft className="size-4" />} />
        <span className="tnum px-1">
          {page} / {pages}
        </span>
        <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page" icon={<ChevronRight className="size-4" />} />
      </div>
    </div>
  );
}

export function Select({ value, onChange, options, label, className }: { value: string; onChange: (v: string) => void; options: { value: string; label: string }[]; label: string; className?: string }) {
  return (
    <label className={cx("inline-flex items-center", className)}>
      <span className="sr-only">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-9 rounded-lg border border-line-strong/80 bg-surface px-2.5 pr-8 text-sm text-ink shadow-sm"
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

export function TextInput(props: React.InputHTMLAttributes<HTMLInputElement> & { label?: string }) {
  const { label, className, ...rest } = props;
  return (
    <input
      aria-label={label}
      className={cx(
        "h-9 rounded-lg border border-line-strong/80 bg-surface px-3 text-sm text-ink shadow-sm placeholder:text-ink-3",
        className,
      )}
      {...rest}
    />
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="rounded border border-line bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-ink-2">{children}</kbd>;
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div>
      <div className="text-xs text-ink-2">{label}</div>
      <div className="mt-0.5 text-sm font-medium text-ink">{value}</div>
      {hint && <div className="text-xs text-ink-3">{hint}</div>}
    </div>
  );
}

/** A row of toggle buttons: one choice from a few (a report slicer). */
export function Segmented<T extends string>({
  label,
  value,
  onChange,
  options,
  disabled,
}: {
  label: string;
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: string; swatch?: string; title?: string }[];
  disabled?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap items-center gap-0.5 rounded-lg border border-line bg-surface-2 p-0.5">
      {options.map((o) => {
        const on = value === o.value;
        return (
          <button
            key={o.value}
            type="button"
            aria-pressed={on}
            title={o.title}
            disabled={disabled}
            onClick={() => onChange(o.value)}
            className={cx(
              "inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-50",
              on ? "bg-surface text-ink shadow-sm ring-1 ring-line-strong/60" : "text-ink-2 hover:bg-surface/70 hover:text-ink",
            )}
          >
            {o.swatch && <span className="size-2 shrink-0 rounded-full" style={{ background: o.swatch }} aria-hidden />}
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

/** The filters a list was opened with (for example from the dashboard), each removable. */
export function FilterChips({ items, onClearAll }: { items: { key: string; label: string; onClear: () => void }[]; onClearAll?: () => void }) {
  if (items.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      <span className="text-ink-2">Filtered by</span>
      {items.map((it) => (
        <span key={it.key} className="inline-flex items-center gap-0.5 rounded-full bg-accent-soft py-0.5 pl-2.5 pr-1 font-medium text-ink">
          {it.label}
          <button type="button" onClick={it.onClear} aria-label={`Remove filter: ${it.label}`} className="rounded-full p-0.5 text-ink-2 hover:bg-surface hover:text-ink">
            <X className="size-3" aria-hidden />
          </button>
        </span>
      ))}
      {onClearAll && items.length > 1 && (
        <button type="button" onClick={onClearAll} className="ml-1 text-accent-ink hover:underline">
          Clear all
        </button>
      )}
    </div>
  );
}
