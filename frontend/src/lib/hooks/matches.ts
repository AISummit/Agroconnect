"use client";

import { api } from "../api/client";
import type { Match, Page } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useMatches(params: QueryParams = {}) {
  return useApiQuery<Page<Match>>(["matches", params], "/matches", { params, keepPrevious: true });
}

export function useMatch(id: string | null | undefined) {
  return useApiQuery<Match>(["match", id], id ? `/matches/${id}` : null);
}

export interface MatchWeights {
  weights?: Record<string, number>;
  description?: string;
  [key: string]: unknown;
}

export function useMatchWeights() {
  return useApiQuery<MatchWeights>(["matches", "weights"], "/matches/weights", { staleTime: 10 * 60_000 });
}

export function useRunMatches() {
  return useApiMutation<{ matches?: Match[]; items?: Match[]; count?: number }, { listing_id?: string; demand_id?: string; limit?: number }>(
    (body) => api.post("/matches/run", body),
    [["matches"], ["listings"], ["demand"]],
  );
}

export function useAcceptMatch() {
  return useApiMutation<Match, string>((id) => api.post<Match>(`/matches/${id}/accept`), [["matches"]]);
}

export function useRejectMatch() {
  return useApiMutation<Match, string>((id) => api.post<Match>(`/matches/${id}/reject`), [["matches"]]);
}
