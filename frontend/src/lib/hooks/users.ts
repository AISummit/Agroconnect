"use client";

import { useEffect } from "react";
import { api } from "../api/client";
import type { BuyerAnalytics, FarmerAnalytics, FarmerProfile, Page, User } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useCurrentUser() {
  return useApiQuery<User>(["users", "me"], "/users/me");
}

export function useUpdateProfile() {
  return useApiMutation<User, Partial<Pick<User, "full_name" | "phone" | "state" | "lga" | "locale">>>(
    (payload) => api.patch<User>("/users/me", payload),
    [["users", "me"]],
  );
}

export function useUploadAvatar() {
  return useApiMutation<User, File>((file) => {
    const form = new FormData();
    form.append("file", file);
    return api.upload<User>("/users/me/avatar", form);
  }, [["users", "me"]]);
}

export function useChangePassword() {
  return useApiMutation<Record<string, unknown>, { current_password: string; new_password: string }>(
    (payload) => api.post("/users/me/password", payload),
  );
}

export function useUserPreferences() {
  return useApiQuery<Record<string, unknown>>(["users", "me", "preferences"], "/users/me/preferences");
}

export function useUpdateUserPreferences() {
  return useApiMutation<Record<string, unknown>, Record<string, unknown>>(
    (payload) => api.put("/users/me/preferences", payload),
    [["users", "me", "preferences"], ["users", "me"]],
  );
}

export function useUser(id: string | null | undefined) {
  return useApiQuery<User>(["users", id], id ? `/users/${id}` : null);
}

export function useFarmerProfile() {
  return useApiQuery<FarmerProfile>(["farmers", "me"], "/farmers/me");
}

export function useFarmerAnalytics() {
  return useApiQuery<FarmerAnalytics>(["farmers", "me", "analytics"], "/farmers/me/analytics");
}

export function useBuyerAnalytics() {
  return useApiQuery<BuyerAnalytics>(["buyers", "me", "analytics"], "/buyers/me/analytics");
}

export function useUpdateFarmerProfile() {
  return useApiMutation<FarmerProfile, Record<string, unknown>>(
    (payload) => api.patch<FarmerProfile>("/farmers/me", payload),
    [["farmers", "me"]],
  );
}

export function useUpdateBuyerProfile() {
  return useApiMutation<Record<string, unknown>, Record<string, unknown>>(
    (payload) => api.patch("/buyers/me", payload),
    [["buyers", "me"]],
  );
}

export function useLowDataPreference(enabled = true) {
  const query = useApiQuery<Record<string, unknown>>(["users", "me", "preferences"], "/users/me/preferences", { enabled });
  useEffect(() => {
    if (!enabled || typeof document === "undefined") return;
    const prefs = query.data;
    if (!prefs) return;
    const lowData = Boolean(prefs.low_data_mode);
    document.documentElement.classList.toggle("low-data", lowData);
  }, [query.data, enabled]);
  return query;
}

export interface CooperativeRecord {
  id: string;
  name: string;
  code?: string;
  state?: string;
  lga?: string | null;
  member_count?: number;
  is_verified?: boolean;
  contact_name?: string | null;
  contact_phone?: string | null;
  notes?: string | null;
  [key: string]: unknown;
}

export function useCooperatives(params: QueryParams = {}) {
  return useApiQuery<Page<CooperativeRecord> | CooperativeRecord[]>(["farmers", "cooperatives", params], "/farmers/cooperatives", { params });
}
