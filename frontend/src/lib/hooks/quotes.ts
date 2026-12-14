"use client";

import { api } from "../api/client";
import type { Page, Quote } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useQuotes(params: QueryParams = {}) {
  return useApiQuery<Page<Quote>>(["quotes", params], "/quotes", { params, keepPrevious: true });
}

export function useQuote(id: string | null | undefined) {
  return useApiQuery<Quote>(["quote", id], id ? `/quotes/${id}` : null);
}

export function useQuoteHistory(id: string | null | undefined) {
  return useApiQuery<Record<string, unknown>[] | Page<Record<string, unknown>>>(
    ["quote", id, "history"],
    id ? `/quotes/${id}/history` : null,
  );
}

export interface QuotePayload {
  demand_id?: string;
  listing_id?: string;
  quantity: number;
  unit: string;
  unit_price: number;
  valid_until?: string;
  terms?: string;
  notes?: string;
  farmer_id?: string;
  buyer_id?: string;
}

export function useCreateQuote() {
  return useApiMutation<Quote, QuotePayload>((payload) => api.post<Quote>("/quotes", payload), [["quotes"]]);
}

export function useSendQuote() {
  return useApiMutation<Quote, string>((id) => api.post<Quote>(`/quotes/${id}/send`), [["quotes"]]);
}

export function useAcceptQuote() {
  return useApiMutation<Quote, string>((id) => api.post<Quote>(`/quotes/${id}/accept`), [["quotes"], ["orders"]]);
}

export function useRejectQuote() {
  return useApiMutation<Quote, { id: string; reason?: string }>(
    ({ id, reason }) => api.post<Quote>(`/quotes/${id}/reject`, { reason }),
    [["quotes"]],
  );
}

export function useCounterQuote() {
  return useApiMutation<Quote, { id: string; unit_price: number; quantity?: number; note?: string }>(
    ({ id, ...body }) => api.post<Quote>(`/quotes/${id}/counter`, body),
    [["quotes"]],
  );
}
