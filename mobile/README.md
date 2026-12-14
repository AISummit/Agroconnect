# AgroConnect AI — mobile app (Expo + React Native + TypeScript)

A farmer/buyer app for low-bandwidth Nigerian users: it works offline, syncs when
the network returns, and never silently loses a listing.

- Expo SDK 58, React Native 0.88, TypeScript (strict), expo-router file routes
- Talks to the AGROCONNECT AI REST API (`docs/BUILD_CONTRACT.md`) — no mock server
- Brand tokens match the web app (forest `#14532d`, fresh `#16a34a`, warm off-white `#faf8f3`)

---

## 1. Run it

```bash
cd agroconnect-ai/mobile
npm install                 # ~4 min the first time
npx expo start              # then press "a" (Android), "i" (iOS) or "w" (web)
```

Type-check (what CI should run):

```bash
npx tsc --noEmit
```

### Backend

Start the API first (repo root):

```bash
cd backend && ../.venv/bin/python -m uvicorn app.main:app --reload --port 8000
```

Seeded logins (password `Demo1234!`): `amina.farmer@agroconnect.ng`,
`tunde.farmer@agroconnect.ng`, `buyer.a@agroconnect.ng`, `buyer.b@agroconnect.ng`,
`manager@ilorin-coop.ng`, `musa.transport@agroconnect.ng`, `admin@agroconnect.ng`.

### Environment

| Variable | Default | Notes |
|---|---|---|
| `EXPO_PUBLIC_API_URL` | `http://localhost:8000/api/v1` | Must include `/api/v1`. Android emulator: `http://10.0.2.2:8000/api/v1`. Real phone: `http://<laptop-LAN-IP>:8000/api/v1` |
| `EXPO_PUBLIC_EAS_PROJECT_ID` | — | Only needed to mint a real Expo push token |

Copy `.env.example` to `.env`. Logical Android devices cannot reach `localhost`,
so `10.0.2.2` (emulator) or the LAN IP (device) is required.

---

## 2. Screens

| Route | Screen | Endpoint(s) |
|---|---|---|
| `/login` | Email **or** phone + password, demo account chips, language switch | `POST /auth/login` |
| `/(app)/(tabs)` → Home | Role-aware dashboard, unread badge, quick actions | `GET /analytics/dashboard/{role}`; labelled fallback from `/listings/mine`, `/demand`, `/orders`, `/notifications/unread-count` |
| `/marketplace` | Search + crop/state/grade/sort filters, paged results | `GET /listings`, `GET /listings/meta/filters` (cached) |
| `/listing/[id]` | Listing detail, share, seller/grade/dates/location | `GET /listings/{id}` |
| `/sell` | Create/edit listing: crop, variety, quantity + unit, grade, asking price, harvest/availability dates, notes, GPS, photo | `POST /listings`, `PATCH /listings/{id}`, `POST /listings/{id}/images` (via outbox) |
| `/my-listings` | Phone drafts + server listings, sync/conflict state, edit | `GET /listings/mine` + local draft store |
| `/demand` | Open demand requests | `GET /demand` |
| `/orders` | Orders with status/payment/total | `GET /orders` |
| `/notifications` | Alerts, mark read / read all, push listeners | `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all` |
| `/(app)/(tabs)/more` | Settings: language, low-data, push, queue, account, logout | `PUT /users/me/preferences`, `POST /auth/logout` |

Tab bar: Home · Market · Sell · Orders · Settings. My listings, demand and alerts
are pushed on top of the tabs (stack) so the tab bar stays at five items.

### Auth / session

- Tokens stored with `expo-secure-store` (Keychain / Android Keystore); AsyncStorage
  fallback on web only.
- Access token refreshed once on 401 (single-flight promise, because refresh tokens
  rotate); if the refresh itself fails with 4xx the session is cleared.
- Logout revokes the refresh token (`POST /auth/logout`) then wipes local state.
- A cached user is restored on cold start, so the app opens offline.

---

## 3. Offline-first design

### Layers

```
UI  ──►  src/sync/actions.ts  ──►  draftStore (AsyncStorage)  ── optimistic UI
                              └─►  outbox     (AsyncStorage)  ── durable queue
                                              │
                     NetInfo reconnect / app foreground / 60 s timer
                                              ▼
                              src/sync/syncEngine.ts ──► REST API
```

| Store | Key | Contents |
|---|---|---|
| Drafts | `agroconnect.drafts.v1` | `DraftListing[]`: form, local photo uri, `serverId`, `serverUpdatedAt`, status, conflict |
| Outbox | `agroconnect.outbox.v1` | `QueueItem[]`: `listing.create` \| `listing.update` \| `listing.image` \| `notification.read` |
| Settings | `agroconnect.settings.v1` | language, low-data mode |
| Pending prefs | `agroconnect.settings.pending.v1` | preferences that failed to PUT |
| Filters | `agroconnect.meta.filters.v1` | crops/grades/states/units, 24 h TTL, used offline |

### Guarantees

- **Saved before sent.** "Publish" writes the draft, then the queue item, then
  attempts the network. Killing the app at any point keeps the listing.
- **Optimistic UI.** My listings renders local drafts immediately with a
  `Waiting to sync` / `Sync failed` badge; nothing waits for a spinner.
- **FIFO ordering**, so a create always precedes its photo upload or later edit.
- **Bounded passes** (20 items) with exponential backoff + jitter:
  30 s → 2 min → 10 min → 30 min → 60 min.
- **Error classification.** Network/5xx/429 ⇒ retry later. 409 ⇒ conflict, keep
  local. Other 4xx ⇒ stop retrying, show the API message on the draft (editing it
  re-queues).
- **In-flight recovery.** A create marked `inFlight` when the app died is
  reconciled against `GET /listings/mine` (same crop, quantity, unit, price,
  description, created < 15 min) and the existing row is adopted instead of
  creating a duplicate. `POST /listings` has no idempotency key, so this is a
  best-effort dedupe; an `X-Idempotency-Key` header is also sent for future use.
- **Per-account queues.** Drafts and queue items store `ownerId`; the engine only
  replays items for the signed-in user, so switching demo accounts on one phone
  cannot post farmer A's draft with farmer B's token. The other account's work
  stays queued until it signs in again.
- **Sync visibility.** `SyncIndicator` (queue count, offline, syncing, conflicts)
  is on every screen that writes, plus Settings → queue.

### Conflict policy

The PATCH endpoint applies unconditionally, so the app implements optimistic
concurrency itself:

1. Each draft remembers `serverUpdatedAt` from the last successful sync.
2. Before PATCHing, the engine re-reads the listing. If `updated_at` differs, the
   draft is marked **conflicted and NOT sent** (server copy untouched).
3. A 409 from the API (e.g. `quantity_below_reserved`, `listing_sold`,
   `constraint_violation`) marks the same conflict state using the error envelope
   (`code`, `message`, `details`).
4. The farmer sees a banner with both timestamps and the server message, and
   chooses:
   - **Keep mine (overwrite)** — adopt the server's current `updated_at` as the
     new base, then queue `listing.update`. Last-write-wins, but explicitly and
     with the base reset so it does not re-trigger.
   - **Use server copy** — drop the queued edit, refetch the listing, replace the
     local form. The local edit is discarded by user choice.
5. Until resolved the local draft is kept; nothing is auto-discarded, and the
   queue never half-applies the edit.

Stock quantity is owned by the server (reservations/orders). The app never
invents availability: it shows `quantity`/`available_kg` as returned.

### Images & data use

- Photos are resized to 1280 px (`800 px` in low-data mode) and re-encoded as
  JPEG q0.6 (`0.45`) with `expo-image-manipulator` before upload.
- Low-data mode also skips thumbnails in lists and avoids re-fetching.
- `expo-image` caches remote photos.

### GPS

`expo-location` foreground permission + balanced accuracy, 12 s timeout. Denied or
no-fix is non-fatal: the listing publishes without coordinates and the API falls
back to the farmer's registered state/LGA.

---

## 4. Push notifications

1. `src/notifications/push.ts` → `registerForPush()` requests permission, creates
   the Android `default` channel, gets an Expo push token.
2. Token is stored with `PUT /users/me/preferences` as
   `extra.fcm_token` (+ `extra.push_provider: "expo"`, `extra.push_platform`) and
   `notification_flags.push: true`. The backend merges `extra` into the user's
   preferences document and echoes it back in `PreferencesOut.extra`.
3. Foreground presentation is handled by `setNotificationHandler`; received
   notifications refresh the alerts list; tapping one routes via
   `payload.route` (or `category` + ids) to `/orders` or `/notifications`.

---

## 5. Accessibility & localisation

- Minimum 48×48 touch targets, 16 pt body text, high-contrast forest/off-white,
  `accessibilityLabel`/`accessibilityState` on pressables and inputs.
- English + Yoruba labels for the key farmer actions (navigation, create listing,
  sync, conflicts, settings). Yoruba strings are **first-pass translations** and
  need native review before launch.
- Loading, empty and error states exist on every data screen (`StateView`), with
  retry and pull-to-refresh.

---

## 6. Real vs mocked

Real (calls the running API):

- login/refresh/logout, profile, preferences
- marketplace search + filters metadata, listing detail, my listings
- create/update listing, image upload
- demand list, orders list, notifications list/mark-read/unread count
- push token registration into user preferences

Labelled fallbacks (not mocks, just alternative sources):

- Home dashboard: `GET /analytics/dashboard/{role}` is owned by the analytics
  module; when it 404s/403s the screen computes counts from `/listings/mine`,
  `/demand`, `/orders`, `/notifications/unread-count` and says so on screen.
- `src/lib/voice.ts` provides voice-note recording/upload helpers for
  `POST /whatsapp/voice` (expo-av + transcript fallback); it compiles and is
  type-checked, but no screen mounts it yet in this build.
- Order detail, quotes, payments, deliveries, disputes, matching accept/reject
  are **not** implemented in the app yet (the API supports them); the listing
  detail screen states that buyers commit through the web console.

Nothing is hard-coded demo data in the mobile app itself; it reads whatever the
API returns (including the seeded `is_demo` rows, marked "Demo data").

---

## 7. Verification performed

- `npm install` (Expo SDK 58 dependency set, including `expo-secure-store`,
  `expo-notifications`, `expo-image-manipulator`, `expo-image-picker`,
  `expo-location`, `@react-native-community/netinfo`, `zod`).
- `npx tsc --noEmit` → **exit 0, no diagnostics** (TypeScript 6.0.3, `strict`,
  `noUncheckedIndexedAccess`).
- `npx expo config --type public` → exit 0; app.json + config plugins resolve,
  `sdkVersion 58.0.0`, platforms ios/android/web.
- `npx expo export --platform web` → **exit 0**, 1058 modules, one bundle per
  route (`index` (home), `login`, `marketplace`, `sell`, `orders`, `more`,
  `my-listings`, `demand`, `notifications`, `[id]`, plus three `_layout`
  bundles). That proves every screen and its imports compile through Metro, not
  just through `tsc`.
- Not device-tested: no emulator, phone or EAS project exists in this build
  environment, so `npx expo start` on a device, camera/GPS/push permission
  dialogs and real notification delivery were **not** exercised. Those need a
  device run before release.

## 8. Known limitations

- No order/quote/payment/delivery creation screens yet.
- Date fields are text inputs (`YYYY-MM-DD`) rather than native pickers, to avoid
  another native dependency.
- The reconcile-after-crash heuristic for `POST /listings` can still duplicate a
  listing if the farmer posts the identical crop/quantity/price/notes twice
  within 15 minutes while both requests were ambiguous.
- Conflict detection needs one extra `GET /listings/{id}` per queued update.
- Pull-to-refresh on Home and Marketplace re-fetches; there is no background
  periodic fetch beyond the outbox timer.

---

## 8. Voice notes (WhatsApp channel parity)

Route: `/voice-note` (linked from the Sell tab with **Speak instead (voice note)**).

- Recording uses `expo-av` (`Audio.Recording`, HIGH_QUALITY preset, hard 60 s cap,
  explicit microphone-permission path). `expo-av` is pinned at `^16.0.8` on
  purpose: the brief asks for it, while SDK 58 also ships the newer
  `expo-audio`. If you migrate, only `src/lib/voice.ts` changes - the screen and
  the API contract stay the same.
- Upload is `POST /whatsapp/voice` (multipart `audio`) via the shared client's
  `upload()`. A typed transcript is sent as **JSON** to the same endpoint
  (`{"transcript": "...", "language": "yo"}`); the endpoint accepts both
  content types.
- The response is always labelled: `speech_to_text_provider` /
  `transcription.provider` is `transcript_fallback` when no speech model is
  configured, and `transcription.simulated` says whether it was live.
- Nothing is applied automatically: `extraction.needs_confirmation` and
  `confirm_required` (money + low language confidence) are surfaced, values are
  shown for review, and **Use this in a listing draft** is the only thing that
  writes - into the offline draft store, not the server.
- `describeExtraction()` / `extractionToFormPatch()` in `src/lib/voice.ts` keep
  the display and the draft merge in one place.

## 9. Order detail

`/order/[id]` reads `GET /orders/{id}` (falling back to `GET /orders/{id}/timeline`
when the detail has no timeline). Every field is optional-tolerant because the
API is role-scoped: a farmer sees fewer fields than staff and the screen must
still render.

## 10. App config and the API origin

`app.json` holds the native config; `app.config.js` layers the runtime API origin
on top from `EXPO_PUBLIC_API_URL` (see `.env.example`). A bare origin is
normalised to `<origin>/api/v1` because `src/api/client.ts` appends paths
directly. Both `http://host:8000` and `http://host:8000/api/v1` therefore work.

`.npmrc` sets `legacy-peer-deps=true`: expo-router declares several `*` peer
ranges (`react-native-reanimated`, `@expo/ui`, ...) that would otherwise be
resolved inconsistently between installs.

## 11. Verified here

```bash
cd agroconnect-ai/mobile
npm install              # exit 0 (expo-av added, lockfile updated)
npx tsc --noEmit         # exit 0
```

Not verified in this environment: running the app on a device/emulator, real
microphone capture, push-token delivery (no EAS project id), and GPS on hardware.
