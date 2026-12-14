/**
 * Authentication state for the whole app.
 *
 * - persists the session in expo-secure-store (AsyncStorage on web)
 * - refreshes the access token once, de-duplicated, then signs out on 401
 * - exposes a stable bridge to the API client so a background sync can refresh
 *   tokens without a React context dependency
 */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { ApiError, configureApiAuth } from "../api/client";
import { authApi } from "../api/endpoints";
import type { LoginResponse, User } from "../api/types";
import { flushPendingPreferences } from "../settings/pendingPreferences";
import { setCurrentUserId } from "../store/currentUser";
import { clearSession, loadSession, saveSession } from "./session";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  status: AuthStatus;
  user: User | null;
  accessToken: string | null;
  signIn: (identifier: string, password: string) => Promise<User>;
  signOut: () => Promise<void>;
  refreshUser: () => Promise<void>;
  /** Role used for the dashboard route; defaults to farmer when unknown. */
  role: string;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<User | null>(null);
  const accessRef = useRef<string | null>(null);
  const refreshRef = useRef<string | null>(null);
  const refreshPromise = useRef<Promise<string | null> | null>(null);
  const [accessToken, setAccessToken] = useState<string | null>(null);

  const applyTokens = useCallback(async (tokens: LoginResponse) => {
    accessRef.current = tokens.access_token;
    refreshRef.current = tokens.refresh_token;
    setAccessToken(tokens.access_token);
    setUser(tokens.user);
    setStatus("authenticated");
    setCurrentUserId(tokens.user.id);
    await saveSession({
      accessToken: tokens.access_token,
      refreshToken: tokens.refresh_token,
      expiresAt: tokens.expires_at ?? null,
      user: tokens.user,
    });
  }, []);

  const doSignOut = useCallback(async (revoke: boolean) => {
    const refreshToken = refreshRef.current;
    accessRef.current = null;
    refreshRef.current = null;
    setCurrentUserId(null);
    setAccessToken(null);
    setUser(null);
    setStatus("unauthenticated");
    await clearSession();
    if (revoke && refreshToken) {
      try {
        await authApi.logout(refreshToken);
      } catch {
        // The local session is already gone; a failed revoke must not block logout.
      }
    }
  }, []);

  const refreshAccessToken = useCallback(async (): Promise<string | null> => {
    if (refreshPromise.current) return refreshPromise.current;
    const token = refreshRef.current;
    if (!token) return null;

    const pending = (async () => {
      try {
        const tokens = await authApi.refresh(token);
        await applyTokens(tokens);
        return tokens.access_token;
      } catch (error) {
        // A hard 4xx means the refresh token was rotated/revoked: end the session.
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
          await doSignOut(false);
        }
        return null;
      } finally {
        refreshPromise.current = null;
      }
    })();

    refreshPromise.current = pending;
    return pending;
  }, [applyTokens, doSignOut]);

  // Restore a persisted session once on boot.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const stored = await loadSession();
      if (cancelled) return;
      if (!stored) {
        setStatus("unauthenticated");
        return;
      }
      accessRef.current = stored.accessToken;
      refreshRef.current = stored.refreshToken;
      setCurrentUserId(stored.user.id);
      setAccessToken(stored.accessToken);
      setUser(stored.user);
      setStatus("authenticated");
      // Confirm the token still works; if not, the client refresh path handles it.
      try {
        const fresh = await authApi.me();
        if (!cancelled) {
          setUser(fresh);
          await saveSession({
            accessToken: accessRef.current ?? stored.accessToken,
            refreshToken: refreshRef.current ?? stored.refreshToken,
            expiresAt: stored.expiresAt,
            user: fresh,
          });
        }
      } catch {
        // Offline start: keep the cached user so the app opens offline.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Wire the API client to this provider (no React hooks inside the client).
  useEffect(() => {
    configureApiAuth({
      getAccessToken: () => accessRef.current,
      refreshAccessToken,
      onUnauthorized: () => {
        void doSignOut(false);
      },
    });
    return () => configureApiAuth(null);
  }, [doSignOut, refreshAccessToken]);

  const signIn = useCallback(
    async (identifier: string, password: string) => {
      const tokens = await authApi.login(identifier, password);
      await applyTokens(tokens);
      // A language/low-data choice made on the login screen is queued locally.
      void flushPendingPreferences();
      return tokens.user;
    },
    [applyTokens],
  );

  const signOut = useCallback(async () => {
    await doSignOut(true);
  }, [doSignOut]);

  const refreshUser = useCallback(async () => {
    try {
      const fresh = await authApi.me();
      setUser(fresh);
      if (accessRef.current && refreshRef.current) {
        await saveSession({
          accessToken: accessRef.current,
          refreshToken: refreshRef.current,
          expiresAt: null,
          user: fresh,
        });
      }
    } catch {
      // Keep the cached user; the caller shows its own error state.
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      accessToken,
      signIn,
      signOut,
      refreshUser,
      role: user?.role ?? "farmer",
    }),
    [status, user, accessToken, signIn, signOut, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
