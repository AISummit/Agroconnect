/**
 * Push notification registration.
 *
 * The Expo push token is stored on the user's preference document via
 * PUT /users/me/preferences as `extra.fcm_token` (the backend merges `extra`
 * into the stored preferences and echoes it back). Registration is idempotent:
 * re-registering the same token just rewrites the same fields.
 */
import Constants from "expo-constants";
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import { Platform } from "react-native";

import { usersApi } from "../api/endpoints";

export type PushRegistration =
  | { ok: true; token: string; platform: string }
  | { ok: false; reason: "unsupported" | "denied" | "error"; message: string };

Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowBanner: true,
    shouldShowList: true,
    shouldPlaySound: false,
    shouldSetBadge: true,
  }),
});

function projectId(): string | undefined {
  const fromEnv = process.env.EXPO_PUBLIC_EAS_PROJECT_ID;
  if (fromEnv) return fromEnv;
  const extra = Constants.expoConfig?.extra as Record<string, unknown> | undefined;
  const eas = extra?.eas as { projectId?: string } | undefined;
  return eas?.projectId ?? Constants.easConfig?.projectId;
}

export async function registerForPush(userIsSignedIn: boolean): Promise<PushRegistration> {
  if (!Device.isDevice) {
    return { ok: false, reason: "unsupported", message: "Push needs a physical device (not a simulator)." };
  }
  if (Platform.OS === "android") {
    await Notifications.setNotificationChannelAsync("default", {
      name: "AgroConnect alerts",
      importance: Notifications.AndroidImportance.DEFAULT,
      vibrationPattern: [0, 250, 250, 250],
      lightColor: "#14532d",
    });
  }

  const existing = await Notifications.getPermissionsAsync();
  let status = existing.status;
  if (status !== "granted") {
    status = (await Notifications.requestPermissionsAsync()).status;
  }
  if (status !== "granted") {
    return { ok: false, reason: "denied", message: "Notification permission was not granted." };
  }

  try {
    const id = projectId();
    const token = await Notifications.getExpoPushTokenAsync(id ? { projectId: id } : undefined);
    if (userIsSignedIn) {
      await usersApi.savePushToken(token.data, Platform.OS);
    }
    return { ok: true, token: token.data, platform: Platform.OS };
  } catch (error) {
    const message = error instanceof Error ? error.message : "Could not obtain a push token.";
    return { ok: false, reason: "error", message };
  }
}

/**
 * Deep-link target for a tapped notification. The backend puts the relevant
 * entity in `payload`; we map the known categories to app routes.
 */
export function routeForNotification(data: Record<string, unknown> | null | undefined): string | null {
  if (!data) return null;
  const explicit = data.route;
  if (typeof explicit === "string" && explicit.startsWith("/")) return explicit;
  const category = typeof data.category === "string" ? data.category : "";
  const listingId = data.listing_id ?? data.entity_id;
  const orderId = data.order_id;
  if ((category === "orders" || category === "payments") && typeof orderId === "string") {
    return "/orders";
  }
  if ((category === "matches" || category === "market" || category === "alerts") && typeof listingId === "string") {
    return "/notifications";
  }
  if (category === "orders") return "/orders";
  return null;
}
