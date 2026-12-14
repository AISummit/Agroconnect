"use client";

import { api } from "../api/client";
import type { AuthSession, Page } from "../api/types";
import { useApiMutation, useApiQuery } from "./helpers";

export function useAuthSessions() {
  return useApiQuery<AuthSession[] | Page<AuthSession>>(["auth", "sessions"], "/auth/sessions");
}

export function useRevokeSession() {
  return useApiMutation<null, string>((id) => api.delete<null>(`/auth/sessions/${id}`), [["auth", "sessions"]]);
}

export function useForgotPassword() {
  return useApiMutation<Record<string, unknown>, { identifier: string }>(
    (payload) => api.post("/auth/password/forgot", payload, { auth: false, retries: 0 }),
  );
}

export function useResetPassword() {
  return useApiMutation<Record<string, unknown>, { token: string; password: string }>(
    (payload) => api.post("/auth/password/reset", payload, { auth: false, retries: 0 }),
  );
}

export function useRequestOtp() {
  return useApiMutation<Record<string, unknown>, { identifier?: string; channel?: string } | void>(
    (payload) => api.post("/auth/verify/request", payload ?? {}),
  );
}

export function useConfirmOtp() {
  return useApiMutation<Record<string, unknown>, { identifier?: string; code: string }>(
    (payload) => api.post("/auth/verify/confirm", payload),
  );
}

export function useEnableMfa() {
  return useApiMutation<Record<string, unknown>, void>(() => api.post("/auth/mfa/enable"));
}

export function useVerifyMfa() {
  return useApiMutation<Record<string, unknown>, { code: string }>((payload) => api.post("/auth/mfa/verify", payload));
}

export function useDisableMfa() {
  return useApiMutation<Record<string, unknown>, { code?: string } | void>((payload) => api.post("/auth/mfa/disable", payload ?? {}));
}
