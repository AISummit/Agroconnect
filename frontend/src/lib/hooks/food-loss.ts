"use client";

import { api } from "../api/client";
import type { FoodLossDashboard, FoodLossRisk, Page } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useFoodLossRisks(params: QueryParams = {}) {
  return useApiQuery<Page<FoodLossRisk> | FoodLossRisk[]>(["food-loss", "risks", params], "/food-loss/risks", { params });
}

export function useFoodLossUrgency(listingId: string | null | undefined) {
  return useApiQuery<FoodLossRisk>(["food-loss", "urgency", listingId], listingId ? `/food-loss/urgency/${listingId}` : null);
}

export function useFoodLossDashboard(params: QueryParams = {}) {
  return useApiQuery<FoodLossDashboard>(["food-loss", "dashboard", params], "/food-loss/dashboard", { params });
}

export function useRunFoodLossAlerts() {
  return useApiMutation<Record<string, unknown>, { dry_run?: boolean } | void>(
    (payload) => api.post("/food-loss/alerts/run", payload ?? {}),
    [["food-loss"]],
  );
}

export function useVerifyRescue() {
  return useApiMutation<Record<string, unknown>, { order_id: string }>(
    ({ order_id }) => api.post(`/food-loss/rescue/${order_id}/verify`),
    [["food-loss"]],
  );
}
