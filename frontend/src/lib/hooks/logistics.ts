"use client";

import { api } from "../api/client";
import type {
  Delivery,
  LogisticsEstimate,
  Page,
  ResolvedVehicle,
  StorageProvider,
  TransporterProfile,
  Vehicle,
  VehicleAvailability,
} from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useTransporters(params: QueryParams = {}) {
  return useApiQuery<Page<TransporterProfile> | TransporterProfile[]>(["logistics", "transporters", params], "/logistics/transporters", { params });
}

export function useMyTransporter() {
  return useApiQuery<TransporterProfile>(["logistics", "transporters", "me"], "/logistics/transporters/me");
}

export function useVehicles(params: QueryParams = {}) {
  return useApiQuery<Page<Vehicle> | Vehicle[]>(["logistics", "vehicles", params], "/logistics/vehicles", { params });
}

export interface VehiclePayload {
  plate_number: string;
  vehicle_type: string;
  capacity_kg: number;
  capacity_crates?: number;
  refrigerated: boolean;
  length_m?: number;
}

export function useCreateVehicle() {
  return useApiMutation<Vehicle, VehiclePayload>(
    (payload) => api.post<Vehicle>("/logistics/vehicles", payload),
    [["logistics"]],
  );
}

export function useUpdateVehicle(id: string) {
  return useApiMutation<Vehicle, Partial<VehiclePayload> & { is_active?: boolean }>(
    (payload) => api.patch<Vehicle>(`/logistics/vehicles/${id}`, payload),
    [["logistics"]],
  );
}

export function useAvailability(params: QueryParams = {}) {
  return useApiQuery<Page<VehicleAvailability> | VehicleAvailability[]>(
    ["logistics", "availability", params],
    "/logistics/availability",
    { params },
  );
}

export interface AvailabilityPayload {
  vehicle_id: string;
  available_from: string;
  available_to?: string;
  origin_state?: string;
  destination_states?: string[];
  rate_per_km?: number;
  rate_per_trip?: number;
}

export function useCreateAvailability() {
  return useApiMutation<VehicleAvailability, AvailabilityPayload>(
    (payload) => api.post<VehicleAvailability>("/logistics/availability", payload),
    [["logistics"]],
  );
}

export interface EstimatePayload {
  pickup_state?: string;
  dropoff_state?: string;
  pickup_lat?: number;
  pickup_lon?: number;
  dropoff_lat?: number;
  dropoff_lon?: number;
  weight_kg: number;
  refrigerated?: boolean;
}

export function useLogisticsEstimate() {
  return useApiMutation<LogisticsEstimate, EstimatePayload>((payload) => api.post<LogisticsEstimate>("/logistics/estimate", payload));
}

export function useAvailableVehicles(params: QueryParams, enabled = true) {
  return useApiQuery<Page<ResolvedVehicle> | ResolvedVehicle[]>(
    ["logistics", "vehicles", "available", params],
    "/logistics/vehicles/available",
    { params, enabled },
  );
}

export function useAssignDelivery() {
  return useApiMutation<Delivery, { order_id: string; vehicle_id: string }>(
    (payload) => api.post<Delivery>("/logistics/assign", payload),
    [["logistics"], ["orders"]],
  );
}

export function useConsolidate() {
  return useApiMutation<{ feasible?: boolean; combined_cost?: number; savings?: number; [key: string]: unknown }, { order_ids: string[] }>(
    (payload) => api.post("/logistics/consolidate", payload),
    [["logistics"]],
  );
}

export function useStorageProviders(params: QueryParams = {}) {
  return useApiQuery<Page<StorageProvider> | StorageProvider[]>(["storage", "providers", params], "/storage/providers", { params });
}

export function useReserveStorage() {
  return useApiMutation<Record<string, unknown>, { id: string; days: number; quantity_kg?: number }>(
    ({ id, ...body }) => api.post(`/storage/providers/${id}/reserve`, body),
    [["storage"]],
  );
}

export function useDeliveries(params: QueryParams = {}) {
  return useApiQuery<Page<Delivery>>(["deliveries", params], "/deliveries", { params, keepPrevious: true });
}

export function useDelivery(id: string | null | undefined) {
  return useApiQuery<Delivery>(["delivery", id], id ? `/deliveries/${id}` : null);
}

export function useDeliveryTracking(id: string | null | undefined) {
  return useApiQuery<Page<Delivery> | Delivery>(["delivery", id, "tracking"], id ? `/deliveries/${id}/tracking` : null);
}

export function useUpdateDeliveryStatus() {
  return useApiMutation<Delivery, { id: string; status: string; note?: string; location?: string }>(
    ({ id, ...body }) => api.post<Delivery>(`/deliveries/${id}/status`, body),
    [["deliveries"], ["delivery"]],
  );
}

export function useUploadDeliveryProof() {
  return useApiMutation<Delivery, { id: string; file: File; signature_name: string; notes?: string }>(
    ({ id, file, signature_name, notes }) => {
      const form = new FormData();
      form.append("photo", file);
      form.append("signature_name", signature_name);
      if (notes) form.append("notes", notes);
      return api.upload<Delivery>(`/deliveries/${id}/proof`, form);
    },
    [["deliveries"], ["delivery"]],
  );
}

export function useConfirmDelivery() {
  return useApiMutation<Delivery, string>((id) => api.post<Delivery>(`/deliveries/${id}/confirm`), [["deliveries"]]);
}
