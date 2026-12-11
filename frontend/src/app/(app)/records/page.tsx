"use client";

import { Suspense } from "react";
import { RecordsTable } from "@/components/records-table";
import { Loading, PageHeader } from "@/components/ui";

export default function RecordsPage() {
  return (
    <div>
      <PageHeader title="Records" subtitle="Every invoice and ledger row extracted from your documents. Filter, sort and export." />
      <Suspense fallback={<Loading />}>
        <RecordsTable />
      </Suspense>
    </div>
  );
}
