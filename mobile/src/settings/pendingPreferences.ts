/**
 * Preferences that failed to reach PUT /users/me/preferences while offline.
 * The sync engine flushes this slot on reconnect; the UI stays instant.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";

import { ApiError } from "../api/client";
import { usersApi } from "../api/endpoints";
import type { PreferencesUpdate } from "../api/types";

export const PENDING_PREFS_KEY = "agroconnect.settings.pending.v1";

export async function storePendingPreferences(payload: PreferencesUpdate | null): Promise<void> {
  if (!payload) {
    await AsyncStorage.removeItem(PENDING_PREFS_KEY);
    return;
  }
  await AsyncStorage.setItem(PENDING_PREFS_KEY, JSON.stringify(payload));
}

export async function hasPendingPreferences(): Promise<boolean> {
  return Boolean(await AsyncStorage.getItem(PENDING_PREFS_KEY));
}

/** Returns true when nothing is left queued. */
export async function flushPendingPreferences(): Promise<boolean> {
  const raw = await AsyncStorage.getItem(PENDING_PREFS_KEY);
  if (!raw) return true;
  try {
    const payload = JSON.parse(raw) as PreferencesUpdate;
    await usersApi.updatePreferences(payload);
    await AsyncStorage.removeItem(PENDING_PREFS_KEY);
    return true;
  } catch (error) {
    if (error instanceof ApiError && !error.isRetryable) {
      await AsyncStorage.removeItem(PENDING_PREFS_KEY);
      return true;
    }
    return false;
  }
}
