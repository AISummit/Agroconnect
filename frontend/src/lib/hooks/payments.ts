"use client";

import { api } from "../api/client";
import type { Page, Payment } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function usePayments(params: QueryParams = {}) {
  return useApiQuery<Page<Payment>>(["payments", params], "/payments", { params });
}

export function useOrderPayments(orderId: string | null | undefined) {
  return useApiQuery<Page<Payment> | Payment[]>(
    ["order", orderId, "payments"],
    orderId ? `/orders/${orderId}/payments` : null,
  );
}

export function usePayment(id: string | null | undefined) {
  return useApiQuery<Payment>(["payment", id], id ? `/payments/${id}` : null);
}

export function useInitiatePayment() {
  return useApiMutation<Payment, { order_id: string }>(
    (body) => api.post<Payment>("/payments/initiate", body),
    [["payments"], ["orders"]],
  );
}

export function useVerifyPayment() {
  return useApiMutation<Payment, { reference: string }>(
    (body) => api.post<Payment>("/payments/verify", body),
    [["payments"], ["orders"]],
  );
}

export function useDemoPay() {
  return useApiMutation<Payment, string>(
    (reference) => api.post<Payment>(`/payments/demo/${reference}/pay`),
    [["payments"], ["orders"]],
  );
}

export function useRefundPayment() {
  return useApiMutation<Payment, { id: string; reason?: string }>(
    ({ id, reason }) => api.post<Payment>(`/payments/${id}/refund`, { reason }),
    [["payments"], ["orders"]],
  );
}
