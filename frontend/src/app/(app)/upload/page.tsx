"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileSpreadsheet, FileText, Image as ImageIcon, UploadCloud, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useMemo, useRef, useState } from "react";
import { useToast } from "@/components/toast";
import { Badge, Button, Card, CardHeader, DocStatusBadge, ErrorNote, PageHeader, ProgressBar, cx } from "@/components/ui";
import { api, ApiError, uploadFiles } from "@/lib/api";
import { bytes, humanize } from "@/lib/format";
import { canEdit, useMe, useMeta } from "@/lib/hooks";
import type { DocumentItem, DocumentStatusItem, UploadRejected } from "@/lib/types";

const STAGES: Record<string, string> = {
  queued: "Waiting in queue",
  received: "Waiting in queue",
  reading: "Reading pages",
  extracting: "Extracting fields",
  validating: "Validating & cross-checking",
  indexing: "Indexing for search",
  finishing: "Finishing",
  done: "Done",
  retry_scheduled: "Temporary error, retry scheduled",
  failed: "Failed",
};

function iconFor(name: string) {
  const ext = name.split(".").pop()?.toLowerCase() ?? "";
  if (["xlsx", "xls", "xlsm", "csv", "tsv"].includes(ext)) return <FileSpreadsheet className="size-4 text-ink-3" aria-hidden />;
  if (["jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp"].includes(ext)) return <ImageIcon className="size-4 text-ink-3" aria-hidden />;
  return <FileText className="size-4 text-ink-3" aria-hidden />;
}

export default function UploadPage() {
  const { data: me } = useMe();
  const { data: meta } = useMeta();
  const toast = useToast();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState<{ file: File; problem?: string }[]>([]);
  const [dragging, setDragging] = useState(false);
  const [sending, setSending] = useState<number | null>(null);
  const [uploaded, setUploaded] = useState<DocumentItem[]>([]);
  const [rejected, setRejected] = useState<UploadRejected[]>([]);
  const [error, setError] = useState<unknown>(null);

  const exts = meta?.limits.extensions ?? ["pdf", "jpg", "jpeg", "png", "tif", "tiff", "xlsx", "xls", "csv"];
  const maxBytes = (meta?.limits.max_upload_mb ?? 200) * 1024 * 1024;
  const maxFiles = meta?.limits.max_files_per_upload ?? 50;

  const add = useCallback(
    (files: FileList | File[]) => {
      const next = Array.from(files).map((file) => {
        const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
        let problem: string | undefined;
        if (!exts.includes(ext)) problem = `.${ext || "?"} files are not supported`;
        else if (file.size === 0) problem = "File is empty";
        else if (file.size > maxBytes) problem = `Larger than ${bytes(maxBytes)}`;
        return { file, problem };
      });
      setPending((p) => [...p, ...next].slice(0, 500));
    },
    [exts, maxBytes],
  );

  const ids = uploaded.map((d) => d.id);
  const active = useMemo(() => new Set(uploaded.map((d) => d.id)), [uploaded]);
  const statusQuery = useQuery({
    queryKey: ["upload-status", ids],
    queryFn: () => api<DocumentStatusItem[]>(`/documents/status?ids=${ids.join(",")}`),
    enabled: ids.length > 0,
    refetchInterval: (q) => {
      const data = q.state.data;
      return !data || data.some((d) => d.status === "queued" || d.status === "processing") ? 1000 : false;
    },
  });
  const statusById = new Map((statusQuery.data ?? []).filter((s) => active.has(s.id)).map((s) => [s.id, s]));

  const ok = pending.filter((p) => !p.problem);
  const send = async () => {
    setError(null);
    const batches: File[][] = [];
    for (let i = 0; i < ok.length; i += maxFiles) batches.push(ok.slice(i, i + maxFiles).map((p) => p.file));
    try {
      for (const batch of batches) {
        setSending(0);
        const res = await uploadFiles(batch, (f) => setSending(f));
        setUploaded((u) => [...res.documents, ...u]);
        setRejected((r) => [...res.rejected, ...r]);
      }
      setPending([]);
      toast({ tone: "good", title: "Upload complete", body: "Processing runs in the background — you can leave this page." });
      qc.invalidateQueries({ queryKey: ["documents"] });
    } catch (err) {
      if (err instanceof ApiError && Array.isArray(err.details?.rejected)) {
        setRejected((r) => [...(err.details!.rejected as UploadRejected[]), ...r]);
        setPending([]);
      }
      setError(err);
    } finally {
      setSending(null);
    }
  };

  if (me && !canEdit(me)) {
    return (
      <div>
        <PageHeader title="Upload documents" />
        <ErrorNote error={new Error("Your role (viewer) can browse documents but not upload. Ask an admin for reviewer access.")} />
      </div>
    );
  }

  const done = uploaded.filter((d) => {
    const s = statusById.get(d.id)?.status ?? d.status;
    return s !== "queued" && s !== "processing";
  }).length;

  return (
    <div>
      <PageHeader
        title="Upload documents"
        subtitle="PDF (digital or scanned), JPG, PNG, TIFF, Excel (XLSX/XLS) and CSV. Multi-page and multi-invoice files are split automatically."
      />
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (e.dataTransfer.files.length) add(e.dataTransfer.files);
        }}
        className={cx(
          "flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-12 text-center transition-colors",
          dragging ? "border-accent bg-accent-soft" : "border-line-strong/70 bg-surface",
        )}
      >
        <UploadCloud className="size-10 text-ink-3" aria-hidden />
        <p className="mt-3 text-sm font-medium">Drop files here</p>
        <p className="mt-1 text-xs text-ink-2">
          Up to {maxFiles} files per batch, {bytes(maxBytes)} each · {exts.map((e) => e.toUpperCase()).join(", ")}
        </p>
        <Button className="mt-4" variant="secondary" onClick={() => input.current?.click()}>
          Choose files
        </Button>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          accept={exts.map((e) => `.${e}`).join(",")}
          onChange={(e) => {
            if (e.target.files) add(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      {pending.length > 0 && (
        <Card className="mt-4">
          <CardHeader
            title={`${pending.length} file${pending.length === 1 ? "" : "s"} selected`}
            subtitle={`${bytes(ok.reduce((n, p) => n + p.file.size, 0))} to upload${pending.length !== ok.length ? ` · ${pending.length - ok.length} will be skipped` : ""}`}
            actions={
              <>
                <Button variant="ghost" onClick={() => setPending([])} disabled={sending !== null}>
                  Clear
                </Button>
                <Button variant="primary" onClick={send} loading={sending !== null} disabled={ok.length === 0} icon={<UploadCloud className="size-4" />}>
                  Upload {ok.length} file{ok.length === 1 ? "" : "s"}
                </Button>
              </>
            }
          />
          {sending !== null && (
            <div className="border-b border-line px-4 py-2">
              <ProgressBar value={sending} label="Upload progress" />
              <p className="mt-1 text-xs text-ink-2">Uploading… {Math.round(sending * 100)}%</p>
            </div>
          )}
          <ul className="max-h-72 divide-y divide-line overflow-auto">
            {pending.map((p, i) => (
              <li key={`${p.file.name}-${i}`} className="flex items-center gap-3 px-4 py-2 text-sm">
                {iconFor(p.file.name)}
                <span className="min-w-0 flex-1 truncate">{p.file.name}</span>
                {p.problem ? <Badge tone="bad">{p.problem}</Badge> : <span className="tnum text-xs text-ink-2">{bytes(p.file.size)}</span>}
                <button className="text-ink-3 hover:text-ink" aria-label={`Remove ${p.file.name}`} onClick={() => setPending((xs) => xs.filter((_, j) => j !== i))} disabled={sending !== null}>
                  <X className="size-4" />
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}

      {error ? (
        <div className="mt-4">
          <ErrorNote error={error} />
        </div>
      ) : null}

      {(uploaded.length > 0 || rejected.length > 0) && (
        <Card className="mt-4">
          <CardHeader
            title="Processing"
            subtitle={`${done} of ${uploaded.length} finished${rejected.length ? ` · ${rejected.length} rejected` : ""}`}
            actions={
              <Link href="/documents" className="text-xs text-accent-ink hover:underline">
                View all documents
              </Link>
            }
          />
          <ul className="divide-y divide-line">
            {uploaded.map((d) => {
              const st = statusById.get(d.id);
              const status = st?.status ?? d.status;
              const stage = st?.stage ?? d.stage;
              const running = status === "queued" || status === "processing";
              return (
                <li key={d.id} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 px-4 py-2.5 md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_auto]">
                  <div className="flex min-w-0 items-center gap-2">
                    {iconFor(d.filename)}
                    <Link href={`/documents/${d.id}`} className="truncate text-sm hover:underline">
                      {d.filename}
                    </Link>
                  </div>
                  <div className="order-3 col-span-2 md:order-none md:col-span-1">
                    {running ? (
                      <>
                        <ProgressBar value={st?.progress ?? 0} label={`${d.filename} progress`} />
                        <div className="mt-1 text-xs text-ink-2">
                          {STAGES[stage] ?? humanize(stage)}
                          {st?.page_count ? ` · page ${Math.min(st.pages_processed, st.page_count)} of ${st.page_count}` : ""}
                        </div>
                      </>
                    ) : status === "failed" ? (
                      <div className="text-xs text-bad-ink">{st?.error_message ?? d.error_message ?? "Processing failed"}</div>
                    ) : (
                      <div className="text-xs text-ink-2">
                        {st?.invoice_count ?? 0} record{st?.invoice_count === 1 ? "" : "s"} extracted
                        {st && st.issue_count > 0 ? ` · ${st.issue_count} issue${st.issue_count === 1 ? "" : "s"} to review` : ""}
                      </div>
                    )}
                  </div>
                  <div className="justify-self-end">
                    <DocStatusBadge status={status} stage={stage} />
                  </div>
                </li>
              );
            })}
            {rejected.map((r, i) => (
              <li key={`rej-${i}`} className="flex items-center gap-3 px-4 py-2.5 text-sm">
                {iconFor(r.filename)}
                <span className="min-w-0 flex-1 truncate">{r.filename}</span>
                <span className="text-xs text-bad-ink">{r.message}</span>
                <Badge tone="bad">Rejected</Badge>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
