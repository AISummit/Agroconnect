"use client";

import { useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Notification, NotificationPreferences, Page } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useNotifications(params: QueryParams = {}) {
  return useApiQuery<Page<Notification>>(["notifications", params], "/notifications", { params, keepPrevious: true });
}

export function useUnreadCount(enabled = true) {
  return useApiQuery<{ count?: number; unread?: number; unread_count?: number }>(
    ["notifications", "unread-count"],
    "/notifications/unread-count",
    { enabled, refetchInterval: 30_000 },
  );
}

export function useMarkNotificationRead() {
  const queryClient = useQueryClient();
  return useApiMutation<Notification, string>(async (id) => {
    const result = await api.post<Notification>(`/notifications/${id}/read`);
    void queryClient.invalidateQueries({ queryKey: ["notifications"] });
    return result;
  }, [["notifications"]]);
}

export function useMarkAllRead() {
  return useApiMutation<Record<string, unknown>, void>(
    () => api.post("/notifications/read-all"),
    [["notifications"]],
  );
}

export function useNotificationPreferences() {
  return useApiQuery<NotificationPreferences>(["notifications", "preferences"], "/notifications/preferences");
}

export function useUpdateNotificationPreferences() {
  return useApiMutation<NotificationPreferences, NotificationPreferences>(
    (payload) => api.put<NotificationPreferences>("/notifications/preferences", payload),
    [["notifications", "preferences"]],
  );
}

export function useTestNotification() {
  return useApiMutation<Record<string, unknown>, { channel?: string; title?: string; body?: string } | void>(
    (payload) => api.post("/notifications/test", payload ?? {}),
  );
}
