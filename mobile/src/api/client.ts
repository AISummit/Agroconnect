/**
 * Typed HTTP client for the AGROCONNECT AI API.
 *
 * - one base URL (EXPO_PUBLIC_API_URL, default http://localhost:8000/api/v1)
 * - one error parser for the shared envelope {error:{code,message,details,request_id}}
 * - a single in-flight token refresh for concurrent 401s (refresh tokens rotate,
 *   so two parallel refreshes would invalidate each other)
 * - request timeouts so a dead 2G connection fails fast instead of hanging the UI
 */
import Constants from "expo-constants";

import type { ApiErrorEnvelope } from "./types";

const DEFAULT_BASE_URL = "http://localhost:8000/api/v1";

function resolveBaseUrl(): string {
  const fromEnv = process.env.EXPO_PUBLIC_API_URL;
  const fromConfig = (Constants.expoConfig?.extra as Record<string, unknown> | undefined)?.apiUrl;
  const raw = (fromEnv || (typeof fromConfig === "string" ? fromConfig : "") || DEFAULT_BASE_URL).trim();
  return raw.replace(/\/+$/, "");
}

export const API_BASE_URL = resolveBaseUrl();
export const DEFAULT_TIMEOUT_MS = 15000;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | null;

  constructor(args: {
    message: string;
    status: number;
    code?: string;
    details?: unknown;
    requestId?: string | null;
  }) {
    super(args.message);
    this.name = "ApiError";
    this.status = args.status;
    this.code = args.code || `http_${args.status}`;
    this.details = args.details ?? null;
    this.requestId = args.requestId ?? null;
  }

  /** 409 from the API means "your copy is stale" (see README conflict policy). */
  get isConflict(): boolean {
    return this.status === 409;
  }

  /** Network/timeout errors are retryable; validation errors are not. */
  get isRetryable(): boolean {
    return this.status === 0 || this.status === 408 || this.status === 429 || this.status >= 500;
  }

  get isNetworkError(): boolean {
    return this.status === 0;
  }
}

export class NetworkError extends ApiError {
  constructor(message = "Cannot reach AgroConnect. Check your connection.") {
    super({ message, status: 0, code: "network_error" });
    this.name = "NetworkError";
  }
}

export interface AuthBridge {
  /** Current access token, or null when signed out. */
  getAccessToken(): string | null;
  /**
   * Rotate the refresh token and return the new access token.
   * Must de-duplicate concurrent calls; returning null means "session dead".
   */
  refreshAccessToken(): Promise<string | null>;
  /** Called when a retry after refresh still returns 401. */
  onUnauthorized(): void;
}

let authBridge: AuthBridge | null = null;

export function configureApiAuth(bridge: AuthBridge | null): void {
  authBridge = bridge;
}

export type QueryValue = string | number | boolean | null | undefined | (string | number)[];
export type QueryParams = Record<string, QueryValue>;

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  query?: QueryParams;
  /** Send the bearer token. Defaults to true. */
  auth?: boolean;
  timeoutMs?: number;
  signal?: AbortSignal;
  /** Extra headers (e.g. a client-generated idempotency key). */
  headers?: Record<string, string>;
}

export function buildQueryString(query?: QueryParams): string {
  if (!query) return "";
  const parts: string[] = [];
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    const encodedKey = encodeURIComponent(key);
    if (Array.isArray(value)) {
      if (value.length === 0) continue;
      parts.push(`${encodedKey}=${encodeURIComponent(value.join(","))}`);
    } else {
      parts.push(`${encodedKey}=${encodeURIComponent(String(value))}`);
    }
  }
  return parts.length ? `?${parts.join("&")}` : "";
}

function isEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (typeof value !== "object" || value === null) return false;
  const error = (value as { error?: unknown }).error;
  return typeof error === "object" && error !== null && typeof (error as { message?: unknown }).message === "string";
}

async function toApiError(response: Response): Promise<ApiError> {
  let payload: unknown = null;
  const text = await response.text().catch(() => "");
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }
  if (isEnvelope(payload)) {
    return new ApiError({
      status: response.status,
      message: payload.error.message,
      code: payload.error.code,
      details: payload.error.details,
      requestId: payload.error.request_id ?? null,
    });
  }
  return new ApiError({
    status: response.status,
    message: text?.slice(0, 300) || `Request failed with status ${response.status}`,
  });
}

async function send(path: string, options: RequestOptions, accessToken: string | null): Promise<Response> {
  const url = `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}${buildQueryString(options.query)}`;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  if (options.signal) {
    if (options.signal.aborted) controller.abort();
    else options.signal.addEventListener("abort", () => controller.abort(), { once: true });
  }

  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
    ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
    ...(options.headers ?? {}),
  };

  try {
    return await fetch(url, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") {
      throw new ApiError({ message: "Request timed out. The network may be slow.", status: 408, code: "timeout" });
    }
    throw new NetworkError();
  } finally {
    clearTimeout(timeout);
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const useAuth = options.auth !== false;
  let accessToken = useAuth ? authBridge?.getAccessToken() ?? null : null;

  let response = await send(path, options, accessToken);

  // One refresh-and-retry cycle for an expired access token.
  if (response.status === 401 && useAuth && authBridge) {
    const refreshed = await authBridge.refreshAccessToken();
    if (refreshed) {
      accessToken = refreshed;
      response = await send(path, options, accessToken);
    }
    if (response.status === 401) authBridge.onUnauthorized();
  }

  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;

  const text = await response.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError({ message: "The server returned an unreadable response.", status: response.status, code: "invalid_json" });
  }
}

export interface UploadFile {
  uri: string;
  name: string;
  type: string;
}

/**
 * multipart/form-data upload. React Native streams the file from `uri`;
 * do not set Content-Type manually or the boundary is lost.
 */
export async function upload<T>(
  path: string,
  file: UploadFile,
  options: { field?: string; query?: QueryParams; timeoutMs?: number } = {},
): Promise<T> {
  const url = `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}${buildQueryString(options.query)}`;
  const form = new FormData();
  form.append(options.field ?? "file", {
    uri: file.uri,
    name: file.name,
    type: file.type,
  } as unknown as Blob);

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs ?? 60000);
  const token = authBridge?.getAccessToken() ?? null;

  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: {
        Accept: "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: form,
      signal: controller.signal,
    });
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") {
      throw new ApiError({ message: "Upload timed out.", status: 408, code: "timeout" });
    }
    throw new NetworkError("Upload failed: no connection.");
  } finally {
    clearTimeout(timeout);
  }

  if (response.status === 401 && authBridge) {
    const refreshed = await authBridge.refreshAccessToken();
    if (refreshed) {
      return upload<T>(path, file, options);
    }
    authBridge.onUnauthorized();
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}
