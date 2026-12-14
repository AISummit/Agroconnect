/**
 * Expo app config (JS so it can read `.env` when the config is evaluated).
 *
 * `app.json` stays the source of truth for the native config; this file only
 * layers the runtime API origin on top:
 *
 *   EXPO_PUBLIC_API_URL=https://api.example.ng/api/v1
 *
 * The client (`src/api/client.ts`) expects the base URL to include the
 * version prefix, so a bare origin is normalised to `<origin>/api/v1`.
 */
const base = require("./app.json");

const DEFAULT_API_URL = "http://localhost:8000/api/v1";

function resolveApiUrl() {
  const raw = (process.env.EXPO_PUBLIC_API_URL || "").trim();
  if (!raw) return DEFAULT_API_URL;
  const trimmed = raw.replace(/\/+$/, "");
  return /\/api\/v\d+$/.test(trimmed) ? trimmed : `${trimmed}/api/v1`;
}

/** @type {import('expo/config').ExpoConfig} */
module.exports = ({ config }) => {
  const fallback = base.expo || {};
  return {
    ...fallback,
    ...config,
    extra: {
      ...(fallback.extra || {}),
      ...((config && config.extra) || {}),
      apiUrl: resolveApiUrl(),
      demoPassword: "Demo1234!",
      eas:
        process.env.EXPO_PUBLIC_EAS_PROJECT_ID
          ? { projectId: process.env.EXPO_PUBLIC_EAS_PROJECT_ID }
          : (fallback.extra || {}).eas,
    },
  };
};
