"use client";

import { api } from "../api/client";
import type { AnalyticsDefinitions, CooperativeDashboard, ImpactSummary, Page, RoleDashboard } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useImpact(params: QueryParams = {}) {
  return useApiQuery<ImpactSummary>(["analytics", "impact", params], "/analytics/impact", { params, staleTime: 60_000 });
}

export function useImpactRegional(params: QueryParams = {}) {
  return useApiQuery<ImpactSummary>(["analytics", "impact", "regional", params], "/analytics/impact/regional", { params });
}

export function useMarketplaceAnalytics(params: QueryParams = {}) {
  return useApiQuery<Record<string, unknown>>(["analytics", "marketplace", params], "/analytics/marketplace", { params });
}

export function useRoleDashboard(role: string | null | undefined) {
  return useApiQuery<RoleDashboard>(["analytics", "dashboard", role], role ? `/analytics/dashboard/${role}` : null);
}

export function useCooperativeDashboard() {
  return useApiQuery<CooperativeDashboard>(
    ["analytics", "dashboard", "cooperative_manager"],
    "/analytics/dashboard/cooperative_manager",
  );
}

export function useMetricDefinitions() {
  return useApiQuery<AnalyticsDefinitions>(["analytics", "definitions"], "/analytics/metrics/definitions", {
    staleTime: 10 * 60_000,
  });
}

export function useSnapshotImpact() {
  return useApiMutation<Record<string, unknown>, { period?: string } | void>(
    (payload) => api.post("/analytics/impact/snapshot", payload ?? {}),
    [["analytics"]],
  );
}

export type { Page };
