# API

REST + WebSocket API for AGROCONNECT AI. Nothing here is aspirational: paths and
field names come from the routers in `backend/app/api/v1/routers/` and the
schemas in `backend/app/schemas/`. The machine-readable contract is always
`GET /openapi.json` (Swagger UI at `/docs`, ReDoc at `/redoc`).

* Base URL (local): `http://localhost:8000`
* Version prefix: `/api/v1`
* Content type: `application/json` (uploads use `multipart/form-data`)
* Currency: **NGN**; money is a JSON number, quantities are kilograms unless a
  `unit` field says otherwise.

---

## 1. Versioning

* Every REST resource lives under **`/api/v1`** (`settings.api_v1_prefix`).
* Breaking changes ship as `/api/v2`; within `v1` only additive changes are
  allowed (new optional fields, new endpoints, new enum values that clients
  tolerate).
* Operational endpoints are deliberately **unversioned**: `/health`, `/ready`,
  `/docs`, `/redoc`, `/openapi.json`, `/uploads/*`.
* `GET /api/v1/meta` returns the app `version` (`VERSION` in `app/main.py`) and
  the provider modes, which is how a client detects a degraded runtime.

---

## 2. Authentication flow

```
POST /api/v1/auth/register ─┐
                            ├─► {access_token, refresh_token, token_type:"bearer", expires_at, user}
POST /api/v1/auth/login ────┘
        (identifier = email OR phone, password)

Every request:   Authorization: Bearer <access_token>

Access token expires (default 60 min) →
POST /api/v1/auth/refresh {"refresh_token": "..."}
        → new access_token + new refresh_token (the old one is revoked; rotation)

Reuse of an already-rotated refresh token → 401 refresh_token_reused
        (the whole chain is revoked as a precaution)

POST /api/v1/auth/logout {"refresh_token": "..."}  → revoke one
POST /api/v1/auth/logout {"all_devices": true}    → revoke all
GET  /api/v1/auth/sessions                        → active sessions
GET  /api/v1/auth/permissions                     → effective permission list
```

* Access tokens are JWTs (`HS256`, `sub`, `role`, `type="access"`, `exp`, `jti`,
  `iss`); refresh tokens are opaque, stored hashed, and rotated on every use.
* Accounts that are deleted, inactive or suspended get `403 account_inactive`
  even with a technically valid token.
* **Permissions, not just roles,** decide access: `require_permissions("order:create")`
  is enforced server-side; `403` carries `error.code = "missing_permission"`
  with `details.required` / `details.missing`.
* OTP / password reset: `POST /auth/verify/request` → `POST /auth/verify/confirm`;
  `POST /auth/password/forgot` → `POST /auth/password/reset`.
* MFA: `POST /auth/mfa/enable` → `POST /auth/mfa/verify`, disable with
  `POST /auth/mfa/disable`.
* **WebSocket:** `ws://localhost:8000/api/v1/ws?token=<access_token>&topics=agents,orders,deliveries,alerts`.
  An invalid token closes with code `4401`. Send `ping`, receive `pong`.

### Auth column legend (endpoint tables below)

| Symbol | Meaning |
|---|---|
| **P** | Public — no token needed |
| **O** | Optional token — public, but a token changes what you see (e.g. own drafts) |
| **A** | Authenticated — valid `Authorization: Bearer` required |
| **R** | Role/permission-gated — authenticated **and** the role must hold the permission (see `GET /auth/permissions`) |

---

## 3. Error envelope

Every error — validation, business rule, constraint, unhandled — uses one shape:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed",
    "details": [{"loc": "body.quantity", "msg": "Input should be greater than 0", "type": "greater_than"}],
    "request_id": "9f2c1a7b4e6d4c0e8b3a5f1d2c7e9a10"
  }
}
```

| HTTP | `error.code` (typical) | Raised by |
|---|---|---|
| 400 | `bad_request` | `AppError` |
| 401 | `authentication_required`, `token_expired`, `invalid_token`, `invalid_refresh_token`, `refresh_token_reused`, `refresh_token_expired`, `invalid_signature` | auth dependencies, webhook verification |
| 403 | `permission_denied`, `missing_permission`, `role_not_allowed`, `account_inactive`, `verification_failed` | `require_permissions`, `require_roles`, token checks |
| 404 | `not_found` | `NotFoundError` |
| 409 | `conflict`, `constraint_violation` | `ConflictError`, `IntegrityError` |
| 422 | `validation_error` | Pydantic request validation |
| 429 | `rate_limited` | `RateLimitMiddleware` (includes `details.retry_after` and a `Retry-After` header) |
| 500 | `internal_error` | unhandled exception (message is generic unless `DEBUG=true`) |
| 503 | `dependency_unavailable` | `DependencyUnavailable`; `/health` also returns 503 with `status:"degraded"` |

`request_id` is always the value echoed in the `X-Request-ID` response header, so
a user-reported error can be traced to a log line. Send your own
`X-Request-ID` to correlate a client-side trace.

---

## 4. Pagination, filtering and sorting

Every list endpoint returns the same envelope:

```json
{
  "items": [ ... ],
  "meta": {
    "page": 1, "per_page": 20, "total": 87, "pages": 5,
    "has_next": true, "has_prev": false
  },
  "filters": {"status": "active"}
}
```

| Query param | Default | Rules |
|---|---|---|
| `page` | `1` | 1-based |
| `per_page` | `20` | 1–100 (`MAX_PER_PAGE`) |
| `sort` | per endpoint | Whitelisted per endpoint (e.g. `newest`, `price_asc`); unknown values fall back to the default |
| `order` | `desc` | `asc` / `desc` |

`filters` echoes what the server actually applied, so a client can tell the
difference between "no results" and "your filter was ignored".

Domain-specific filters are listed in each endpoint's Swagger entry. Marketplace
search (`GET /listings`) accepts `q, crop_id, crop_name, category, state, lga,
grade, min_price, max_price, min_quantity_kg, available_before, available_after,
radius_km, lat, lon, status, farmer_id, sort`.

---

## 5. Conventions that affect clients

| Concern | Behaviour |
|---|---|
| **IDs** | UUID strings. Human-readable references (`LST-…`, `DMD-…`, `ORD-…`, `PAY-…`, `AIT-…`) are returned alongside and are safe to show users |
| **Timestamps** | ISO-8601 UTC, timezone-aware |
| **Money** | JSON numbers in NGN; `subtotal`, `logistics_fee`, `platform_fee`, `total_amount` are always present on an order |
| **Quantities** | `quantity` + `unit` as traded, and `quantity_kg` normalised |
| **Idempotency** | `POST /orders` accepts `idempotency_key` (unique); payment webhooks and `payment_events` are deduplicated |
| **Demo data** | Rows carry `is_demo: true`; provider fallbacks are labelled (`simulated`, `heuristic`, `sandbox_demo`) |
| **Rate limits** | 240 req/min per IP on `/api/v1/*`, 30 req/min on `/auth/*` (configurable) |
| **CORS** | `CORS_ORIGINS`; `X-Request-ID` is exposed to browsers |
| **Uploads** | `image/jpeg`, `image/png`, `image/webp`, ≤ 5 MiB (`MAX_UPLOAD_BYTES`); returns `{url, size_bytes, content_type, storage}` |

---

## 6. Endpoint reference

Generated from `app.openapi()` — **236 operations over 202 paths** across the 27
domain router modules, grouped by tag. The **Auth** column is derived from the
dependency each route actually declares (`get_current_user` → A,
`require_permissions`/`require_roles` → R, `get_optional_user` → O, none → P), so
it reflects the code rather than an intention.

### System

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/meta` | P | Runtime capabilities and provider modes |
| `GET` | `/api/v1/metrics` | P | Minimal Prometheus text metrics |
| `GET` | `/health` | P | Liveness and database probe |
| `GET` | `/ready` | P | Ready |

### Auth

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/auth/login` | P | Login with email or phone and password |
| `POST` | `/api/v1/auth/logout` | A | Revoke one or all refresh tokens |
| `POST` | `/api/v1/auth/mfa/disable` | A | Disable MFA (password required) |
| `POST` | `/api/v1/auth/mfa/enable` | A | Generate a TOTP secret for MFA |
| `POST` | `/api/v1/auth/mfa/verify` | A | Confirm MFA with a TOTP code |
| `POST` | `/api/v1/auth/password/forgot` | P | Start a password reset |
| `POST` | `/api/v1/auth/password/reset` | P | Complete a password reset |
| `GET` | `/api/v1/auth/permissions` | A | Effective permissions for the caller |
| `POST` | `/api/v1/auth/refresh` | P | Rotate a refresh token into a new session |
| `POST` | `/api/v1/auth/register` | P | Register a new account and return a session |
| `GET` | `/api/v1/auth/sessions` | A | List active sessions |
| `DELETE` | `/api/v1/auth/sessions/{session_id}` | A | Revoke one session |
| `POST` | `/api/v1/auth/verify/confirm` | A | Confirm a verification code |
| `POST` | `/api/v1/auth/verify/request` | A | Send a verification code |

### Users

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/users/me` | A | Current user profile |
| `PATCH` | `/api/v1/users/me` | A | Update own profile |
| `POST` | `/api/v1/users/me/avatar` | A | Upload a profile photo |
| `POST` | `/api/v1/users/me/password` | A | Change own password |
| `GET` | `/api/v1/users/me/preferences` | A | Read notification preferences |
| `PUT` | `/api/v1/users/me/preferences` | A | Update notification preferences |
| `GET` | `/api/v1/users/{user_id}` | A | Read a public user profile |

### Farmers

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/farmers` | A | List farmer profiles (staff: all, farmer: own) |
| `POST` | `/api/v1/farmers` | A | Create a farmer profile |
| `GET` | `/api/v1/farmers/cooperatives` | A | List cooperatives |
| `POST` | `/api/v1/farmers/cooperatives` | A | Create a cooperative |
| `GET` | `/api/v1/farmers/cooperatives/{coop_id}` | A | Cooperative detail |
| `GET` | `/api/v1/farmers/me` | A | My farmer profile (auto-created on first read) |
| `PATCH` | `/api/v1/farmers/me` | A | Update my farmer profile |
| `GET` | `/api/v1/farmers/me/analytics` | A | Farmer analytics from listings and orders |
| `GET` | `/api/v1/farmers/me/farms` | A | List my farms |
| `POST` | `/api/v1/farmers/me/farms` | A | Register a farm |
| `DELETE` | `/api/v1/farmers/me/farms/{farm_id}` | A | Delete one of my farms |
| `PATCH` | `/api/v1/farmers/me/farms/{farm_id}` | A | Update one of my farms |
| `GET` | `/api/v1/farmers/me/planting-records` | A | List my planting records |
| `POST` | `/api/v1/farmers/me/planting-records` | A | Record a planting |
| `PATCH` | `/api/v1/farmers/planting-records/{record_id}` | A | Update a planting record |
| `GET` | `/api/v1/farmers/{farmer_id}` | A | Farmer profile detail |
| `POST` | `/api/v1/farmers/{farmer_id}/verify` | R | Verify a farmer (staff) |

### Crops

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/crops` | P | List crops (filterable) |
| `POST` | `/api/v1/crops` | R | Create a crop (admin) |
| `POST` | `/api/v1/crops/convert` | P | Convert a quantity between units (factor + provenance) |
| `GET` | `/api/v1/crops/meta/filters` | P | Filter metadata for crop/listing UIs |
| `GET` | `/api/v1/crops/units` | P | List configured units |
| `POST` | `/api/v1/crops/units` | R | Create a unit (admin) |
| `GET` | `/api/v1/crops/{crop_id}` | P | Crop detail |
| `PATCH` | `/api/v1/crops/{crop_id}` | R | Update a crop (admin) |

### Listings

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/listings` | O | Marketplace search |
| `POST` | `/api/v1/listings` | R | Create a listing (draft or active) |
| `GET` | `/api/v1/listings/duplicates/{listing_id}` | A | Duplicate detection |
| `GET` | `/api/v1/listings/meta/filters` | P | Filter metadata for the marketplace UI |
| `GET` | `/api/v1/listings/mine` | A | My listings |
| `POST` | `/api/v1/listings/voice` | R | Voice/text listing intake (needs confirmation) |
| `DELETE` | `/api/v1/listings/{listing_id}` | A | Delete a listing (owner or staff) |
| `GET` | `/api/v1/listings/{listing_id}` | O | Listing detail (increments views) |
| `PATCH` | `/api/v1/listings/{listing_id}` | A | Update a listing (owner or staff) |
| `POST` | `/api/v1/listings/{listing_id}/images` | A | Upload a listing image |
| `DELETE` | `/api/v1/listings/{listing_id}/images/{image_id}` | A | Delete a listing image |
| `GET` | `/api/v1/listings/{listing_id}/matches` | A | Rank, persist and explain matched demand for a listing |
| `POST` | `/api/v1/listings/{listing_id}/moderate` | R | Approve or reject a listing (staff) |
| `POST` | `/api/v1/listings/{listing_id}/refresh` | A | Extend a listing's expiry |
| `POST` | `/api/v1/listings/{listing_id}/reserve` | A | Reserve stock atomically (409 on over-reservation) |
| `POST` | `/api/v1/listings/{listing_id}/submit` | A | Submit a draft for review |

### Buyers

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/buyers` | A | List buyer profiles (staff: all, buyer: own) |
| `POST` | `/api/v1/buyers` | A | Create a buyer profile |
| `GET` | `/api/v1/buyers/me` | A | My buyer profile |
| `PATCH` | `/api/v1/buyers/me` | A | Update my buyer profile |
| `GET` | `/api/v1/buyers/me/analytics` | A | Buyer analytics from demand and orders |
| `GET` | `/api/v1/buyers/{buyer_id}` | A | Buyer profile detail |
| `POST` | `/api/v1/buyers/{buyer_id}/verify` | R | Verify a buyer (staff) |

### Demand

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/demand` | R | List demand requests (role-scoped) |
| `POST` | `/api/v1/demand` | R | Create a demand request |
| `GET` | `/api/v1/demand/meta/summary` | R | Aggregate open demand by crop/state |
| `GET` | `/api/v1/demand/mine` | A | My demand requests |
| `GET` | `/api/v1/demand/recurring` | A | Recurring demand templates |
| `GET` | `/api/v1/demand/{demand_id}` | R | Demand detail |
| `PATCH` | `/api/v1/demand/{demand_id}` | A | Update a demand request |
| `POST` | `/api/v1/demand/{demand_id}/close` | A | Close, fulfil or expire a demand |
| `GET` | `/api/v1/demand/{demand_id}/matches` | R | Ranked listing matches for a demand (explainable) |
| `GET` | `/api/v1/demand/{demand_id}/quotes` | A | Quotes attached to a demand |
| `POST` | `/api/v1/demand/{demand_id}/recurring` | A | Set a recurring demand template |

### Matching

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/matches` | R | My matches (or all matches for staff) |
| `POST` | `/api/v1/matches/run` | R | Run matching for a listing or a demand |
| `GET` | `/api/v1/matches/weights` | R | Explainable scoring weights |
| `GET` | `/api/v1/matches/{match_id}` | R | Match detail with explanation |
| `POST` | `/api/v1/matches/{match_id}/accept` | A | Accept a proposed match |
| `POST` | `/api/v1/matches/{match_id}/reject` | A | Reject a proposed match |

### Quotes

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/quotes` | R | List quotations (role scoped, paged) |
| `POST` | `/api/v1/quotes` | R | Create a quotation (either direction) |
| `GET` | `/api/v1/quotes/{quote_id}` | R | Quote detail with expiry check |
| `POST` | `/api/v1/quotes/{quote_id}/accept` | R | Accept a quote (counterparty authorization) |
| `POST` | `/api/v1/quotes/{quote_id}/counter` | R | Counter a quote (creates a child quote) |
| `GET` | `/api/v1/quotes/{quote_id}/history` | R | Full counter-offer chain for a quote |
| `POST` | `/api/v1/quotes/{quote_id}/reject` | R | Reject a quote |
| `POST` | `/api/v1/quotes/{quote_id}/send` | R | Send a draft quote to the counterparty |

### Orders

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/orders` | R | List orders (role scoped, paged) |
| `POST` | `/api/v1/orders` | R | Create a draft order (atomic reservation + idempotency key) |
| `GET` | `/api/v1/orders/stats/summary` | R | Order statistics for the caller's scope |
| `GET` | `/api/v1/orders/{order_id}` | R | Order detail |
| `PATCH` | `/api/v1/orders/{order_id}` | R | Update mutable order fields (draft/awaiting_approval only) |
| `POST` | `/api/v1/orders/{order_id}/advance` | R | Advance the order state machine (ORDER_TRANSITIONS) |
| `POST` | `/api/v1/orders/{order_id}/approve` | R | Approve an order awaiting approval |
| `POST` | `/api/v1/orders/{order_id}/cancel` | R | Cancel an order and release its reservation |
| `GET` | `/api/v1/orders/{order_id}/invoice` | R | JSON invoice with line items and provenance |
| `GET` | `/api/v1/orders/{order_id}/payments` | R | Payments attached to an order |
| `GET` | `/api/v1/orders/{order_id}/receipt` | R | JSON receipt with verified payments |
| `POST` | `/api/v1/orders/{order_id}/submit` | R | Submit a draft order for approval |
| `GET` | `/api/v1/orders/{order_id}/timeline` | R | Order timeline from audit logs and status timestamps |

### Payments

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/payments` | R | List payments (role scoped, paged) |
| `POST` | `/api/v1/payments/demo/{reference}/pay` | R | Settle a demo checkout through the signed webhook path |
| `POST` | `/api/v1/payments/initiate` | R | Start a checkout for an order |
| `GET` | `/api/v1/payments/providers` | P | Configured payment providers and their live/sandbox mode |
| `POST` | `/api/v1/payments/verify` | P | Server-side provider verification of a reference |
| `POST` | `/api/v1/payments/webhook/{provider}` | R | Provider webhook (signature verified, idempotent) |
| `GET` | `/api/v1/payments/{payment_id}` | R | Payment detail |
| `POST` | `/api/v1/payments/{payment_id}/refund` | R | Refund a paid payment (staff) |

### Market intelligence

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/market/compare` | O | Compare markets for a crop (best/worst spread from observations) |
| `GET` | `/api/v1/market/prices` | O | List observed market prices with provenance and freshness |
| `POST` | `/api/v1/market/prices` | R | Record a sourced market price observation (market:write) |
| `GET` | `/api/v1/market/prices/{crop_id}/trend` | O | Observed price series with computed change and slope |
| `GET` | `/api/v1/market/recommendation` | O | Price recommendation justified by observation ids and provenance |
| `GET` | `/api/v1/market/sources` | O | Observation sources aggregated by source |
| `GET` | `/api/v1/market/staleness` | O | Freshness report aggregated by source (and by crop) |

### Logistics

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/logistics/assign` | P | Assign a vehicle to a paid order (creates the delivery) |
| `GET` | `/api/v1/logistics/availability` | R | List availability windows |
| `POST` | `/api/v1/logistics/availability` | R | Declare a vehicle availability window |
| `POST` | `/api/v1/logistics/consolidate` | A | Check load consolidation feasibility across orders |
| `POST` | `/api/v1/logistics/estimate` | A | Transport cost estimate with itemised rules (no availability claim) |
| `GET` | `/api/v1/logistics/transporters` | O | List transporters |
| `POST` | `/api/v1/logistics/transporters` | R | Register the caller's transporter profile |
| `GET` | `/api/v1/logistics/transporters/me` | R | The caller's transporter profile |
| `PATCH` | `/api/v1/logistics/transporters/me` | R | Update the caller's transporter profile |
| `GET` | `/api/v1/logistics/vehicles` | O | List vehicles |
| `POST` | `/api/v1/logistics/vehicles` | R | Add a vehicle to the caller's fleet |
| `GET` | `/api/v1/logistics/vehicles/available` | O | Vehicles with confirmed availability for a window |
| `PATCH` | `/api/v1/logistics/vehicles/{vehicle_id}` | R | Update a vehicle |

### Deliveries

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/deliveries` | A | List deliveries visible to the caller (role-scoped) |
| `GET` | `/api/v1/deliveries/{delivery_id}` | A | Delivery detail with persisted tracking state |
| `POST` | `/api/v1/deliveries/{delivery_id}/confirm` | A | Buyer confirms receipt (buyer only) |
| `POST` | `/api/v1/deliveries/{delivery_id}/proof` | R | Upload proof of delivery (photo + signature + received quantity) |
| `POST` | `/api/v1/deliveries/{delivery_id}/status` | R | Advance the delivery status (legal transitions only) |
| `GET` | `/api/v1/deliveries/{delivery_id}/tracking` | A | Ordered tracking timeline for a delivery |

### Storage

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/storage/providers` | O | List storage providers with live available capacity |
| `POST` | `/api/v1/storage/providers` | R | Register a storage provider facility |
| `GET` | `/api/v1/storage/providers/{provider_id}` | O | Storage provider detail |
| `POST` | `/api/v1/storage/providers/{provider_id}/reserve` | A | Reserve storage capacity (atomic, no overbooking) |

### Disputes

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/disputes` | A | List disputes visible to the caller (role-scoped) |
| `POST` | `/api/v1/disputes` | A | Open a dispute against an order (order party only) |
| `GET` | `/api/v1/disputes/{dispute_id}` | A | Dispute detail |
| `POST` | `/api/v1/disputes/{dispute_id}/resolve` | R | Staff: resolve or reject a dispute with a resolution note |
| `POST` | `/api/v1/disputes/{dispute_id}/review` | R | Staff: move a dispute under review |

### Notifications

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/notifications` | R | List my notifications (paged, filterable) |
| `GET` | `/api/v1/notifications/preferences` | R | Read notification channel preferences |
| `PUT` | `/api/v1/notifications/preferences` | R | Update notification channel preferences |
| `POST` | `/api/v1/notifications/read-all` | R | Mark every notification read |
| `POST` | `/api/v1/notifications/test` | R | Create and dispatch a real test notification |
| `GET` | `/api/v1/notifications/unread-count` | R | Unread badge, overall and per channel |
| `POST` | `/api/v1/notifications/{notification_id}/read` | R | Mark one notification read |

### Conversations

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/conversations` | A | List conversations (role-scoped) |
| `POST` | `/api/v1/conversations` | A | Create a conversation (staff may open one for any user) |
| `GET` | `/api/v1/conversations/{conversation_id}` | A | Conversation detail with message counts |
| `POST` | `/api/v1/conversations/{conversation_id}/close` | A | Close a conversation |
| `POST` | `/api/v1/conversations/{conversation_id}/handover` | A | Escalate a conversation to a human agent |
| `GET` | `/api/v1/conversations/{conversation_id}/messages` | A | Paged messages in a conversation |
| `POST` | `/api/v1/conversations/{conversation_id}/messages` | A | Append an inbound/outbound message (outbound WhatsApp is delivered) |
| `GET` | `/api/v1/conversations/{conversation_id}/state` | A | Conversation state payload for the AI assistant UI |

### Whatsapp

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/whatsapp/send` | R | Send an outbound WhatsApp text or template message (staff/agent) |
| `POST` | `/api/v1/whatsapp/simulate` | O | Inject an inbound WhatsApp message without Meta credentials (labelled dry-run) |
| `GET` | `/api/v1/whatsapp/status` | P | WhatsApp channel mode and capability labels |
| `POST` | `/api/v1/whatsapp/voice` | O | Transcribe a voice note (or transcript) and extract a structured draft |
| `GET` | `/api/v1/whatsapp/webhook` | P | WhatsApp webhook verification challenge |
| `POST` | `/api/v1/whatsapp/webhook` | P | Receive WhatsApp Cloud API events (signature-verified, deduplicated) |

### Quality

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/quality/assess` | R | Assess produce quality from an uploaded image or image URL |
| `GET` | `/api/v1/quality/assessments` | R | List quality assessments |
| `GET` | `/api/v1/quality/assessments/{assessment_id}` | R | Quality assessment detail |
| `GET` | `/api/v1/quality/guide` | O | Quality grading guide (grades come from crops.grade_scale) |

### Forecasting

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/forecast` | R | List stored forecasts |
| `GET` | `/api/v1/forecast/models` | R | Model registry with versions and evaluation metrics |
| `POST` | `/api/v1/forecast/run` | R | Run a forecast over real database records |
| `POST` | `/api/v1/forecast/train` | R | Retrain a model and upsert its registry row |
| `GET` | `/api/v1/forecast/{forecast_id}` | R | Stored forecast detail |

### Food loss

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/food-loss/alerts/run` | R | Send spoilage/surplus alerts (deduplicated per listing, level and day) |
| `GET` | `/api/v1/food-loss/dashboard` | R | Food-loss dashboard aggregates (urgency, state, crop) |
| `POST` | `/api/v1/food-loss/rescue/{order_id}/verify` | R | Verify rescued volume (only after delivery is completed) |
| `GET` | `/api/v1/food-loss/risks` | R | Perishability ranking with urgency class and recommendations |
| `GET` | `/api/v1/food-loss/urgency/{listing_id}` | R | Urgency detail for one listing |

### Risk

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/risk/alerts` | R | List risk alerts |
| `POST` | `/api/v1/risk/alerts/{alert_id}/review` | R | Review, dismiss or escalate a risk alert |
| `GET` | `/api/v1/risk/dashboard` | R | Risk dashboard aggregates |
| `POST` | `/api/v1/risk/scan` | R | Scan platform signals and (de)duplicate alerts |

### Administration

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/admin/audit-logs` | R | Audit log search |
| `GET` | `/api/v1/admin/config` | R | Platform configuration values |
| `PUT` | `/api/v1/admin/config/{key}` | R | Create or update a configuration value (audited) |
| `GET` | `/api/v1/admin/health` | R | Platform health: database, counts, agent failures |
| `GET` | `/api/v1/admin/listings` | R | Listing moderation queue |
| `POST` | `/api/v1/admin/listings/{listing_id}/moderate` | R | Approve or reject a listing |
| `GET` | `/api/v1/admin/support-tickets` | R | Support ticket queue |
| `POST` | `/api/v1/admin/support-tickets` | A | Open a support ticket |
| `PATCH` | `/api/v1/admin/support-tickets/{ticket_id}` | R | Update a support ticket lifecycle |
| `GET` | `/api/v1/admin/transactions` | R | Transaction view across orders and payments |
| `GET` | `/api/v1/admin/usage` | R | Usage analytics for the admin console |
| `GET` | `/api/v1/admin/users` | R | List users with filters |
| `PATCH` | `/api/v1/admin/users/{user_id}` | R | Update a user's role / status / profile fields |
| `POST` | `/api/v1/admin/users/{user_id}/reactivate` | R | Reactivate a suspended user |
| `POST` | `/api/v1/admin/users/{user_id}/suspend` | R | Suspend a user (reason required) |
| `POST` | `/api/v1/admin/users/{user_id}/verify` | R | Set a user's verification status |
| `GET` | `/api/v1/admin/verifications` | R | Pending verification queue (farmers, buyers, transporters) |
| `POST` | `/api/v1/admin/verifications/{entity}/{entity_id}` | R | Decide a verification request |

### Analytics

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/analytics/dashboard/{role}` | A | Role-appropriate dashboard payload from real queries |
| `GET` | `/api/v1/analytics/impact` | O | Impact metrics (public read; each computed from rows with its formula attached) |
| `GET` | `/api/v1/analytics/impact/regional` | R | Regional supply vs demand grouped by state from real rows |
| `POST` | `/api/v1/analytics/impact/snapshot` | R | Persist the computed impact metrics as ImpactRecord snapshots |
| `GET` | `/api/v1/analytics/impact/snapshots` | R | Recent persisted impact snapshots |
| `GET` | `/api/v1/analytics/marketplace` | R | Marketplace funnel: listings, demand, matches, quotes, orders |
| `GET` | `/api/v1/analytics/metrics/definitions` | O | Metric registry: formula, source, unit and period for every metric (public read) |

### Uploads

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/uploads/image` | A | Upload an image (jpeg/png/webp, size validated) |

### AI orchestration

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/ai/agents` | R | Agent registry with responsibilities, tools and last run |
| `GET` | `/api/v1/ai/approvals` | R | Pending approvals for the current user |
| `POST` | `/api/v1/ai/approvals/{approval_id}/decision` | R | Approve / reject / modify / escalate / pause an AI proposal |
| `GET` | `/api/v1/ai/command-centre` | R | Live orchestration dashboard computed from the database |
| `GET` | `/api/v1/ai/health` | R | Orchestrator, provider and checkpoint modes |
| `GET` | `/api/v1/ai/tasks` | R | List AI tasks |
| `POST` | `/api/v1/ai/tasks` | R | Run an orchestrated multi-agent task |
| `GET` | `/api/v1/ai/tasks/{task_id}` | R | AI task detail |
| `GET` | `/api/v1/ai/tasks/{task_id}/approvals` | R | Approvals raised by a task |
| `POST` | `/api/v1/ai/tasks/{task_id}/cancel` | R | Cancel a task |
| `GET` | `/api/v1/ai/tasks/{task_id}/executions` | R | Agent executions for a task |
| `POST` | `/api/v1/ai/tasks/{task_id}/feedback` | R | Report an incorrect or unhelpful AI result |
| `POST` | `/api/v1/ai/tasks/{task_id}/instructions` | R | Add an instruction to a task |
| `POST` | `/api/v1/ai/tasks/{task_id}/pause` | R | Pause a task |
| `POST` | `/api/v1/ai/tasks/{task_id}/resume` | R | Resume a paused task |
| `POST` | `/api/v1/ai/tasks/{task_id}/retry` | R | Retry a task from scratch |
| `GET` | `/api/v1/ai/tasks/{task_id}/trace` | R | Ordered execution + tool trace for a task |

## 7. AI orchestration highlights

The `/api/v1/ai/*` endpoints are listed in the **AI orchestration** table above.
Behaviour worth knowing:

* `POST /ai/tasks` runs the LangGraph orchestration (intent → plan → agents →
  optional approval → summarize). The response carries a business `task_id`
  (`AIT-…`); poll `GET /ai/tasks/{task_id}` or subscribe to
  `WS /api/v1/ws?topics=agents`.
* `GET /ai/tasks/{task_id}/trace` is the ordered step log (agent, inputs,
  outputs, tools, durations, tokens). `/executions` is the raw row set.
* `GET /ai/approvals` lists approvals awaiting the caller;
  `POST /ai/approvals/{approval_id}/decision` takes
  `{"decision":"approve|reject|modify|escalate|pause","note":"…","modifications":{…}}`.
  Nothing that creates an order commits without this decision.
* `GET /ai/command-centre` is the live operator view; `GET /ai/agents` is the
  agent registry (names, responsibilities, tools, last run); `GET /ai/health`
  reports orchestrator/provider modes.

---

## 8. curl examples

All examples assume the demo seed (`make seed`) and a server on `:8000`.

### 8.1 Login

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"identifier":"buyer.a@agroconnect.ng","password":"Demo1234!"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
echo "${TOKEN:0:24}..."
```

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "refresh_token": "6rXH…",
  "token_type": "bearer",
  "expires_at": "2026-12-14T07:15:00Z",
  "user": {"id": "…", "full_name": "Grace Nnamdi", "role": "wholesaler", "is_verified": true}
}
```

### 8.2 List listings (marketplace search)

```bash
curl -s "http://localhost:8000/api/v1/listings?crop_name=tomato&state=Kwara&grade=A&per_page=5&sort=newest" \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool | head -40
```

Without a token the same call works (`O`/`P`) and returns only public sellable
listings. Response shape: `{"items":[…],"meta":{…},"filters":{…}}`.

### 8.3 Run matching

```bash
LISTING_ID=$(curl -s "http://localhost:8000/api/v1/listings?crop_name=tomato" \
  -H "Authorization: Bearer $TOKEN" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["items"][0]["id"])')

curl -s -X POST http://localhost:8000/api/v1/matches/run \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"listing_id\":\"$LISTING_ID\",\"limit\":5,\"persist\":true}" | python3 -m json.tool | head -60
```

Each candidate carries `score`, `distance_km`, `breakdown.components`,
`breakdown.weights`, `breakdown.detail`, `breakdown.blockers` and an
`explanation` sentence. `GET /api/v1/matches/weights` returns the weight table.

### 8.4 Create an order

```bash
curl -s -X POST http://localhost:8000/api/v1/orders \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"listing_id\":\"$LISTING_ID\",\"quantity\":100,\"unit\":\"crate\",
       \"delivery_address\":\"Mandate Market, Ilorin\",
       \"idempotency_key\":\"demo-order-$(date +%s)\"}" | python3 -m json.tool | head -40
```

`quantity` is validated (`> 0`), stock is reserved atomically, and
`platform_fee = subtotal × 0.015`. Repeating the call with the same
`idempotency_key` returns the same order instead of a second one.

### 8.5 Demo payment

```bash
ORDER_ID=<order id from 8.4>

PAY=$(curl -s -X POST http://localhost:8000/api/v1/payments/initiate \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"order_id\":\"$ORDER_ID\"}")
echo "$PAY" | python3 -m json.tool
REF=$(echo "$PAY" | python3 -c 'import json,sys; print(json.load(sys.stdin)["reference"])')

# Simulate the provider callback through the same signature-verified webhook path
curl -s -X POST "http://localhost:8000/api/v1/payments/demo/$REF/pay" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"channel":"demo_card","failed":false}' | python3 -m json.tool

curl -s "http://localhost:8000/api/v1/payments?order_id=$ORDER_ID" \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

The payment moves `initiated → paid`, the order moves to `paid`, and one
`payment_events` row is written with `signature_valid: true`. Replaying the same
call does not double-credit (`event_id` is unique).

### 8.6 AI task (once orchestration is live)

```bash
curl -s -X POST http://localhost:8000/api/v1/ai/tasks \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"intent":"find_buyers","message":"Who wants 200 crates of Grade A tomatoes?","channel":"web"}'
# → {"task_id":"AIT-…","status":"pending",…}

curl -s "http://localhost:8000/api/v1/ai/tasks/<task_id>/trace" -H "Authorization: Bearer $TOKEN"
curl -s "http://localhost:8000/api/v1/ai/approvals" -H "Authorization: Bearer $TOKEN"
```

### 8.7 Operations

```bash
curl -s http://localhost:8000/health | python3 -m json.tool
curl -s http://localhost:8000/api/v1/meta | python3 -m json.tool
curl -s http://localhost:8000/api/v1/metrics
```

### 8.8 WebSocket

```bash
websocat "ws://localhost:8000/api/v1/ws?token=$TOKEN&topics=agents,orders"
# → {"type":"connected","topics":["agents","orders"]}
# send: ping  →  pong
```

(`curl` cannot hold a WebSocket; `websocat` or a browser `WebSocket` works.)

---

## 9. Status machines clients must respect

Do not invent transitions; the server rejects them.

| Entity | States |
|---|---|
| Listing | `draft → pending_review → active → partially_reserved → reserved → sold`, plus `expired`, `rejected` |
| Demand | `open → matched → fulfilled`, plus `expired`, `cancelled` |
| Match | `proposed → accepted` / `rejected` / `expired` |
| Quote | `draft → sent → countered → accepted` / `rejected` / `expired` |
| Order | `draft → awaiting_approval → quoted → accepted → reserved → awaiting_payment → paid → awaiting_pickup → in_transit → delivered → completed`, plus `disputed`, `cancelled`, `refunded` |
| Payment | `initiated → pending → paid`, plus `failed`, `refunded` |
| Delivery | `assigned → en_route → picked_up → in_transit → delivered`, plus `failed`, `disputed`, `cancelled` |
| AI task | `pending → running → awaiting_approval → approved → completed`, plus `rejected`, `failed`, `cancelled`, `paused` |
| Approval | `pending → approved` / `rejected` / `modified` / `escalated` / `paused` |
| Dispute | `open → under_review → resolved` / `rejected` |
| Risk alert | `open → reviewed` / `dismissed` / `escalated` |

Authoritative lists: `backend/app/constants.py` (`LISTING_STATUSES`,
`ORDER_TRANSITIONS`, `PAYMENT_STATUSES`, `DELIVERY_STATUSES`, `AI_STATUSES`,
`APPROVAL_STATUSES`, `DISPUTE_STATUSES`, `ALERT_STATUSES`).
