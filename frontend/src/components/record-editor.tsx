"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, CircleSlash, Eye, Link2, Plus, RotateCcw, Save, ShieldCheck, Sparkles, Trash2, Undo2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { fieldLabel, humanize, money, plainAmount } from "@/lib/format";
import type { FieldMeta, Issue, RecordDetail } from "@/lib/types";
import { useToast } from "./toast";
import { Badge, Button, Confidence, cx, RecordStatusBadge, SeverityIcon } from "./ui";

export const HEADER_FIELDS = [
  "invoice_number",
  "invoice_date",
  "due_date",
  "supplier_name",
  "customer_name",
  "currency",
  "subtotal",
  "tax",
  "total",
] as const;
type FieldName = (typeof HEADER_FIELDS)[number];
const REQUIRED = new Set(["invoice_number", "invoice_date", "supplier_name", "total"]);
const AMOUNTS = new Set(["subtotal", "tax", "total"]);
const DATES = new Set(["invoice_date", "due_date"]);
const SEV_ORDER = { error: 0, warning: 1, info: 2 } as const;

type LineDraft = { description: string; quantity: string; unit_price: string; amount: string };

const SOURCE_LABEL: Record<string, string> = {
  heuristic: "Layout parser",
  llm: "AI",
  ensemble: "AI + parser agree",
  consensus: "AI + parser agree",
  ledger: "Spreadsheet cell",
  manual: "Corrected",
};

function sourceChip(meta?: FieldMeta) {
  if (!meta) return null;
  const s = meta.source;
  const tone = s === "manual" ? "accent" : s === "ensemble" || s === "consensus" ? "good" : "neutral";
  return (
    <Badge tone={tone} icon={s === "llm" || s === "ensemble" ? <Sparkles className="size-3" aria-hidden /> : undefined}>
      {SOURCE_LABEL[s] ?? humanize(s)}
    </Badge>
  );
}

function initialFields(r: RecordDetail): Record<FieldName, string> {
  const out = {} as Record<FieldName, string>;
  for (const f of HEADER_FIELDS) out[f] = r.fields[f]?.value ?? "";
  return out;
}

function initialLines(r: RecordDetail): LineDraft[] {
  return [...r.line_items]
    .sort((a, b) => a.position - b.position)
    .map((li) => ({ description: li.description, quantity: li.quantity ?? "", unit_price: li.unit_price ?? "", amount: li.amount ?? "" }));
}

function sameLines(a: LineDraft[], b: LineDraft[]) {
  return a.length === b.length && a.every((x, i) => x.description === b[i].description && num(x.quantity) === num(b[i].quantity) && num(x.unit_price) === num(b[i].unit_price) && num(x.amount) === num(b[i].amount));
}

function num(s: string): number | null {
  if (s === null || s === undefined || String(s).trim() === "") return null;
  const n = Number(String(s).replace(/,/g, ""));
  return Number.isFinite(n) ? Math.round(n * 10000) / 10000 : NaN;
}

export function RecordEditor({
  record,
  editable,
  activeField,
  onActivate,
}: {
  record: RecordDetail;
  editable: boolean;
  activeField: string | null;
  onActivate: (key: string | null) => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [fields, setFields] = useState(() => initialFields(record));
  const [lines, setLines] = useState<LineDraft[]>(() => initialLines(record));
  const [comment, setComment] = useState("");
  const [conflict, setConflict] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setFields(initialFields(record));
    setLines(initialLines(record));
    setConflict(null);
    setError(null);
  }, [record.id, record.version]); // eslint-disable-line react-hooks/exhaustive-deps

  const original = useMemo(() => initialFields(record), [record]);
  const changed = HEADER_FIELDS.filter((f) => (fields[f] ?? "").trim() !== (original[f] ?? "").trim());
  const linesChanged = !sameLines(lines, initialLines(record));
  const dirty = changed.length > 0 || linesChanged;
  const locked = record.status === "approved" || record.status === "rejected";
  const canWrite = editable && !locked;

  const after = (r: RecordDetail, title: string) => {
    qc.setQueryData(["record", r.id], r);
    qc.invalidateQueries({ queryKey: ["document-records", r.document_id] });
    qc.invalidateQueries({ queryKey: ["document", r.document_id] });
    qc.invalidateQueries({ queryKey: ["review-count"] });
    qc.invalidateQueries({ queryKey: ["records"] });
    qc.invalidateQueries({ queryKey: ["history", r.document_id] });
    setComment("");
    toast({ tone: "good", title });
  };
  const onErr = (e: unknown) => {
    if (e instanceof ApiError && e.code === "VERSION_CONFLICT") setConflict(e.message);
    else setError(e instanceof Error ? e.message : String(e));
  };

  const save = useMutation({
    mutationFn: () =>
      api<RecordDetail>(`/invoices/${record.id}`, {
        method: "PATCH",
        json: {
          version: record.version,
          fields: Object.fromEntries(changed.map((f) => [f, fields[f].trim() === "" ? null : fields[f].trim()])),
          line_items: linesChanged
            ? lines
                .filter((l) => l.description.trim() || l.amount.trim())
                .map((l) => ({
                  description: l.description.trim(),
                  quantity: l.quantity.trim() || null,
                  unit_price: l.unit_price.trim() || null,
                  amount: l.amount.trim() || null,
                }))
            : undefined,
          comment: comment.trim() || undefined,
        },
      }),
    onMutate: () => setError(null),
    onSuccess: (r) => after(r, r.status === "valid" ? "Saved: record now passes validation" : "Saved and re-validated"),
    onError: onErr,
  });

  const review = useMutation({
    mutationFn: (action: "approve" | "reject" | "reopen") =>
      api<RecordDetail>(`/invoices/${record.id}/${action}`, { method: "POST", json: { version: record.version, comment: comment.trim() || undefined } }),
    onMutate: () => setError(null),
    onSuccess: (r, action) => after(r, action === "approve" ? "Record approved" : action === "reject" ? "Record rejected" : "Record reopened"),
    onError: onErr,
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (dirty && canWrite && !save.isPending) save.mutate();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dirty, canWrite, save]);

  const issues = [...record.issues].sort((a, b) => SEV_ORDER[a.severity] - SEV_ORDER[b.severity]);
  const lineSum = lines.reduce((acc, l) => acc + (num(l.amount) ?? 0), 0);
  const sub = num(fields.subtotal);
  const crosschecks = record.extraction_meta?.crosscheck ?? [];

  const applyExpected = (iss: Issue) => {
    if (!iss.field || !iss.expected || !(HEADER_FIELDS as readonly string[]).includes(iss.field)) return;
    setFields((f) => ({ ...f, [iss.field as FieldName]: iss.expected as string }));
    onActivate(iss.field);
  };

  return (
    <div className="flex flex-col gap-4">
      {/* header */}
      <div className="flex flex-wrap items-center gap-2">
        <RecordStatusBadge status={record.status} />
        <Badge tone="neutral">{record.record_type === "ledger_entry" ? "Ledger row" : "Invoice"}</Badge>
        <span className="text-xs text-ink-2">
          {record.source_ref ? `Source ${record.source_ref}` : record.page_start ? `Page${record.page_end && record.page_end !== record.page_start ? `s ${record.page_start}–${record.page_end}` : ` ${record.page_start}`}` : null}
        </span>
        <span className="ml-auto inline-flex items-center gap-1.5 text-xs text-ink-2">
          Overall confidence <Confidence value={record.confidence} />
        </span>
      </div>

      {conflict && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-sm">
          <span>{conflict}</span>
          <Button size="sm" onClick={() => qc.invalidateQueries({ queryKey: ["record", record.id] })} icon={<RotateCcw className="size-3.5" />}>
            Reload
          </Button>
        </div>
      )}

      {/* issues */}
      {issues.length > 0 ? (
        <section aria-label="Validation issues" className="rounded-lg border border-line">
          <div className="border-b border-line px-3 py-2 text-xs font-medium text-ink-2">
            {issues.filter((i) => i.severity !== "info").length} issue{issues.filter((i) => i.severity !== "info").length === 1 ? "" : "s"} to review
          </div>
          <ul className="divide-y divide-line">
            {issues.map((iss) => (
              <li key={iss.id} className="flex items-start gap-2.5 px-3 py-2">
                <SeverityIcon severity={iss.severity} className="mt-0.5" />
                <div className="min-w-0 flex-1 text-sm">
                  <div className="text-xs font-medium text-ink-2">{humanize(iss.code)}</div>
                  <div className="text-ink">{iss.message}</div>
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {iss.field && (HEADER_FIELDS as readonly string[]).includes(iss.field) && (
                      <button className="inline-flex items-center gap-1 text-xs text-accent-ink hover:underline" onClick={() => onActivate(iss.field)}>
                        <Eye className="size-3" aria-hidden /> Show {fieldLabel(iss.field).toLowerCase()}
                      </button>
                    )}
                    {canWrite && iss.expected && iss.field && (HEADER_FIELDS as readonly string[]).includes(iss.field) && fields[iss.field as FieldName] !== iss.expected && (
                      <button className="inline-flex items-center gap-1 text-xs text-accent-ink hover:underline" onClick={() => applyExpected(iss)}>
                        <Check className="size-3" aria-hidden /> Set {fieldLabel(iss.field).toLowerCase()} to {AMOUNTS.has(iss.field) ? plainAmount(iss.expected) : iss.expected}
                      </button>
                    )}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : (
        <div className="flex items-center gap-2 rounded-lg border border-good/30 bg-good-soft px-3 py-2 text-sm">
          <ShieldCheck className="size-4 text-good" aria-hidden /> All validation checks passed.
        </div>
      )}

      {/* fields */}
      <section aria-label="Extracted fields" className="rounded-lg border border-line">
        <div className="grid grid-cols-1 divide-y divide-line">
          {HEADER_FIELDS.map((f) => {
            const meta = record.fields[f];
            const ev = meta?.evidence;
            const isActive = activeField === f;
            const isChanged = changed.includes(f);
            const hasEvidence = !!(ev && (ev.bbox || ev.cell));
            return (
              <div
                key={f}
                className={cx("grid grid-cols-[8.5rem_minmax(0,1fr)] items-start gap-3 px-3 py-2 transition-colors", isActive && "bg-accent-soft/60")}
                onMouseEnter={() => hasEvidence && onActivate(f)}
              >
                <label htmlFor={`f-${f}`} className="pt-1.5 text-xs font-medium text-ink-2">
                  {fieldLabel(f)}
                  {REQUIRED.has(f) && <span className="text-ink-3"> *</span>}
                </label>
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <input
                      id={`f-${f}`}
                      type={DATES.has(f) ? "date" : "text"}
                      inputMode={AMOUNTS.has(f) ? "decimal" : undefined}
                      maxLength={f === "currency" ? 3 : 300}
                      value={fields[f]}
                      readOnly={!canWrite}
                      placeholder={meta ? "" : "Not found"}
                      onFocus={() => onActivate(f)}
                      onChange={(e) => setFields((x) => ({ ...x, [f]: f === "currency" ? e.target.value.toUpperCase() : e.target.value }))}
                      className={cx(
                        "h-8 w-full min-w-0 rounded-md border bg-surface px-2 text-sm text-ink placeholder:italic placeholder:text-ink-3",
                        AMOUNTS.has(f) && "tnum text-right",
                        isChanged ? "border-accent ring-1 ring-accent/30" : "border-line",
                        !canWrite && "border-transparent bg-transparent",
                      )}
                    />
                    {meta && meta.source !== "manual" && !isChanged && <Confidence value={meta.confidence} showLabel={false} />}
                  </div>
                  {(meta || isChanged) && (
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-ink-2">
                      {isChanged ? (
                        <Badge tone="accent">Edited — not saved</Badge>
                      ) : (
                        <>
                          {sourceChip(meta)}
                          {meta?.grounding === "fuzzy" && <Badge tone="warn">Approximate match in text</Badge>}
                          {meta?.grounding === "inferred" && <Badge tone="warn">Inferred, not printed</Badge>}
                          {ev?.page && !ev.cell && (
                            <button className="inline-flex items-center gap-1 text-accent-ink hover:underline" onClick={() => onActivate(f)}>
                              <Link2 className="size-3" aria-hidden /> page {ev.page}
                            </button>
                          )}
                          {ev?.cell && (
                            <button className="inline-flex items-center gap-1 font-mono text-accent-ink hover:underline" onClick={() => onActivate(f)}>
                              <Link2 className="size-3" aria-hidden /> {ev.cell}
                            </button>
                          )}
                          {ev?.text && <span className="max-w-full truncate italic" title={ev.text}>“{ev.text}”</span>}
                        </>
                      )}
                    </div>
                  )}
                  {!isChanged && meta?.notes && meta.notes.length > 0 && (
                    <ul className="mt-1 space-y-0.5 text-xs text-ink-2">
                      {meta.notes.slice(0, 3).map((n, i) => (
                        <li key={i}>• {n}</li>
                      ))}
                    </ul>
                  )}
                  {!isChanged && meta?.source === "manual" && (
                    <div className="mt-1 text-xs text-ink-3">
                      Corrected by {meta.edited_by}
                      {meta.previous?.value ? ` · was “${meta.previous.value}”` : " · was empty"}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* line items */}
      <section aria-label="Line items" className="rounded-lg border border-line">
        <div className="flex items-center justify-between border-b border-line px-3 py-2">
          <span className="text-xs font-medium text-ink-2">
            Line items <span className="tnum">({lines.length})</span>
          </span>
          {lines.length > 0 && (
            <span className={cx("tnum text-xs", sub !== null && Math.abs(lineSum - sub) > 0.015 ? "font-medium text-warn-ink" : "text-ink-2")}>
              Sum {plainAmount(lineSum.toFixed(2))}
              {sub !== null && ` · subtotal ${plainAmount(String(sub))}`}
            </span>
          )}
        </div>
        {lines.length === 0 && !canWrite ? (
          <p className="px-3 py-3 text-sm text-ink-2">No line items were found.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-ink-2">
                  <th className="px-3 py-1.5 font-medium">Description</th>
                  <th className="w-20 px-2 py-1.5 text-right font-medium">Qty</th>
                  <th className="w-28 px-2 py-1.5 text-right font-medium">Unit price</th>
                  <th className="w-28 px-2 py-1.5 text-right font-medium">Amount</th>
                  {canWrite && <th className="w-8" />}
                </tr>
              </thead>
              <tbody>
                {lines.map((l, i) => {
                  const li = record.line_items[i];
                  const key = `line-${i}`;
                  const evid = li?.evidence?.bbox ? key : null;
                  return (
                    <tr
                      key={i}
                      className={cx("border-t border-line", activeField === key && "bg-accent-soft/60")}
                      onMouseEnter={() => evid && onActivate(evid)}
                    >
                      {(["description", "quantity", "unit_price", "amount"] as const).map((k) => (
                        <td key={k} className={cx("py-1", k === "description" ? "px-3" : "px-2")}>
                          {canWrite ? (
                            <input
                              value={l[k]}
                              aria-label={`Line ${i + 1} ${k.replace("_", " ")}`}
                              onFocus={() => evid && onActivate(evid)}
                              onChange={(e) => setLines((xs) => xs.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))}
                              className={cx("h-7 w-full rounded border border-line bg-surface px-1.5 text-sm", k !== "description" && "tnum text-right")}
                            />
                          ) : (
                            <span className={cx("block", k !== "description" && "tnum text-right")}>{k === "description" ? l[k] : k === "quantity" ? l[k] || "—" : plainAmount(l[k])}</span>
                          )}
                        </td>
                      ))}
                      {canWrite && (
                        <td className="pr-2">
                          <button aria-label={`Remove line ${i + 1}`} className="text-ink-3 hover:text-bad" onClick={() => setLines((xs) => xs.filter((_, j) => j !== i))}>
                            <Trash2 className="size-3.5" />
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {canWrite && (
              <button
                className="m-2 inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-accent-ink hover:bg-accent-soft"
                onClick={() => setLines((xs) => [...xs, { description: "", quantity: "", unit_price: "", amount: "" }])}
              >
                <Plus className="size-3.5" aria-hidden /> Add line
              </button>
            )}
          </div>
        )}
      </section>

      {/* cross-document checks */}
      {crosschecks.length > 0 && (
        <section aria-label="Cross-document checks" className="rounded-lg border border-line">
          <div className="border-b border-line px-3 py-2 text-xs font-medium text-ink-2">Cross-checked against other documents</div>
          <ul className="divide-y divide-line">
            {crosschecks.map((c) => (
              <li key={c.invoice_id} className="px-3 py-2 text-sm">
                <div className="flex items-center gap-2">
                  {c.status === "match" ? <Check className="size-4 text-good" aria-label="Match" /> : <SeverityIcon severity="warning" />}
                  <Link href={`/documents/${c.document_id}?record=${c.invoice_id}`} className="truncate hover:underline">
                    {c.where}
                  </Link>
                  <span className="text-xs text-ink-2">{c.record_type === "ledger_entry" ? "ledger row" : "invoice"}</span>
                </div>
                {(c.differences ?? []).length > 0 && (
                  <ul className="ml-6 mt-1 space-y-0.5 text-xs text-ink-2">
                    {(c.differences ?? []).map((d) => (
                      <li key={d.field}>
                        {fieldLabel(d.field)}: this record <span className="tnum text-ink">{String(d.this ?? "—")}</span>, other{" "}
                        <span className="tnum text-ink">{String(d.other ?? "—")}</span>
                        {d.note ? ` (${d.note})` : ""}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* actions */}
      {editable && (
        <div className="sticky bottom-0 -mx-1 rounded-lg border border-line bg-surface/95 p-3 shadow-[0_-4px_12px_rgba(0,0,0,0.04)] backdrop-blur">
          {error && <p role="alert" className="mb-2 text-sm text-bad-ink">{error}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder={locked ? "Reason for reopening (optional)" : "Comment for the audit trail (optional)"}
              aria-label="Comment"
              className="h-9 min-w-0 flex-1 rounded-md border border-line bg-surface px-3 text-sm"
            />
            {locked ? (
              <Button onClick={() => review.mutate("reopen")} loading={review.isPending} icon={<Undo2 className="size-4" />}>
                Reopen
              </Button>
            ) : (
              <>
                {dirty && (
                  <Button variant="ghost" onClick={() => { setFields(initialFields(record)); setLines(initialLines(record)); }}>
                    Discard
                  </Button>
                )}
                <Button variant={dirty ? "primary" : "secondary"} disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()} icon={<Save className="size-4" />} title="Save (Ctrl+S)">
                  Save
                </Button>
                <Button variant="danger" disabled={dirty} loading={review.isPending && review.variables === "reject"} onClick={() => review.mutate("reject")} icon={<CircleSlash className="size-4" />}>
                  Reject
                </Button>
                <Button variant="good" disabled={dirty} loading={review.isPending && review.variables === "approve"} onClick={() => review.mutate("approve")} icon={<ShieldCheck className="size-4" />}>
                  Approve
                </Button>
              </>
            )}
          </div>
          {!locked && dirty && <p className="mt-1.5 text-xs text-ink-2">Save your changes before approving. Saving re-runs every validation and cross-check.</p>}
          {record.reviewed_by && locked && (
            <p className="mt-1.5 text-xs text-ink-2">
              {record.status === "approved" ? "Approved" : "Rejected"} by {record.reviewed_by}
            </p>
          )}
        </div>
      )}
      {!editable && <p className="text-xs text-ink-3">Read-only: your role can view but not change records.</p>}
      <p className="text-right text-[11px] text-ink-3">
        Total {money(record.total, record.currency)} · version {record.version} · extracted by {humanize(record.extraction_method)}
      </p>
    </div>
  );
}
