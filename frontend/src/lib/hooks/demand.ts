"use client";

import { api } from "../api/client";
import type { Demand, Match, Page, Quote } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useDemands(params: QueryParams = {}) {
  return useApiQuery<Page<Demand>>(["demand", params], "/demand", { params, keepPrevious: true });
}

export function useDemand(id: string | null | undefined) {
  return useApiQuery<Demand>(["demand", "detail", id], id ? `/demand/${id}` : null);
}

export function useMyDemands(params: QueryParams = {}) {
  return useApiQuery<Page<Demand>>(["demand", "mine", params], "/demand/mine", { params });
}

export function useDemandMatches(id: string | null | undefined) {
  return useApiQuery<Page<Match> | Match[]>(["demand", "matches", id], id ? `/demand/${id}/matches` : null);
}

export function useDemandQuotes(id: string | null | undefined) {
  return useApiQuery<Page<Quote> | Quote[]>(["demand", "quotes", id], id ? `/demand/${id}/quotes` : null);
}

export interface DemandSummary {
  by_crop?: DemandAggregateRow[];
  by_state?: { state?: string; quantity_kg?: number; count?: number }[];
  total_open_kg?: number;
  total_open?: number;
  items?: { key?: string; label?: string; quantity_kg?: number; count?: number }[];
  /** Real `GET /demand/meta/summary` fields. */
  rows?: DemandAggregateRow[];
  totals?: {
    demand_count?: number;
    quantity_kg?: number;
    remaining_kg?: number;
    crops?: number;
    states?: number;
  };
  generated_from?: string;
  filters?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface DemandAggregateRow {
  crop_id?: string;
  crop_name?: string;
  state?: string | null;
  demand_count?: number;
  quantity_kg?: number;
  remaining_kg?: number;
  buyers?: number;
  earliest_required_by?: string | null;
}

export function useDemandSummary(params: QueryParams = {}) {
  return useApiQuery<DemandSummary>(["demand", "summary", params], "/demand/meta/summary", { params });
}

export interface DemandPayload {
  crop_id: string;
  quantity: number;
  unit: string;
  quality_grade_min?: string;
  max_unit_price?: number;
  budget_min?: number;
  budget_max?: number;
  delivery_address?: string;
  state?: string;
  lga?: string;
  required_by?: string;
  notes?: string;
  is_recurring?: boolean;
  recurrence_rule?: string;
}

export function useCreateDemand() {
  return useApiMutation<Demand, DemandPayload>((payload) => api.post<Demand>("/demand", payload), [["demand"]]);
}

export function useUpdateDemand(id: string) {
  return useApiMutation<Demand, Partial<DemandPayload>>(
    (payload) => api.patch<Demand>(`/demand/${id}`, payload),
    [["demand"]],
  );
}

export function useCloseDemand() {
  return useApiMutation<Demand, string>((id) => api.post<Demand>(`/demand/${id}/close`), [["demand"]]);
}

export function useRecurringDemand() {
  return useApiMutation<Demand, { id: string; recurrence_rule: string }>(
    ({ id, recurrence_rule }) => api.post<Demand>(`/demand/${id}/recurring`, { recurrence_rule }),
    [["demand"]],
  );
}
