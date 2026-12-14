/**
 * GPS capture for listings. Coordinates are optional: a farmer in a field with
 * no fix must still be able to publish, so every failure returns a reason
 * instead of throwing.
 */
import * as Location from "expo-location";

export interface GeoPoint {
  latitude: number;
  longitude: number;
  accuracy: number | null;
  capturedAt: string;
}

export type GeoResult = { ok: true; point: GeoPoint } | { ok: false; reason: "denied" | "unavailable" | "timeout" };

export async function captureLocation(timeoutMs = 12000): Promise<GeoResult> {
  const services = await Location.hasServicesEnabledAsync().catch(() => false);
  if (!services) return { ok: false, reason: "unavailable" };

  const permission = await Location.requestForegroundPermissionsAsync();
  if (!permission.granted) return { ok: false, reason: "denied" };

  const timeout = new Promise<GeoResult>((resolve) => {
    setTimeout(() => resolve({ ok: false, reason: "timeout" }), timeoutMs);
  });

  const attempt = (async (): Promise<GeoResult> => {
    try {
      const position = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
      return {
        ok: true,
        point: {
          latitude: position.coords.latitude,
          longitude: position.coords.longitude,
          accuracy: position.coords.accuracy ?? null,
          capturedAt: new Date().toISOString(),
        },
      };
    } catch {
      return { ok: false, reason: "unavailable" };
    }
  })();

  return Promise.race([attempt, timeout]);
}

/** Human-readable coordinate label, used when the device has no state/LGA. */
export function formatCoords(lat: number | null, lon: number | null): string {
  if (lat === null || lon === null) return "";
  return `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
}
