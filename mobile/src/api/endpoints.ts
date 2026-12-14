/**
 * One function per endpoint the app uses. Paths come from docs/BUILD_CONTRACT.md
 * and are relative to EXPO_PUBLIC_API_URL (which already ends in /api/v1).
 */
import { request, upload } from "./client";
import type { QueryParams, UploadFile } from "./client";
import type {
  AppNotification,
  Crop,
  DashboardPayload,
  DemandRequest,
  ImageUploadResult,
  Listing,
  ListingCreatePayload,
  ListingFiltersMeta,
  ListingImage,
  ListingUpdatePayload,
  LoginResponse,
  OrderSummary,
  Page,
  PreferencesUpdate,
  UnreadCount,
  User,
  UserPreferences,
} from "./types";

/* ------------------------------- auth ---------------------------------- */

export const authApi = {
  login(identifier: string, password: string): Promise<LoginResponse> {
    return request<LoginResponse>("/auth/login", {
      method: "POST",
      auth: false,
      body: { identifier: identifier.trim(), password },
    });
  },
  refresh(refreshToken: string): Promise<LoginResponse> {
    return request<LoginResponse>("/auth/refresh", {
      method: "POST",
      auth: false,
      body: { refresh_token: refreshToken },
    });
  },
  logout(refreshToken: string | null, allDevices = false): Promise<unknown> {
    return request<unknown>("/auth/logout", {
      method: "POST",
      body: refreshToken ? { refresh_token: refreshToken, all_devices: allDevices } : { all_devices: allDevices },
    });
  },
  me(): Promise<User> {
    return request<User>("/users/me");
  },
};

/* ------------------------------- users --------------------------------- */

export const usersApi = {
  me(): Promise<User> {
    return request<User>("/users/me");
  },
  getPreferences(): Promise<UserPreferences> {
    return request<UserPreferences>("/users/me/preferences");
  },
  updatePreferences(payload: PreferencesUpdate): Promise<UserPreferences> {
    return request<UserPreferences>("/users/me/preferences", { method: "PUT", body: payload });
  },
  /**
   * Push registration goes through the preferences endpoint: the backend merges
   * `extra` into the stored preference document, so extra.fcm_token survives and
   * is echoed back in PreferencesOut.extra.
   */
  savePushToken(token: string, platform: string): Promise<UserPreferences> {
    return request<UserPreferences>("/users/me/preferences", {
      method: "PUT",
      body: {
        notification_flags: { push: true },
        extra: { fcm_token: token, push_provider: "expo", push_platform: platform },
      } satisfies PreferencesUpdate,
    });
  },
};

/* ------------------------------ analytics ------------------------------ */

export const analyticsApi = {
  dashboard(role: string): Promise<DashboardPayload> {
    return request<DashboardPayload>(`/analytics/dashboard/${encodeURIComponent(role)}`);
  },
};

/* ------------------------------- crops --------------------------------- */

export const cropsApi = {
  list(query?: QueryParams): Promise<Page<Crop>> {
    return request<Page<Crop>>("/crops", { query: { per_page: 100, ...query } });
  },
};

/* ------------------------------ listings ------------------------------- */

export interface ListingSearchQuery {
  q?: string;
  crop_id?: string;
  state?: string;
  lga?: string;
  grade?: string;
  min_price?: number;
  max_price?: number;
  available_before?: string;
  radius_km?: number;
  lat?: number;
  lon?: number;
  status?: string;
  farmer_id?: string;
  sort?: string;
  page?: number;
  per_page?: number;
}

export const listingsApi = {
  search(query: ListingSearchQuery = {}): Promise<Page<Listing>> {
    return request<Page<Listing>>("/listings", { query: query as QueryParams });
  },
  mine(query: { status?: string; page?: number; per_page?: number } = {}): Promise<Page<Listing>> {
    return request<Page<Listing>>("/listings/mine", { query: query as QueryParams });
  },
  get(id: string): Promise<Listing> {
    return request<Listing>(`/listings/${encodeURIComponent(id)}`);
  },
  filtersMeta(): Promise<ListingFiltersMeta> {
    return request<ListingFiltersMeta>("/listings/meta/filters", { auth: false });
  },
  create(payload: ListingCreatePayload, idempotencyKey?: string): Promise<Listing> {
    return request<Listing>("/listings", {
      method: "POST",
      body: payload,
      headers: idempotencyKey ? { "X-Idempotency-Key": idempotencyKey } : undefined,
    });
  },
  update(id: string, payload: ListingUpdatePayload): Promise<Listing> {
    return request<Listing>(`/listings/${encodeURIComponent(id)}`, { method: "PATCH", body: payload });
  },
  submit(id: string): Promise<Listing> {
    return request<Listing>(`/listings/${encodeURIComponent(id)}/submit`, { method: "POST" });
  },
  uploadImage(listingId: string, file: UploadFile): Promise<ListingImage> {
    return upload<ListingImage>(`/listings/${encodeURIComponent(listingId)}/images`, file);
  },
  uploadDraftImage(file: UploadFile): Promise<ImageUploadResult> {
    return upload<ImageUploadResult>("/uploads/image", file, { query: { subdir: "listings" } });
  },
};

/* ------------------------------- demand -------------------------------- */

export const demandApi = {
  list(query: { crop_id?: string; state?: string; status?: string; page?: number; per_page?: number } = {}): Promise<
    Page<DemandRequest>
  > {
    return request<Page<DemandRequest>>("/demand", { query: query as QueryParams });
  },
  mine(query: { status?: string; page?: number; per_page?: number } = {}): Promise<Page<DemandRequest>> {
    return request<Page<DemandRequest>>("/demand/mine", { query: query as QueryParams });
  },
};

/* ------------------------------- orders -------------------------------- */

export const ordersApi = {
  list(query: { status?: string; payment_status?: string; page?: number; per_page?: number } = {}): Promise<
    Page<OrderSummary>
  > {
    return request<Page<OrderSummary>>("/orders", { query: query as QueryParams });
  },
};

/* ---------------------------- notifications ---------------------------- */

function parseUnread(payload: unknown): number {
  if (typeof payload === "number") return payload;
  if (payload && typeof payload === "object") {
    const record = payload as Record<string, unknown>;
    for (const key of ["unread", "count", "unread_count", "total"]) {
      const value = record[key];
      if (typeof value === "number") return value;
    }
  }
  return 0;
}

export const notificationsApi = {
  list(query: { page?: number; per_page?: number } = {}): Promise<Page<AppNotification>> {
    return request<Page<AppNotification>>("/notifications", { query: query as QueryParams });
  },
  async unreadCount(): Promise<number> {
    const payload = await request<UnreadCount | number>("/notifications/unread-count");
    return parseUnread(payload);
  },
  markRead(id: string): Promise<unknown> {
    return request<unknown>(`/notifications/${encodeURIComponent(id)}/read`, { method: "POST" });
  },
  markAllRead(): Promise<unknown> {
    return request<unknown>("/notifications/read-all", { method: "POST" });
  },
};
