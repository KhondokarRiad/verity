"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import type { Meta, PageOf, RecordSummary, User } from "./types";

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: () => api<User>("/auth/me"), staleTime: 60_000, retry: false });
}

export function useMeta() {
  return useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/meta"), staleTime: 300_000 });
}

export function useReviewCount() {
  return useQuery({
    queryKey: ["review-count"],
    queryFn: () => api<PageOf<RecordSummary>>("/invoices?status=needs_review&page_size=1"),
    refetchInterval: 15_000,
    select: (d) => d.total,
  });
}

export function canEdit(user: User | undefined): boolean {
  return !!user && (user.role === "reviewer" || user.role === "admin");
}
