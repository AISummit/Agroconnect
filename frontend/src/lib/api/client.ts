import type { ApiErrorEnvelope, AuthTokens, LoginResponse, User } from "./types";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1"
).replace(/\/$/, "");

const ACCESS_KEY = "agroconnect.access_token";
const REFRESH_KEY = "agroconnect.refresh_token";
const USER_KEY = "agroconnect.user";

export const isBrowser = typeof window !== "undefined";

export const tokenStore = {
  getAccess(): string | null {
    if (!isBrowser) return null;
    try {
      return window.localStorage.getItem(ACCESS_KEY);
    } catch {
      return null;
    }
  },
  getRefresh(): string | null {
    if (!isBrowser) return null;
    try {
      return window.localStorage.getItem(REFRESH_KEY);
    } catch {
      return null;
    }
  },
  getUser(): User | null {
    if (!isBrowser) return null;
    try {
      const raw = window.localStorage.getItem(USER_KEY);
      return raw ? (JSON.parse(raw) as User) : null;
    } catch {
      return null;
    }
  },
  setTokens(tokens: Pick<AuthTokens, "access_token" | "refresh_token">) {
    if (!isBrowser) return;
    window.localStorage.setItem(ACCESS_KEY, tokens.access_token);
    window.localStorage.setItem(REFRESH_KEY, tokens.refresh_token);
    window.dispatchEvent(new Event("agroconnect:auth-change"));
  },
  setUser(user: User | null) {
    if (!isBrowser) return;
    if (user) window.localStorage.setItem(USER_KEY, JSON.stringify(user));
    else window.localStorage.removeItem(USER_KEY);
    window.dispatchEvent(new Event("agroconnect:auth-change"));
  },
  clear() {
    if (!isBrowser) return;
    window.localStorage.removeItem(ACCESS_KEY);
    window.localStorage.removeItem(REFRESH_KEY);
    window.localStorage.removeItem(USER_KEY);
    window.dispatchEvent(new Event("agroconnect:auth-change"));
  },
};

export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;
  requestId: string | null;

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
    this.details = args.details;
    this.requestId = args.requestId ?? null;
  }

  get isUnauthorized() {
    return this.status === 401;
  }
  get isForbidden() {
    return this.status === 403;
  }
  get isNotFound() {
    return this.status === 404;
  }
  get isNetwork() {
    return this.status === 0;
  }
  get isUnavailable() {
    return this.status === 503 || this.status === 0;
  }
}

export function parseErrorEnvelope(body: unknown): {
  code?: string;
  message?: string;
  details?: unknown;
  requestId?: string | null;
} {
  if (body && typeof body === "object" && "error" in body) {
    const env = body as ApiErrorEnvelope;
    if (env.error && typeof env.error === "object") {
      return {
        code: env.error.code,
        message: env.error.message,
        details: env.error.details,
        requestId: env.error.request_id ?? null,
      };
    }
  }
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return { message: detail };
  }
  return {};
}

export function toApiError(status: number, body: unknown, fallback: string): ApiError {
  const parsed = parseErrorEnvelope(body);
  let message = parsed.message || fallback;
  if (!parsed.message && Array.isArray(body) && body.length > 0) {
    const first = body[0] as { msg?: string };
    if (first?.msg) message = first.msg;
  }
  return new ApiError({
    status,
    code: parsed.code,
    message,
    details: parsed.details,
    requestId: parsed.requestId,
  });
}

export type QueryValue = string | number | boolean | null | undefined;
export type QueryParams = Record<string, QueryValue | QueryValue[]>;

export function buildQuery(params?: QueryParams): string {
  if (!params) return "";
  const search = new URLSearchParams();
  for (const [key, raw] of Object.entries(params)) {
    if (raw === undefined || raw === null || raw === "") continue;
    if (Array.isArray(raw)) {
      for (const v of raw) {
        if (v === undefined || v === null || v === "") continue;
        search.append(key, String(v));
      }
    } else {
      search.append(key, String(raw));
    }
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  params?: QueryParams;
  signal?: AbortSignal;
  auth?: boolean;
  headers?: Record<string, string>;
  retries?: number;
  timeoutMs?: number;
  formData?: FormData;
}

const RETRYABLE_STATUS = new Set([502, 503, 504]);

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    if (signal) {
      signal.addEventListener(
        "abort",
        () => {
          clearTimeout(timer);
          reject(new DOMException("Aborted", "AbortError"));
        },
        { once: true },
      );
    }
  });
}

let refreshPromise: Promise<boolean> | null = null;

async function refreshTokens(): Promise<boolean> {
  if (refreshPromise) return refreshPromise;
  const refresh = tokenStore.getRefresh();
  if (!refresh) return false;
  refreshPromise = (async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refresh }),
      });
      if (!res.ok) {
        tokenStore.clear();
        return false;
      }
      const data = (await res.json()) as Partial<LoginResponse>;
      if (!data.access_token || !data.refresh_token) {
        tokenStore.clear();
        return false;
      }
      tokenStore.setTokens({
        access_token: data.access_token,
        refresh_token: data.refresh_token,
      });
      if (data.user) tokenStore.setUser(data.user);
      return true;
    } catch {
      return false;
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

async function rawRequest(path: string, options: RequestOptions): Promise<Response> {
  const url = `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}${buildQuery(options.params)}`;
  const headers: Record<string, string> = { Accept: "application/json", ...(options.headers || {}) };
  const token = tokenStore.getAccess();
  if (options.auth !== false && token) headers.Authorization = `Bearer ${token}`;

  let body: BodyInit | undefined;
  if (options.formData) {
    body = options.formData;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs ?? 30_000);
  const onAbort = () => controller.abort();
  if (options.signal) {
    if (options.signal.aborted) controller.abort();
    else options.signal.addEventListener("abort", onAbort, { once: true });
  }
  try {
    return await fetch(url, {
      method: options.method || "GET",
      headers,
      body,
      signal: controller.signal,
      cache: "no-store",
    });
  } finally {
    clearTimeout(timeout);
    options.signal?.removeEventListener("abort", onAbort);
  }
}

async function readBody(res: Response): Promise<unknown> {
  if (res.status === 204) return null;
  const text = await res.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const maxRetries = options.retries ?? (options.method && options.method !== "GET" ? 0 : 2);
  let attempt = 0;
  let refreshed = false;

  for (;;) {
    let res: Response;
    try {
      res = await rawRequest(path, options);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError" && options.signal?.aborted) throw err;
      if (attempt < maxRetries) {
        attempt += 1;
        await sleep(300 * 2 ** (attempt - 1), options.signal);
        continue;
      }
      throw new ApiError({
        status: 0,
        code: "network_error",
        message: "Cannot reach the AGROCONNECT API. Check your connection and try again.",
      });
    }

    if (res.status === 401 && !refreshed && !path.startsWith("/auth/") && tokenStore.getRefresh()) {
      refreshed = true;
      const ok = await refreshTokens();
      if (ok) continue;
    }

    if (!res.ok && RETRYABLE_STATUS.has(res.status) && attempt < maxRetries) {
      attempt += 1;
      await sleep(300 * 2 ** (attempt - 1), options.signal);
      continue;
    }

    const body = await readBody(res);
    if (!res.ok) throw toApiError(res.status, body, `Request failed with status ${res.status}`);
    return body as T;
  }
}

export const api = {
  get<T>(path: string, options?: Omit<RequestOptions, "method" | "body">) {
    return request<T>(path, { ...options, method: "GET" });
  },
  post<T>(path: string, body?: unknown, options?: Omit<RequestOptions, "method" | "body">) {
    return request<T>(path, { ...options, method: "POST", body });
  },
  put<T>(path: string, body?: unknown, options?: Omit<RequestOptions, "method" | "body">) {
    return request<T>(path, { ...options, method: "PUT", body });
  },
  patch<T>(path: string, body?: unknown, options?: Omit<RequestOptions, "method" | "body">) {
    return request<T>(path, { ...options, method: "PATCH", body });
  },
  delete<T>(path: string, options?: Omit<RequestOptions, "method" | "body">) {
    return request<T>(path, { ...options, method: "DELETE" });
  },
  upload<T>(path: string, formData: FormData, options?: Omit<RequestOptions, "method" | "body" | "formData">) {
    return request<T>(path, { ...options, method: "POST", formData, retries: 0 });
  },
};

export function websocketUrl(topics: string[], token?: string | null): string {
  const base = API_BASE_URL.replace(/^http/, "ws");
  const params = new URLSearchParams({ topics: topics.join(",") });
  if (token) params.set("token", token);
  return `${base}/ws?${params.toString()}`;
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Something went wrong. Please try again.";
}
