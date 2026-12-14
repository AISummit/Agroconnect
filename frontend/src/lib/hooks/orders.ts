"use client";

import { api } from "../api/client";
import type { Invoice, Order, OrderStats, OrderTimelineEvent, Page } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useOrders(params: QueryParams = {}) {
  return useApiQuery<Page<Order>>(["orders", params], "/orders", { params, keepPrevious: true });
}

export function useOrder(id: string | null | undefined) {
  return useApiQuery<Order>(["order", id], id ? `/orders/${id}` : null);
}

export function useOrderTimeline(id: string | null | undefined) {
  return useApiQuery<OrderTimelineEvent[] | Page<OrderTimelineEvent>>(
    ["order", id, "timeline"],
    id ? `/orders/${id}/timeline` : null,
  );
}

export function useOrderInvoice(id: string | null | undefined) {
  return useApiQuery<Invoice>(["order", id, "invoice"], id ? `/orders/${id}/invoice` : null);
}

export function useOrderReceipt(id: string | null | undefined) {
  return useApiQuery<Invoice>(["order", id, "receipt"], id ? `/orders/${id}/receipt` : null);
}

export function useOrderStats(params: QueryParams = {}) {
  return useApiQuery<OrderStats>(["orders", "stats", params], "/orders/stats/summary", { params });
}

export interface OrderCreatePayload {
  listing_id?: string;
  demand_id?: string;
  quote_id?: string;
  quantity: number;
  unit?: string;
  delivery_address?: string;
  required_by?: string;
  idempotency_key?: string;
}

export function useCreateOrder() {
  return useApiMutation<Order, OrderCreatePayload>((payload) => api.post<Order>("/orders", payload), [["orders"]]);
}

export function useUpdateOrder(id: string) {
  return useApiMutation<Order, Partial<OrderCreatePayload>>(
    (payload) => api.patch<Order>(`/orders/${id}`, payload),
    [["order", id], ["orders"]],
  );
}

export function useSubmitOrder() {
  return useApiMutation<Order, string>((id) => api.post<Order>(`/orders/${id}/submit`), [["orders"]]);
}

export function useApproveOrder() {
  return useApiMutation<Order, string>((id) => api.post<Order>(`/orders/${id}/approve`), [["orders"]]);
}

export function useCancelOrder() {
  return useApiMutation<Order, { id: string; reason?: string }>(
    ({ id, reason }) => api.post<Order>(`/orders/${id}/cancel`, { reason }),
    [["orders"]],
  );
}

export function useAdvanceOrder() {
  return useApiMutation<Order, { id: string; status: string; note?: string }>(
    ({ id, status, note }) => api.post<Order>(`/orders/${id}/advance`, { status, note }),
    [["orders"]],
  );
}
