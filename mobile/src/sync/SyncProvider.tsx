/**
 * Android/iOS connectivity wiring for the sync engine.
 *
 * - NetInfo tells us when a connection appears; a reconnect triggers a pass.
 * - The app coming back to the foreground triggers a pass.
 * - A 60 s timer retries items whose backoff has expired (cheap: one AsyncStorage
 *   read when the queue is empty, no network call).
 */
import NetInfo from "@react-native-community/netinfo";
import React, { createContext, useContext, useEffect, useSyncExternalStore } from "react";
import { AppState } from "react-native";

import { useAuth } from "../auth/AuthProvider";
import { syncEngine, type SyncSnapshot } from "./syncEngine";

const SyncContext = createContext<SyncSnapshot | null>(null);

export function SyncProvider({ children }: { children: React.ReactNode }) {
  const { status } = useAuth();
  const snapshot = useSyncExternalStore(
    (listener) => syncEngine.subscribe(listener),
    () => syncEngine.getSnapshot(),
    () => syncEngine.getSnapshot(),
  );

  useEffect(() => {
    void syncEngine.init();

    const unsubscribeNet = NetInfo.addEventListener((state) => {
      const online = Boolean(state.isConnected) && state.isInternetReachable !== false;
      syncEngine.setOnline(online);
    });

    const appState = AppState.addEventListener("change", (next) => {
      if (next === "active") void syncEngine.runSync("foreground");
    });

    const timer = setInterval(() => {
      const current = syncEngine.getSnapshot();
      if (current.online && current.pending > 0 && !current.syncing) {
        void syncEngine.runSync("timer");
      }
    }, 60_000);

    return () => {
      unsubscribeNet();
      appState.remove();
      clearInterval(timer);
    };
  }, []);

  // After a successful sign-in, drain queue items that belong to this account.
  // Deferred a tick so AuthProvider has registered the API client's token bridge.
  useEffect(() => {
    if (status !== "authenticated") return;
    const timer = setTimeout(() => void syncEngine.runSync("signed-in"), 0);
    return () => clearTimeout(timer);
  }, [status]);

  return <SyncContext.Provider value={snapshot}>{children}</SyncContext.Provider>;
}

export function useSync(): SyncSnapshot {
  const ctx = useContext(SyncContext);
  if (!ctx) throw new Error("useSync must be used inside <SyncProvider>");
  return ctx;
}
