/**
 * App preferences: language (en/yo) and low-data mode.
 *
 * The phone copy is authoritative for immediate UI feedback; the server copy
 * (/users/me/preferences) is written best-effort. When that write fails the
 * change is kept in a pending slot and retried by the sync engine, so a farmer
 * on 2G never loses a language choice.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { ApiError } from "../api/client";
import { usersApi } from "../api/endpoints";
import type { PreferencesUpdate } from "../api/types";
import { translations, type Language, type StringKey } from "../i18n/strings";
import { PENDING_PREFS_KEY, storePendingPreferences } from "./pendingPreferences";

const SETTINGS_KEY = "agroconnect.settings.v1";

export interface AppSettings {
  language: Language;
  lowDataMode: boolean;
}

const DEFAULTS: AppSettings = { language: "en", lowDataMode: false };

type Vars = Record<string, string | number>;

export function translate(language: Language, key: StringKey, vars?: Vars): string {
  const table = translations[language] ?? translations.en;
  const raw = table[key] ?? translations.en[key] ?? key;
  if (!vars) return raw;
  return raw.replace(/\{\{(\w+)\}\}/g, (match, name: string) => {
    const value = vars[name];
    return value === undefined ? match : String(value);
  });
}

interface SettingsContextValue extends AppSettings {
  t: (key: StringKey, vars?: Vars) => string;
  setLanguage: (language: Language) => Promise<void>;
  setLowDataMode: (enabled: boolean) => Promise<void>;
  /** True when a preferences write is still queued for the network. */
  pending: boolean;
}

const SettingsContext = createContext<SettingsContextValue | null>(null);

async function readSettings(): Promise<AppSettings> {
  try {
    const raw = await AsyncStorage.getItem(SETTINGS_KEY);
    if (!raw) return DEFAULTS;
    const parsed = JSON.parse(raw) as Partial<AppSettings>;
    return {
      language: parsed.language === "yo" ? "yo" : "en",
      lowDataMode: Boolean(parsed.lowDataMode),
    };
  } catch {
    return DEFAULTS;
  }
}

export function SettingsProvider({ children }: { children: React.ReactNode }) {
  const [settings, setSettings] = useState<AppSettings>(DEFAULTS);
  const [pending, setPending] = useState(false);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    (async () => {
      const stored = await readSettings();
      setSettings(stored);
      setPending(Boolean(await AsyncStorage.getItem(PENDING_PREFS_KEY)));
      setLoaded(true);
    })();
  }, []);

  const persist = useCallback(async (next: AppSettings, payload: PreferencesUpdate) => {
    setSettings(next);
    await AsyncStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
    try {
      await usersApi.updatePreferences(payload);
      setPending(false);
      await storePendingPreferences(null);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        // Chosen before signing in: keep it and push once the session exists.
        setPending(true);
        await storePendingPreferences(payload);
        return;
      }
      if (error instanceof ApiError && !error.isRetryable) {
        // Server refused the value; keep the local choice but stop retrying.
        setPending(false);
        return;
      }
      setPending(true);
      await storePendingPreferences(payload);
    }
  }, []);

  const setLanguage = useCallback(
    async (language: Language) => {
      await persist({ ...settings, language }, { language: language === "yo" ? "yo" : "en" });
    },
    [persist, settings],
  );

  const setLowDataMode = useCallback(
    async (lowDataMode: boolean) => {
      await persist({ ...settings, lowDataMode }, { low_data_mode: lowDataMode });
    },
    [persist, settings],
  );

  const t = useCallback(
    (key: StringKey, vars?: Vars) => translate(settings.language, key, vars),
    [settings.language],
  );

  const value = useMemo<SettingsContextValue>(
    () => ({ ...settings, pending, t, setLanguage, setLowDataMode }),
    [settings, pending, t, setLanguage, setLowDataMode],
  );

  if (!loaded) return null;
  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export function useSettings(): SettingsContextValue {
  const ctx = useContext(SettingsContext);
  if (!ctx) throw new Error("useSettings must be used inside <SettingsProvider>");
  return ctx;
}
