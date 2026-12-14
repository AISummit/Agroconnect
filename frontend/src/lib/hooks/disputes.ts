"use client";

import { api } from "../api/client";
import type { Dispute, Page } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useDisputes(params: QueryParams = {}) {
  return useApiQuery<Page<Dispute>>(["disputes", params], "/disputes", { params, keepPrevious: true });
}

export function useDispute(id: string | null | undefined) {
  return useApiQuery<Dispute>(["dispute", id], id ? `/disputes/${id}` : null);
}

export function useRaiseDispute() {
  return useApiMutation<Dispute, { order_id: string; reason: string; description?: string; evidence?: Record<string, unknown>[] }>(
    (payload) => api.post<Dispute>("/disputes", payload),
    [["disputes"], ["orders"]],
  );
}

export function useReviewDispute() {
  return useApiMutation<Dispute, { id: string; note?: string }>(
    ({ id, ...body }) => api.post<Dispute>(`/disputes/${id}/review`, body),
    [["disputes"]],
  );
}

export function useResolveDispute() {
  return useApiMutation<Dispute, { id: string; resolution: string; status?: string }>(
    ({ id, ...body }) => api.post<Dispute>(`/disputes/${id}/resolve`, body),
    [["disputes"]],
  );
}
