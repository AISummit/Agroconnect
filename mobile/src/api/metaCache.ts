/**
 * Filter metadata (crops, grades, states, units) is small and changes rarely, so
 * it is cached for offline use: a farmer can open the create-listing form with
 * no signal and still pick a crop.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";

import { listingsApi } from "./endpoints";
import type { ListingFiltersMeta } from "./types";

const META_KEY = "agroconnect.meta.filters.v1";
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

interface CachedMeta {
  fetchedAt: string;
  data: ListingFiltersMeta;
}

export async function getFiltersMeta(): Promise<ListingFiltersMeta | null> {
  try {
    const raw = await AsyncStorage.getItem(META_KEY);
    if (raw) {
      const cached = JSON.parse(raw) as CachedMeta;
      if (cached.data && Date.now() - Date.parse(cached.fetchedAt) < MAX_AGE_MS) {
        return cached.data;
      }
    }
  } catch {
    // fall through to network
  }
  try {
    const fresh = await listingsApi.filtersMeta();
    await AsyncStorage.setItem(META_KEY, JSON.stringify({ fetchedAt: new Date().toISOString(), data: fresh }));
    return fresh;
  } catch {
    // Offline with a stale cache: still better than an empty picker.
    try {
      const raw = await AsyncStorage.getItem(META_KEY);
      return raw ? (JSON.parse(raw) as CachedMeta).data : null;
    } catch {
      return null;
    }
  }
}
