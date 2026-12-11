"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, ScanText, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, API_BASE } from "@/lib/api";
import type { PageInfo } from "@/lib/types";
import { Badge, Button, cx, Spinner } from "./ui";

export interface Box {
  key: string;
  page: number;
  bbox: [number, number, number, number]; // normalised 0..1
  label: string;
  active?: boolean;
}

function PageSourceBadge({ info }: { info?: PageInfo }) {
  if (!info) return null;
  if (info.source === "ocr")
    return (
      <Badge tone={(info.ocr_confidence ?? 0) >= 80 ? "info" : "warn"} icon={<ScanText className="size-3.5" aria-hidden />}>
        OCR {info.ocr_confidence !== null ? `${Math.round(info.ocr_confidence)}% confidence` : ""}
      </Badge>
    );
  if (info.source === "failed") return <Badge tone="bad">Unreadable page</Badge>;
  return <Badge tone="neutral">Digital text</Badge>;
}

export function PageViewer({
  documentId,
  pageCount,
  page,
  onPage,
  boxes,
  pages,
}: {
  documentId: string;
  pageCount: number;
  page: number;
  onPage: (p: number) => void;
  boxes: Box[];
  pages?: PageInfo[];
}) {
  const [zoom, setZoom] = useState(1);
  const [loaded, setLoaded] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const activeRef = useRef<HTMLDivElement>(null);
  const src = `${API_BASE}/documents/${documentId}/pages/${page}/image?width=${zoom > 1 ? 2000 : 1400}`;
  const onThisPage = boxes.filter((b) => b.page === page);
  const active = onThisPage.find((b) => b.active);
  const info = pages?.find((p) => p.page_number === page);

  useEffect(() => {
    if (active && activeRef.current && scroller.current) {
      activeRef.current.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
    }
  }, [active?.key, page, loaded]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex h-full min-h-0 flex-col rounded-lg border border-line bg-surface">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page" icon={<ChevronLeft className="size-4" />} />
        <span className="tnum text-xs text-ink-2">
          Page {page} of {pageCount}
        </span>
        <Button size="sm" variant="ghost" disabled={page >= pageCount} onClick={() => onPage(page + 1)} aria-label="Next page" icon={<ChevronRight className="size-4" />} />
        <div className="ml-1">
          <PageSourceBadge info={info} />
        </div>
        <div className="ml-auto flex items-center gap-1">
          <Button size="sm" variant="ghost" disabled={zoom <= 1} onClick={() => setZoom((z) => Math.max(1, z - 0.5))} aria-label="Zoom out" icon={<ZoomOut className="size-4" />} />
          <span className="tnum w-10 text-center text-xs text-ink-2">{Math.round(zoom * 100)}%</span>
          <Button size="sm" variant="ghost" disabled={zoom >= 3} onClick={() => setZoom((z) => Math.min(3, z + 0.5))} aria-label="Zoom in" icon={<ZoomIn className="size-4" />} />
        </div>
      </div>
      <div ref={scroller} className="scrollbar-thin relative min-h-0 flex-1 overflow-auto bg-surface-2 p-3">
        <div className="relative mx-auto shadow-md" style={{ width: `${zoom * 100}%` }}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            key={src}
            src={src}
            alt={`Page ${page}`}
            className="block h-auto w-full bg-white"
            onLoad={() => setLoaded(src)}
            draggable={false}
          />
          {loaded !== src && (
            <div className="absolute inset-0 flex min-h-64 items-center justify-center bg-surface-2/60">
              <Spinner />
            </div>
          )}
          {loaded === src &&
            onThisPage.map((b) => {
              const [x0, y0, x1, y1] = b.bbox;
              return (
                <div
                  key={b.key}
                  ref={b.active ? activeRef : undefined}
                  title={b.label}
                  className={cx("pointer-events-none absolute rounded-[3px] transition-all", b.active ? "ring-2" : "")}
                  style={{
                    left: `${x0 * 100}%`,
                    top: `${y0 * 100}%`,
                    width: `${Math.max(x1 - x0, 0.004) * 100}%`,
                    height: `${Math.max(y1 - y0, 0.004) * 100}%`,
                    background: b.active ? "var(--mark-strong)" : "var(--mark)",
                    boxShadow: b.active ? "0 0 0 2px var(--mark-ring)" : undefined,
                    margin: "-2px",
                    padding: "2px",
                    boxSizing: "content-box",
                  }}
                />
              );
            })}
        </div>
      </div>
    </div>
  );
}

function colLetter(i: number): string {
  let s = "";
  let n = i + 1;
  while (n > 0) {
    const r = (n - 1) % 26;
    s = String.fromCharCode(65 + r) + s;
    n = Math.floor((n - 1) / 26);
  }
  return s;
}

function parseCell(ref?: string): { sheet: string; col: number; row: number } | null {
  if (!ref) return null;
  const m = /^(.*)!([A-Z]+)(\d+)$/.exec(ref);
  if (!m) return null;
  let col = 0;
  for (const ch of m[2]) col = col * 26 + (ch.charCodeAt(0) - 64);
  return { sheet: m[1], col: col - 1, row: Number(m[3]) - 1 };
}

interface CellsResponse {
  name: string;
  n_rows: number;
  n_cols: number;
  start: number;
  truncated: boolean;
  rows: string[][];
}

export function SheetViewer({
  documentId,
  pageCount,
  page,
  onPage,
  cells,
  pages,
}: {
  documentId: string;
  pageCount: number;
  page: number;
  onPage: (p: number) => void;
  cells: { key: string; ref: string; label: string; active?: boolean }[];
  pages?: PageInfo[];
}) {
  const parsed = useMemo(() => cells.map((c) => ({ ...c, pos: parseCell(c.ref) })).filter((c) => c.pos), [cells]);
  const activeCell = parsed.find((c) => c.active);
  const focusRow = activeCell?.pos?.row ?? 0;
  const start = Math.max(0, focusRow - 40);
  const { data, isLoading } = useQuery({
    queryKey: ["cells", documentId, page, start],
    queryFn: () => api<CellsResponse>(`/documents/${documentId}/pages/${page}/cells?start=${start}&limit=200`),
    placeholderData: (prev) => prev,
  });
  const activeRef = useRef<HTMLTableCellElement>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
  }, [activeCell?.key, data?.start]);
  const marked = new Map<string, { label: string; active?: boolean }>();
  for (const c of parsed) marked.set(`${c.pos!.row}:${c.pos!.col}`, { label: c.label, active: c.active });
  const name = pages?.find((p) => p.page_number === page)?.label ?? data?.name;
  const nCols = Math.min(data?.n_cols ?? 0, 40);

  return (
    <div className="flex h-full min-h-0 flex-col rounded-lg border border-line bg-surface">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous sheet" icon={<ChevronLeft className="size-4" />} />
        <span className="text-xs text-ink-2">
          Sheet {page} of {pageCount}: <span className="font-medium text-ink">{name}</span>
        </span>
        <Button size="sm" variant="ghost" disabled={page >= pageCount} onClick={() => onPage(page + 1)} aria-label="Next sheet" icon={<ChevronRight className="size-4" />} />
        {data && (
          <span className="tnum ml-auto text-xs text-ink-3">
            {data.n_rows.toLocaleString("en-US")} rows × {data.n_cols} columns
          </span>
        )}
      </div>
      <div className="scrollbar-thin min-h-0 flex-1 overflow-auto">
        {isLoading || !data ? (
          <div className="flex justify-center py-10">
            <Spinner />
          </div>
        ) : (
          <table className="border-collapse font-mono text-xs">
            <thead className="sticky top-0 z-10 bg-surface-2">
              <tr>
                <th className="sticky left-0 z-20 border-b border-r border-line bg-surface-2 px-2 py-1" />
                {Array.from({ length: nCols }, (_, c) => (
                  <th key={c} className="border-b border-r border-line px-2 py-1 font-medium text-ink-2">
                    {colLetter(c)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row, i) => {
                const r = data.start + i;
                return (
                  <tr key={r}>
                    <td className="tnum sticky left-0 border-b border-r border-line bg-surface-2 px-2 py-1 text-right text-ink-3">{r + 1}</td>
                    {Array.from({ length: nCols }, (_, c) => {
                      const m = marked.get(`${r}:${c}`);
                      return (
                        <td
                          key={c}
                          ref={m?.active ? activeRef : undefined}
                          title={m?.label}
                          className="max-w-56 truncate border-b border-r border-line px-2 py-1 whitespace-nowrap"
                          style={m ? { background: m.active ? "var(--mark-strong)" : "var(--mark)", boxShadow: m.active ? "inset 0 0 0 2px var(--mark-ring)" : undefined } : undefined}
                        >
                          {row[c] ?? ""}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
