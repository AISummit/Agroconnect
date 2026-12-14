"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError, isBrowser, tokenStore } from "../api/client";
import type { LoginResponse, RegisterPayload, User } from "../api/types";
import { ROLE_PERMISSIONS } from "../constants";

type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  user: User | null;
  status: AuthStatus;
  permissions: string[];
  permissionsSource: "server" | "role_default";
  login: (identifier: string, password: string) => Promise<User>;
  register: (payload: RegisterPayload) => Promise<User>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  hasPermission: (permission: string) => boolean;
  hasRole: (...roles: string[]) => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

interface PermissionsResponse {
  permissions?: string[];
  effective?: string[];
  items?: string[];
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [permissions, setPermissions] = useState<string[]>([]);
  const [permissionsSource, setPermissionsSource] = useState<"server" | "role_default">("role_default");
  const mounted = useRef(true);

  const applyRoleDefaults = useCallback((nextUser: User | null) => {
    if (!nextUser) {
      setPermissions([]);
      setPermissionsSource("role_default");
      return;
    }
    setPermissions(ROLE_PERMISSIONS[nextUser.role] ?? []);
    setPermissionsSource("role_default");
  }, []);

  const loadPermissions = useCallback(async (nextUser: User | null) => {
    if (!nextUser) return;
    applyRoleDefaults(nextUser);
    try {
      const data = await api.get<PermissionsResponse>("/auth/permissions");
      const list = data.permissions ?? data.effective ?? data.items;
      if (Array.isArray(list)) {
        setPermissions(list);
        setPermissionsSource("server");
      }
    } catch {
      // Contract fallback: role defaults already applied above. The API stays authoritative
      // whenever it answers, so this is not fabricated data.
    }
  }, [applyRoleDefaults]);

  const hydrate = useCallback(async () => {
    const token = tokenStore.getAccess();
    if (!token && !tokenStore.getRefresh()) {
      setStatus("unauthenticated");
      setUser(null);
      applyRoleDefaults(null);
      return;
    }
    const cached = tokenStore.getUser();
    if (cached) {
      setUser(cached);
      setStatus("authenticated");
      applyRoleDefaults(cached);
    }
    try {
      const me = await api.get<User>("/users/me");
      if (!mounted.current) return;
      setUser(me);
      tokenStore.setUser(me);
      setStatus("authenticated");
      void loadPermissions(me);
    } catch (err) {
      if (!mounted.current) return;
      if (err instanceof ApiError && (err.isUnauthorized || err.isForbidden)) {
        tokenStore.clear();
        setUser(null);
        applyRoleDefaults(null);
        setStatus("unauthenticated");
      } else if (!cached) {
        setStatus("unauthenticated");
      }
    }
  }, [applyRoleDefaults, loadPermissions]);

  useEffect(() => {
    mounted.current = true;
    void hydrate();
    const onChange = () => {
      if (!tokenStore.getAccess()) {
        setUser(null);
        setStatus("unauthenticated");
        applyRoleDefaults(null);
      }
    };
    if (isBrowser) window.addEventListener("agroconnect:auth-change", onChange);
    return () => {
      mounted.current = false;
      if (isBrowser) window.removeEventListener("agroconnect:auth-change", onChange);
    };
  }, [applyRoleDefaults, hydrate]);

  const login = useCallback(async (identifier: string, password: string) => {
    const data = await api.post<LoginResponse>(
      "/auth/login",
      { identifier, password },
      { auth: false, retries: 0 },
    );
    tokenStore.setTokens({ access_token: data.access_token, refresh_token: data.refresh_token });
    tokenStore.setUser(data.user);
    setUser(data.user);
    setStatus("authenticated");
    void loadPermissions(data.user);
    return data.user;
  }, [loadPermissions]);

  const register = useCallback(async (payload: RegisterPayload) => {
    const data = await api.post<LoginResponse>("/auth/register", payload, { auth: false, retries: 0 });
    if (data?.access_token && data?.refresh_token) {
      tokenStore.setTokens({ access_token: data.access_token, refresh_token: data.refresh_token });
      tokenStore.setUser(data.user);
      setUser(data.user);
      setStatus("authenticated");
      void loadPermissions(data.user);
      return data.user;
    }
    const me = await api.get<User>("/users/me");
    setUser(me);
    tokenStore.setUser(me);
    setStatus("authenticated");
    return me;
  }, [loadPermissions]);

  const logout = useCallback(async () => {
    const refresh = tokenStore.getRefresh();
    try {
      await api.post("/auth/logout", refresh ? { refresh_token: refresh } : {});
    } catch {
      // Local session is cleared regardless; server-side revocation is best effort.
    }
    tokenStore.clear();
    setUser(null);
    setStatus("unauthenticated");
    applyRoleDefaults(null);
  }, [applyRoleDefaults]);

  const refreshUser = useCallback(async () => {
    try {
      const me = await api.get<User>("/users/me");
      setUser(me);
      tokenStore.setUser(me);
      setStatus("authenticated");
    } catch {
      // keep existing session on transient failure
    }
  }, []);

  const hasPermission = useCallback(
    (permission: string) => permissions.includes("*") || permissions.includes(permission),
    [permissions],
  );

  const hasRole = useCallback(
    (...roles: string[]) => !!user && roles.includes(user.role),
    [user],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      status,
      permissions,
      permissionsSource,
      login,
      register,
      logout,
      refreshUser,
      hasPermission,
      hasRole,
    }),
    [user, status, permissions, permissionsSource, login, register, logout, refreshUser, hasPermission, hasRole],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}

export function usePermissions() {
  const { permissions, permissionsSource, hasPermission } = useAuth();
  return {
    permissions,
    source: permissionsSource,
    can: hasPermission,
    canAny: (list: string[]) => list.some((p) => hasPermission(p)),
    canAll: (list: string[]) => list.every((p) => hasPermission(p)),
  };
}

export function useRequireAuth(redirectTo = "/login") {
  const { status, user } = useAuth();
  const router = useRouter();
  useEffect(() => {
    if (status === "unauthenticated") {
      const next = typeof window !== "undefined" ? window.location.pathname : "";
      router.replace(`${redirectTo}${next ? `?next=${encodeURIComponent(next)}` : ""}`);
    }
  }, [status, redirectTo, router]);
  return { status, user };
}
