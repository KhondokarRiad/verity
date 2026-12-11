"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, ClipboardCheck } from "lucide-react";
import Link from "next/link";
import { Suspense } from "react";
import { RecordsTable } from "@/components/records-table";
import { Card, EmptyState, Loading, PageHeader } from "@/components/ui";
import { api } from "@/lib/api";
import type { PageOf, RecordSummary } from "@/lib/types";

export default function ReviewPage() {
  const first = useQuery({
    queryKey: ["records", "review-first"],
    queryFn: () => api<PageOf<RecordSummary>>("/invoices?status=needs_review&sort=oldest&page_size=1"),
  });
  const next = first.data?.items[0];
  return (
    <div>
      <PageHeader
        title="Review queue"
        subtitle="Records the system could not verify on its own: arithmetic errors, missing fields, duplicates, mismatches with other documents or uncertain reads."
        actions={
          next && (
            <Link href={`/documents/${next.document_id}?record=${next.id}`} className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent px-3.5 text-sm font-medium text-white shadow-sm hover:bg-accent-hover">
              Start reviewing <ArrowRight className="size-4" aria-hidden />
            </Link>
          )
        }
      />
      {first.data && first.data.total === 0 ? (
        <Card>
          <EmptyState icon={<ClipboardCheck className="size-9" aria-hidden />} title="Nothing to review">
            Every extracted record passed validation or has already been reviewed.
          </EmptyState>
        </Card>
      ) : (
        <Suspense fallback={<Loading />}>
          <RecordsTable fixed={{ status: "needs_review" }} showStatusFilter={false} />
        </Suspense>
      )}
    </div>
  );
}
