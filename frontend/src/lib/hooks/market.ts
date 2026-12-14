"use client";

import { api } from "../api/client";
import type {
  MarketComparison,
  MarketPrice,
  MarketRecommendation,
  MarketSource,
  MarketTrendPoint,
  Page,
  StalenessRow,
} from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useMarketPrices(params: QueryParams = {}) {
  return useApiQuery<Page<MarketPrice>>(["market", "prices", params], "/market/prices", { params, keepPrevious: true });
}

export function useMarketTrend(cropId: string | null | undefined, days = 30, params: QueryParams = {}) {
  return useApiQuery<MarketTrendPoint[] | { points?: MarketTrendPoint[]; series?: MarketTrendPoint[] }>(
    ["market", "trend", cropId, days, params],
    cropId ? `/market/prices/${cropId}/trend` : null,
    { params: { days, ...params } },
  );
}

export function useMarketComparison(params: QueryParams, enabled = true) {
  return useApiQuery<MarketComparison>(["market", "compare", params], "/market/compare", { params, enabled });
}

export function useMarketRecommendation(params: QueryParams, enabled = true) {
  return useApiQuery<MarketRecommendation>(["market", "recommendation", params], "/market/recommendation", { params, enabled });
}

export function useMarketSources() {
  return useApiQuery<MarketSource[] | Page<MarketSource>>(["market", "sources"], "/market/sources", { staleTime: 5 * 60_000 });
}

export function useMarketStaleness(params: QueryParams = {}) {
  return useApiQuery<StalenessRow[] | Page<StalenessRow>>(["market", "staleness", params], "/market/staleness", { params });
}

export function useRecordMarketPrice() {
  return useApiMutation<MarketPrice, Partial<MarketPrice> & { crop_id: string; market_name: string; state: string; price_per_unit: number; unit: string; observed_at: string }>(
    (payload) => api.post<MarketPrice>("/market/prices", payload),
    [["market"]],
  );
}
