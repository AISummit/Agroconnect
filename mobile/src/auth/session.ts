/**
 * Persistent session storage.
 *
 * Tokens live in expo-secure-store (Keychain / Android Keystore) on device.
 * SecureStore is unavailable on web, so AsyncStorage is the fallback there —
 * the web build is a demo surface, not the security boundary.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";

import type { User } from "../api/types";

const SESSION_KEY = "agroconnect.session.v1";

export interface StoredSession {
  accessToken: string;
  refreshToken: string;
  expiresAt: string | null;
  user: User;
  savedAt: string;
}

async function secureStoreAvailable(): Promise<boolean> {
  if (Platform.OS === "web") return false;
  try {
    return await SecureStore.isAvailableAsync();
  } catch {
    return false;
  }
}

async function readRaw(): Promise<string | null> {
  if (await secureStoreAvailable()) {
    try {
      return await SecureStore.getItemAsync(SESSION_KEY);
    } catch {
      // fall through to AsyncStorage (e.g. device without keystore)
    }
  }
  return AsyncStorage.getItem(SESSION_KEY);
}

async function writeRaw(value: string): Promise<void> {
  if (await secureStoreAvailable()) {
    try {
      await SecureStore.setItemAsync(SESSION_KEY, value);
      return;
    } catch {
      // fall through
    }
  }
  await AsyncStorage.setItem(SESSION_KEY, value);
}

async function clearRaw(): Promise<void> {
  if (await secureStoreAvailable()) {
    try {
      await SecureStore.deleteItemAsync(SESSION_KEY);
    } catch {
      // ignore
    }
  }
  await AsyncStorage.removeItem(SESSION_KEY);
}

export async function loadSession(): Promise<StoredSession | null> {
  const raw = await readRaw();
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<StoredSession>;
    if (!parsed.accessToken || !parsed.refreshToken || !parsed.user) return null;
    return {
      accessToken: parsed.accessToken,
      refreshToken: parsed.refreshToken,
      expiresAt: parsed.expiresAt ?? null,
      user: parsed.user,
      savedAt: parsed.savedAt ?? new Date().toISOString(),
    };
  } catch {
    await clearRaw();
    return null;
  }
}

export async function saveSession(session: Omit<StoredSession, "savedAt">): Promise<void> {
  const payload: StoredSession = { ...session, savedAt: new Date().toISOString() };
  await writeRaw(JSON.stringify(payload));
}

export async function clearSession(): Promise<void> {
  await clearRaw();
}
