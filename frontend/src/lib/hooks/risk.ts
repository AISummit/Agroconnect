"use client";

import { api } from "../api/client";
import type { Page, RiskAlert, RiskDashboard } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useRiskAlerts(params: QueryParams = {}) {
  return useApiQuery<Page<RiskAlert>>(["risk", "alerts", params], "/risk/alerts", { params, keepPrevious: true });
}

export function useRiskDashboard() {
  return useApiQuery<RiskDashboard>(["risk", "dashboard"], "/risk/dashboard");
}

export function useRiskScan() {
  return useApiMutation<Record<string, unknown>, { scope?: string } | void>(
    (payload) => api.post("/risk/scan", payload ?? {}),
    [["risk"]],
  );
}

export function useReviewRiskAlert() {
  return useApiMutation<RiskAlert, { id: string; status?: string; note?: string }>(
    ({ id, ...body }) => api.post<RiskAlert>(`/risk/alerts/${id}/review`, body),
    [["risk"]],
  );
}
