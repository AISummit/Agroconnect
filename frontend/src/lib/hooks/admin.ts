"use client";

import { api } from "../api/client";
import type {
  AdminHealth,
  AdminUser,
  AuditLog,
  Page,
  PlatformConfig,
  SupportTicket,
  Transaction,
  VerificationQueue,
} from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";
import type { Listing } from "../api/types";

export function useAdminUsers(params: QueryParams = {}) {
  return useApiQuery<Page<AdminUser>>(["admin", "users", params], "/admin/users", { params, keepPrevious: true });
}

export function useUpdateAdminUser() {
  return useApiMutation<AdminUser, { id: string; role?: string; is_active?: boolean; verification_status?: string }>(
    ({ id, ...body }) => api.patch<AdminUser>(`/admin/users/${id}`, body),
    [["admin", "users"]],
  );
}

export function useSuspendUser() {
  return useApiMutation<AdminUser, { id: string; reason?: string }>(
    ({ id, reason }) => api.post<AdminUser>(`/admin/users/${id}/suspend`, { reason }),
    [["admin", "users"]],
  );
}

export function useReactivateUser() {
  return useApiMutation<AdminUser, string>((id) => api.post<AdminUser>(`/admin/users/${id}/reactivate`), [["admin", "users"]]);
}

export function useVerifyUser() {
  return useApiMutation<AdminUser, string>((id) => api.post<AdminUser>(`/admin/users/${id}/verify`), [["admin", "users"]]);
}

export function useVerificationQueue() {
  return useApiQuery<VerificationQueue>(["admin", "verifications"], "/admin/verifications", { refetchInterval: 30_000 });
}

export function useDecideVerification() {
  return useApiMutation<Record<string, unknown>, { entity: string; id: string; decision: "approve" | "reject"; note?: string }>(
    ({ entity, id, ...body }) => api.post(`/admin/verifications/${entity}/${id}`, body),
    [["admin", "verifications"]],
  );
}

export function useAdminListings(params: QueryParams = {}) {
  return useApiQuery<Page<Listing>>(["admin", "listings", params], "/admin/listings", { params, keepPrevious: true });
}

export function useAdminModerateListing() {
  return useApiMutation<Listing, { id: string; decision: "approve" | "reject"; note?: string }>(
    ({ id, ...body }) => api.post<Listing>(`/admin/listings/${id}/moderate`, body),
    [["admin", "listings"], ["listings"]],
  );
}

export function useAdminTransactions(params: QueryParams = {}) {
  return useApiQuery<Page<Transaction>>(["admin", "transactions", params], "/admin/transactions", { params, keepPrevious: true });
}

export function useAdminHealth() {
  return useApiQuery<AdminHealth>(["admin", "health"], "/admin/health", { refetchInterval: 15_000 });
}

export function useAdminConfig() {
  return useApiQuery<PlatformConfig[] | Page<PlatformConfig> | Record<string, unknown>>(["admin", "config"], "/admin/config");
}

export function useUpdateAdminConfig() {
  return useApiMutation<PlatformConfig, { key: string; value: unknown; description?: string }>(
    ({ key, ...body }) => api.put<PlatformConfig>(`/admin/config/${key}`, body),
    [["admin", "config"]],
  );
}

export function useAuditLogs(params: QueryParams = {}) {
  return useApiQuery<Page<AuditLog>>(["admin", "audit-logs", params], "/admin/audit-logs", { params, keepPrevious: true });
}

export function useSupportTickets(params: QueryParams = {}) {
  return useApiQuery<Page<SupportTicket>>(["admin", "support-tickets", params], "/admin/support-tickets", { params, keepPrevious: true });
}

export function useCreateSupportTicket() {
  return useApiMutation<SupportTicket, { subject: string; body: string; category?: string; priority?: string }>(
    (payload) => api.post<SupportTicket>("/admin/support-tickets", payload),
    [["admin", "support-tickets"]],
  );
}

export function useUpdateSupportTicket() {
  return useApiMutation<SupportTicket, { id: string; status?: string; resolution?: string; priority?: string }>(
    ({ id, ...body }) => api.patch<SupportTicket>(`/admin/support-tickets/${id}`, body),
    [["admin", "support-tickets"]],
  );
}

export function useAdminUsage() {
  return useApiQuery<Record<string, unknown>>(["admin", "usage"], "/admin/usage");
}
