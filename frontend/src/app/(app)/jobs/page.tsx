"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useToast } from "@/components/toast";
import { Badge, Button, Card, ErrorNote, Loading, PageHeader, Pagination, Tabs } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { ago, dateTime, duration } from "@/lib/format";
import { canEdit, useMe } from "@/lib/hooks";
import type { Job, PageOf } from "@/lib/types";

const JOB_KIND: Record<string, string> = {
  process_document: "Process document",
  embed_chunks: "Search index (background)",
};

const TONE = { queued: "neutral", running: "info", succeeded: "good", failed: "bad" } as const;

export default function JobsPage() {
  const { data: me } = useMe();
  const qc = useQueryClient();
  const toast = useToast();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const jobs = useQuery({
    queryKey: ["jobs", status, page],
    queryFn: () => api<PageOf<Job>>(`/jobs${qs({ status, page, page_size: 50 })}`),
    refetchInterval: 3000,
    placeholderData: (p) => p,
  });
  const retry = useMutation({
    mutationFn: () => api<{ requeued: number }>("/jobs/reprocess-failed", { method: "POST", json: {} }),
    onSuccess: (r) => {
      toast({ tone: "good", title: `Re-queued ${r.requeued} failed document${r.requeued === 1 ? "" : "s"}` });
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (e) => toast({ tone: "bad", title: "Could not re-queue", body: (e as Error).message }),
  });

  return (
    <div>
      <PageHeader
        title="Jobs"
        subtitle="Background processing jobs. Transient failures are retried automatically with exponential backoff; permanent failures can be re-queued."
        actions={
          canEdit(me) && (
            <Button onClick={() => retry.mutate()} loading={retry.isPending} icon={<RotateCcw className="size-4" />}>
              Reprocess failed documents
            </Button>
          )
        }
      />
      <Card>
        <div className="px-4 pt-3">
          <Tabs
            value={status}
            onChange={(v) => {
              setStatus(v);
              setPage(1);
            }}
            items={[
              { value: "", label: "All" },
              { value: "queued", label: "Queued" },
              { value: "running", label: "Running" },
              { value: "succeeded", label: "Succeeded" },
              { value: "failed", label: "Failed" },
            ]}
          />
        </div>
        {jobs.isLoading ? (
          <Loading />
        ) : jobs.error ? (
          <div className="p-4">
            <ErrorNote error={jobs.error} />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-ink-2">
                  <th className="px-4 py-2 font-medium">Document</th>
                  <th className="px-3 py-2 font-medium">Work</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 text-right font-medium">Attempts</th>
                  <th className="px-3 py-2 font-medium">Created</th>
                  <th className="px-3 py-2 text-right font-medium">Run time</th>
                  <th className="px-4 py-2 font-medium">Last error</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {jobs.data!.items.map((j) => (
                  <tr key={j.id}>
                    <td className="max-w-[18rem] truncate px-4 py-2">
                      {j.document_id ? (
                        <Link href={`/documents/${j.document_id}`} className="hover:underline">
                          {j.filename ?? j.document_id}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-ink-2">{JOB_KIND[j.kind] ?? j.kind}</td>
                    <td className="px-3 py-2">
                      <Badge tone={TONE[j.status]}>{j.status}</Badge>
                      {j.status === "queued" && new Date(j.run_after).getTime() > Date.now() && <span className="ml-1 text-xs text-ink-2">retry {ago(j.run_after).replace(" ago", "")}</span>}
                    </td>
                    <td className="tnum px-3 py-2 text-right">
                      {j.attempts}/{j.max_attempts}
                    </td>
                    <td className="tnum whitespace-nowrap px-3 py-2 text-ink-2">{dateTime(j.created_at)}</td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">
                      {j.started_at && j.finished_at ? duration(new Date(j.finished_at).getTime() - new Date(j.started_at).getTime()) : j.status === "running" ? "running…" : "—"}
                    </td>
                    <td className="max-w-[20rem] truncate px-4 py-2 text-xs text-ink-2" title={j.last_error ?? ""}>
                      {j.error_code ? `${j.error_code}: ${j.last_error ?? ""}` : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {jobs.data && <Pagination page={page} pageSize={50} total={jobs.data.total} onPage={setPage} />}
      </Card>
    </div>
  );
}
