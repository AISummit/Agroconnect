"use client";

import { api } from "../api/client";
import type { Crop, Page, Unit } from "../api/types";
import { useApiMutation, useApiQuery } from "./helpers";

export function useCrops() {
  return useApiQuery<Page<Crop> | Crop[]>(["crops"], "/crops", { staleTime: 10 * 60_000 });
}

export function useCrop(id: string | null | undefined) {
  return useApiQuery<Crop>(["crop", id], id ? `/crops/${id}` : null);
}

export function useUnits() {
  return useApiQuery<Page<Unit> | Unit[]>(["crops", "units"], "/crops/units", { staleTime: 10 * 60_000 });
}

export function useConvertUnits() {
  return useApiMutation<{ quantity_kg?: number; kilograms?: number; factor?: number; unit?: string }, { quantity: number; from_unit: string; to_unit: string; crop_id?: string }>(
    (body) => api.post("/crops/convert", body),
  );
}
