const CURRENCY_OK = /^[A-Z]{3}$/;

export function money(value: string | null | undefined, currency?: string | null): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  const decimals = (value.split(".")[1] ?? "").length;
  const digits = Math.max(2, Math.min(decimals, 4));
  if (currency && CURRENCY_OK.test(currency)) {
    try {
      return new Intl.NumberFormat("en-US", {
        style: "currency",
        currency,
        currencyDisplay: "code",
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      }).format(n).replace(/ /g, " ");
    } catch {
      /* unknown ISO code: fall through */
    }
  }
  return new Intl.NumberFormat("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n);
}

export function plainAmount(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 }).format(n);
}

export function compact(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (Math.abs(n) < 10_000) return new Intl.NumberFormat("en-US").format(n);
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Unambiguous date: 8 Apr 2024 (never 04/08/2024). */
export function date(iso: string | null | undefined): string {
  if (!iso) return "—";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return iso;
  return `${d} ${MONTHS[m - 1]} ${y}`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return iso;
  return `${t.getDate()} ${MONTHS[t.getMonth()]} ${t.getFullYear()}, ${String(t.getHours()).padStart(2, "0")}:${String(
    t.getMinutes(),
  ).padStart(2, "0")}`;
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return "—";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.round(s / 86400)} d ago`;
  return date(iso);
}

export function bytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
  const m = Math.floor(ms / 60_000);
  return `${m} min ${Math.round((ms % 60_000) / 1000)} s`;
}

export function pct(x: number | null | undefined, digits = 0): string {
  if (x === null || x === undefined) return "—";
  return `${(x * 100).toFixed(digits)}%`;
}

export const FIELD_LABELS: Record<string, string> = {
  invoice_number: "Invoice number",
  invoice_date: "Invoice date",
  due_date: "Due date",
  supplier_name: "Supplier",
  customer_name: "Customer",
  subtotal: "Subtotal",
  tax: "Tax",
  total: "Total",
  currency: "Currency",
  line_items: "Line items",
  line_items_total: "Line items total",
  status: "Status",
};

export function fieldLabel(f: string | null | undefined): string {
  if (!f) return "";
  return FIELD_LABELS[f] ?? f.replace(/_/g, " ");
}

export function humanize(s: string | null | undefined): string {
  if (!s) return "";
  const t = s.replace(/_/g, " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

export function fileKind(t: string): string {
  return { pdf: "PDF", image: "Image", xlsx: "Excel", xls: "Excel 97", csv: "CSV" }[t] ?? t.toUpperCase();
}

/** The dashboard's three kinds of file, in their fixed chart order (colour follows the kind, never its rank). */
export const KINDS = [
  { key: "pdf", label: "PDF", plural: "PDFs", color: "var(--series-1)" },
  { key: "image", label: "Image", plural: "Images", color: "var(--series-2)" },
  { key: "spreadsheet", label: "Spreadsheet", plural: "Spreadsheets", color: "var(--series-3)" },
] as const;

export function kindLabel(kind: string | null | undefined, plural = true): string {
  const k = KINDS.find((x) => x.key === kind);
  return k ? (plural ? k.plural : k.label) : "";
}

export function rangeLabel(days: number | null | undefined): string {
  if (!days) return "All time";
  if (days === 1) return "Today";
  if (days === 365) return "Last 12 months";
  return `Last ${days} days`;
}

/** Signed whole number: +3, −2, 0. */
export function signed(n: number): string {
  if (n === 0) return "0";
  return `${n > 0 ? "+" : "−"}${new Intl.NumberFormat("en-US").format(Math.abs(n))}`;
}
