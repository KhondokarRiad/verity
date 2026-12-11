"use client";

import { useQuery } from "@tanstack/react-query";
import { FileText, Filter, Receipt, Search as SearchIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Badge, Card, EmptyState, ErrorNote, Loading, PageHeader, RecordStatusBadge, Tabs } from "@/components/ui";
import { api, qs } from "@/lib/api";
import type { SearchResult } from "@/lib/types";

const EXAMPLES = [
  "invoices over 5000 that need review",
  "duplicates",
  "consulting services last year",
  "EUR invoices in 2025",
  "total mismatch",
  "cloud hosting",
];

function Snippet({ text }: { text: string }) {
  // keyword snippets mark matches as «term»; render them as <mark> without using innerHTML
  const parts = text.split(/(«[^»]*»)/g);
  return (
    <p className="mt-1 line-clamp-2 text-xs text-ink-2">
      {parts.map((p, i) =>
        p.startsWith("«") && p.endsWith("»") ? (
          <mark key={i} className="rounded-sm px-0.5 text-ink" style={{ background: "var(--mark)" }}>
            {p.slice(1, -1)}
          </mark>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </p>
  );
}

function SearchInner() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const q = params.get("q") ?? "";
  const mode = (params.get("mode") ?? "hybrid") as "hybrid" | "keyword" | "semantic";
  const [text, setText] = useState(q);
  useEffect(() => setText(q), [q]);

  const go = (nq: string, nm = mode) => router.replace(`${pathname}${qs({ q: nq, mode: nm === "hybrid" ? null : nm })}`);
  const res = useQuery({
    queryKey: ["search", q, mode],
    queryFn: () => api<SearchResult>(`/search${qs({ q, mode, limit: 50 })}`),
    enabled: q.trim().length > 0,
    placeholderData: (prev) => prev,
  });

  return (
    <div>
      <PageHeader title="Search" subtitle="Keyword and semantic search across every document and record. Filters are understood from plain language." />
      <form
        onSubmit={(e) => {
          e.preventDefault();
          go(text.trim());
        }}
        className="relative"
      >
        <SearchIcon className="pointer-events-none absolute left-3 top-1/2 size-5 -translate-y-1/2 text-ink-3" aria-hidden />
        <input
          autoFocus
          value={text}
          onChange={(e) => setText(e.target.value)}
          aria-label="Search query"
          placeholder="e.g. “invoices from Acme over 5,000 EUR last quarter”"
          className="h-12 w-full rounded-lg border border-line-strong/70 bg-surface pl-10 pr-4 text-base shadow-sm placeholder:text-ink-3"
        />
      </form>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Tabs
          value={mode}
          onChange={(m) => go(q, m)}
          items={[
            { value: "hybrid", label: "Hybrid" },
            { value: "keyword", label: "Keyword" },
            { value: "semantic", label: "Semantic" },
          ]}
        />
      </div>

      {!q ? (
        <Card className="mt-4 p-5">
          <p className="text-sm font-medium">Try</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {EXAMPLES.map((e) => (
              <button key={e} onClick={() => go(e)} className="rounded-full border border-line bg-surface-2 px-3 py-1 text-sm text-ink-2 hover:text-ink">
                {e}
              </button>
            ))}
          </div>
          <p className="mt-4 text-xs text-ink-2">
            Amounts (“over 5k”, “between 100 and 500”), currencies (“EUR”, “$”), dates (“last month”, “2025”, “before 2025-06-01”), statuses (“needs review”,
            “approved”) and issues (“duplicates”, “total mismatch”) become filters; the rest is matched by keywords and by meaning.
          </p>
        </Card>
      ) : res.isLoading ? (
        <Loading label="Searching…" />
      ) : res.error ? (
        <div className="mt-4">
          <ErrorNote error={res.error} />
        </div>
      ) : (
        <div className="mt-4">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-ink-2">
            <span className="tnum">
              {res.data!.total} result{res.data!.total === 1 ? "" : "s"} in {res.data!.took_ms} ms
            </span>
            {res.data!.parsed.chips.map((c) => (
              <Badge key={c} tone="accent" icon={<Filter className="size-3" aria-hidden />}>
                {c}
              </Badge>
            ))}
            {res.data!.parsed.text && res.data!.parsed.chips.length > 0 && <span>· text “{res.data!.parsed.text}”</span>}
          </div>
          {res.data!.results.length === 0 ? (
            <Card>
              <EmptyState icon={<SearchIcon className="size-8" aria-hidden />} title="No matches">
                Try fewer words, or switch to semantic mode to match by meaning.
              </EmptyState>
            </Card>
          ) : (
            <Card>
              <ul className="divide-y divide-line">
                {res.data!.results.map((h) => {
                  const href = h.invoice_id ? `/documents/${h.document_id}?record=${h.invoice_id}` : `/documents/${h.document_id}`;
                  return (
                    <li key={`${h.kind}-${h.invoice_id ?? h.document_id}`}>
                      <Link href={href} className="flex gap-3 px-4 py-3 hover:bg-surface-2">
                        {h.kind === "invoice" ? <Receipt className="mt-0.5 size-4 shrink-0 text-ink-3" aria-hidden /> : <FileText className="mt-0.5 size-4 shrink-0 text-ink-3" aria-hidden />}
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="truncate text-sm font-medium text-ink">{h.title}</span>
                            {h.invoice && <RecordStatusBadge status={h.invoice.status} />}
                          </div>
                          <div className="text-xs text-ink-2">
                            {h.subtitle}
                            {h.kind === "invoice" && ` · ${h.filename}`}
                            {h.page ? ` · page ${h.page}` : ""}
                          </div>
                          {h.snippet && <Snippet text={h.snippet} />}
                        </div>
                        <div className="hidden shrink-0 flex-col items-end gap-1 sm:flex">
                          {h.matched_by.map((m) => (
                            <span key={m} className="text-[11px] text-ink-3">
                              {m === "field" ? "field match" : m}
                            </span>
                          ))}
                        </div>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}

export default function SearchPage() {
  return (
    <Suspense fallback={<Loading />}>
      <SearchInner />
    </Suspense>
  );
}
