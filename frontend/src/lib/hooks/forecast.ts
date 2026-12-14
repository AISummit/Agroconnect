"use client";

import { api } from "../api/client";
import type { Forecast, ForecastModel, Page } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useForecasts(params: QueryParams = {}) {
  return useApiQuery<Page<Forecast>>(["forecast", params], "/forecast", { params });
}

export function useForecast(id: string | null | undefined) {
  return useApiQuery<Forecast>(["forecast", "detail", id], id ? `/forecast/${id}` : null);
}

export function useForecastModels() {
  return useApiQuery<ForecastModel[] | Page<ForecastModel>>(["forecast", "models"], "/forecast/models", { staleTime: 5 * 60_000 });
}

export function useRunForecast() {
  return useApiMutation<Forecast | Forecast[], { kind: string; crop_id?: string; state?: string; horizon_days?: number }>(
    (payload) => api.post("/forecast/run", payload),
    [["forecast"]],
  );
}

export function useTrainForecast() {
  return useApiMutation<Record<string, unknown>, { kind?: string; crop_id?: string; state?: string }>(
    (payload) => api.post("/forecast/train", payload),
    [["forecast"]],
  );
}
