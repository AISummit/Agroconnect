# AGROCONNECT AI — Build Contract (shared by all module owners)

This file is the integration contract. It is authoritative for file ownership,
conventions and endpoint paths. Read it before writing code; do not edit it.

## Runtime facts

- Repo root: `agroconnect-ai/`. Python venv: `agroconnect-ai/.venv` (all backend deps already
  installed: FastAPI 0.168, SQLAlchemy 2.1, Pydantic v2, LangGraph, scikit-learn, xgboost,
  Alembic, pytest). **Do not `pip install` into it** unless a package is genuinely missing;
  never reinstall pinned packages.
- Run backend commands from `agroconnect-ai/backend` using `../.venv/bin/python`.
- Local DB: SQLite at `backend/agroconnect.db` (`DATABASE_URL` overridable). No Postgres or
  Redis daemon is available in this environment — code must work without them.
- Frontend: Next.js 15 in `agroconnect-ai/frontend` (`npm install` there, own `node_modules`).
- Verified working: `../.venv/bin/python -m pytest -q` from `backend` (conftest seeds a fresh DB
  per test). Keep the suite green.

## Shared infrastructure (DO NOT EDIT — owned by the integrator)

`app/constants.py`, `app/models.py` (49 tables), `app/seed.py`, `app/main.py`,
`app/api/v1/router.py`, `app/core/*` (config, db, security, deps, errors, pagination, ratelimit,
logging), `app/services/{audit,geo,units,ids,realtime,messaging,notifications,storage,matching}.py`,
`tests/conftest.py`, `alembic.ini`, `migrations/`.

Key helpers you must reuse:

```python
from app.core.db import get_db
from app.core.deps import get_current_user, get_optional_user, require_permissions, require_roles, client_meta
from app.core.errors import AppError, NotFoundError, ConflictError, ValidationFailed, PermissionDenied
from app.core.pagination import PageParams, Page, page_meta, paginate_query, apply_sort
from app.core.config import settings
from app.models import ...            # every table already exists
from app.services import audit, units, geo, storage
from app.services.ids import business_reference
from app.services.notifications import notify
from app.services.realtime import manager, TOPIC_AGENTS, TOPIC_ORDERS, TOPIC_MARKET, TOPIC_ALERTS
from app.services.matching import score_pair, rank_matches, upsert_match, WEIGHTS
```

- Money is `Numeric(..., asdecimal=False)` → floats. Currency is NGN.
- IDs are UUID strings. Business references use `business_reference("order"|"listing"|...)`.
- Audit before commit: `audit.record(db, action="order.created", entity_type="order", entity_id=o.id,
  actor=user, after=audit.snapshot(o), ip_address=meta.ip, request_id=meta.request_id)`.
- Notifications: `notify(db, user=user_or_id, title=..., body=..., category="orders", channels=("in_app","whatsapp"), template="order.accepted", payload={...}, dedupe_key=f"order:{id}:accepted")`.
- Every list endpoint returns `Page[T]`-shaped JSON: `{"items": [...], "meta": {...}}`.
- Errors: raise `AppError` subclasses; the envelope is `{"error": {"code","message","details","request_id"}}`.
- Timestamps: `from app.models import utcnow`; all datetimes UTC-aware.
- Demo data must be labelled (`is_demo=True`) and never presented as live.

## Authentication contract

`POST /api/v1/auth/login` accepts `{"identifier": "<email or phone>", "password": "..."}` and returns
`{"access_token", "refresh_token", "token_type": "bearer", "expires_at", "user": {...}}`.
All seeded accounts use password `Demo1234!`. Accounts:

| key | email | role |
|---|---|---|
| admin | admin@agroconnect.ng | admin |
| support | support@agroconnect.ng | support_officer |
| farmer_amina | amina.farmer@agroconnect.ng | farmer (200 crates tomato listing `LST-DEMO200`) |
| farmer_tunde | tunde.farmer@agroconnect.ng | farmer |
| cooperative | manager@ilorin-coop.ng | cooperative_manager |
| buyer_a | buyer.a@agroconnect.ng | wholesaler (demand `DMD-DEMOA100`, 100 crates) |
| buyer_b | buyer.b@agroconnect.ng | retailer (demand `DMD-DEMOB100`, 100 crates) |
| transporter | musa.transport@agroconnect.ng | transporter |
| storage | coldstore@agroconnect.ng | storage_provider |

`GET /api/v1/users/me` returns the current user.

## Canonical endpoint map (paths below are AFTER the `/api/v1` prefix)

### auth (`routers/auth.py`)
- `POST /auth/register` (role, full_name, email, phone, password) → creates user + role profile stub
- `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`
- `POST /auth/verify/request` (send OTP), `POST /auth/verify/confirm` (code)
- `POST /auth/password/forgot`, `POST /auth/password/reset`
- `POST /auth/mfa/enable`, `POST /auth/mfa/verify`, `POST /auth/mfa/disable`
- `GET  /auth/sessions` (active refresh tokens), `DELETE /auth/sessions/{id}`
- `GET  /auth/permissions` (effective permission list)

### users (`routers/users.py`)
- `GET/PATCH /users/me`, `POST /users/me/avatar`, `POST /users/me/password`
- `GET/PUT /users/me/preferences` (language, notifications, low_data_mode)
- `GET /users/{id}` (self or staff)

### farmers (`routers/farmers.py`)
- `POST/GET /farmers` (profile create/list — staff list all, farmer sees own)
- `GET/PATCH /farmers/me`, `GET /farmers/{id}`, `POST /farmers/{id}/verify` (staff)
- `POST/GET /farmers/me/farms`, `PATCH/DELETE /farmers/me/farms/{farm_id}`
- `POST/GET /farmers/me/planting-records`, `PATCH /planting-records/{id}`
- `GET /farmers/me/analytics`
- `GET/POST /farmers/cooperatives`, `GET /farmers/cooperatives/{id}`

### crops (`routers/crops.py`)
- `GET /crops`, `GET /crops/{id}`, `POST /crops` (admin), `PATCH /crops/{id}` (admin)
- `GET /crops/units`, `POST /crops/units` (admin)
- `POST /crops/convert` (quantity, from_unit, to_unit, crop_id?) → kg factor used

### listings (`routers/listings.py`)
- `POST /listings` (farmer), `GET /listings` (public marketplace search: `q, crop_id, state, lga,
  grade, min_price, max_price, available_before, radius_km, lat, lon, status, farmer_id, sort`)
- `GET /listings/{id}`, `PATCH /listings/{id}`, `DELETE /listings/{id}`
- `POST /listings/{id}/submit`, `POST /listings/{id}/reserve` (staff/buyer preview),
  `POST /listings/{id}/moderate` (staff: approve/reject), `POST /listings/{id}/refresh`
- `POST /listings/{id}/images` (multipart), `DELETE /listings/{id}/images/{image_id}`
- `GET /listings/{id}/matches`
- `GET /listings/mine`, `GET /listings/duplicates/{id}` (duplicate detection, staff)
- `POST /listings/voice` (multipart audio or text transcript → extracted draft; may return
  `extraction` with `needs_confirmation`)
- `GET /listings/meta/filters` (crops, grades, states, units for filter UI)

### buyers (`routers/buyers.py`)
- `POST/GET /buyers` (profile), `GET/PATCH /buyers/me`, `GET /buyers/{id}`
- `POST /buyers/{id}/verify` (staff)
- `GET /buyers/me/analytics`

### demand (`routers/demand.py`)
- `POST /demand`, `GET /demand` (filters: crop_id, state, status, buyer_id, required_before),
  `GET /demand/{id}`, `PATCH /demand/{id}`, `POST /demand/{id}/close`
- `GET /demand/{id}/matches`, `GET /demand/mine`, `GET /demand/{id}/quotes`
- `POST /demand/{id}/recurring` (recurring template)
- `GET /demand/meta/summary` (open demand aggregation by crop/state)

### matching (`routers/matching.py`)
- `POST /matches/run` (body: listing_id or demand_id, limit) → ranked, persisted matches with breakdown
- `GET /matches/{id}`, `GET /matches` (mine, status filter)
- `POST /matches/{id}/accept`, `POST /matches/{id}/reject`
- `GET /matches/weights` (explainable weights)

### market (`routers/market.py`)
- `GET /market/prices` (crop_id, state, market, max_age_hours; each row has source/observed_at/confidence/is_demo/stale)
- `POST /market/prices` (staff/agent), `GET /market/prices/{crop_id}/trend?days=30`
- `GET /market/compare?crop_id=&state=` (market comparison with best/worst spread)
- `GET /market/recommendation?crop_id=&state=&grade=` (price recommendation + provenance + confidence)
- `GET /market/sources`, `GET /market/staleness`

### quotes (`routers/quotes.py`)
- `POST /quotes`, `GET /quotes`, `GET /quotes/{id}`
- `POST /quotes/{id}/send`, `POST /quotes/{id}/accept`, `POST /quotes/{id}/reject`,
  `POST /quotes/{id}/counter` (creates child quote linked by `parent_quote_id`)
- `GET /quotes/{id}/history`

### orders (`routers/orders.py`)
- `POST /orders` (draft, atomic inventory reservation, idempotency_key), `GET /orders` (role-scoped),
  `GET /orders/{id}`, `PATCH /orders/{id}`
- `POST /orders/{id}/submit`, `POST /orders/{id}/approve`, `POST /orders/{id}/cancel`,
  `POST /orders/{id}/advance` (body `{"status": "..."}`; validates `ORDER_TRANSITIONS`)
- `GET /orders/{id}/timeline`, `GET /orders/{id}/invoice` (PDF-less JSON invoice),
  `GET /orders/{id}/receipt`
- `GET /orders/stats/summary`

### payments (`routers/payments.py`)
- `POST /payments/initiate` (order_id) → authorization_url (demo provider returns hosted demo URL)
- `POST /payments/verify` (reference) — server-side provider verification
- `POST /payments/webhook/{provider}` — signature verified, idempotent (`PaymentEvent.event_id`)
- `GET /payments/{id}`, `GET /orders/{order_id}/payments` (or `/payments?order_id=`)
- `POST /payments/{id}/refund` (staff)
- `POST /payments/demo/{reference}/pay` (demo provider only: simulates provider callback through the
  same verified webhook path, clearly labelled)

### logistics (`routers/logistics.py`) + deliveries
- `POST/GET /logistics/transporters`, `GET/PATCH /logistics/transporters/me`
- `POST/GET /logistics/vehicles`, `PATCH /logistics/vehicles/{id}`
- `POST/GET /logistics/availability` (transporter declares windows)
- `POST /logistics/estimate` (pickup/dropoff coords or state, weight_kg, refrigerated) →
  distance, cost breakdown, rule provenance; **no availability claim**
- `GET /logistics/vehicles/available?required_on=&origin_state=&weight_kg=` (confirmed availability only)
- `POST /logistics/assign` (order_id, vehicle_id) → delivery record
- `POST /logistics/consolidate` (order_ids) → feasibility + combined cost
- `POST/GET /storage/providers`, `POST /storage/providers/{id}/reserve` (capacity days)
- `GET /deliveries`, `GET /deliveries/{id}`, `POST /deliveries/{id}/status` (tracking events),
  `POST /deliveries/{id}/proof` (multipart photo + signature name),
  `POST /deliveries/{id}/confirm` (buyer confirms receipt), `GET /deliveries/{id}/tracking`

### disputes (`routers/disputes.py`)
- `POST /disputes`, `GET /disputes`, `GET /disputes/{id}`, `POST /disputes/{id}/review`,
  `POST /disputes/{id}/resolve`

### notifications (`routers/notifications.py`)
- `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/{id}/read`,
  `POST /notifications/read-all`, `GET/PUT /notifications/preferences`, `POST /notifications/test`

### conversations / whatsapp (`routers/conversations.py`, `routers/whatsapp.py`)
- `GET/POST /conversations`, `GET /conversations/{id}`, `POST /conversations/{id}/messages`,
  `POST /conversations/{id}/handover`, `POST /conversations/{id}/close`
- `GET /whatsapp/webhook` (hub.challenge verification), `POST /whatsapp/webhook`
  (X-Hub-Signature-256 verification, message dedupe, AI reply, human handover)
- `POST /whatsapp/send` (staff/agent outbound template or text)
- `POST /whatsapp/voice` (audio upload → transcription → structured extraction)
- `POST /whatsapp/simulate` (dry-run: inject an inbound message without Meta credentials)

### AI (`routers/ai.py`)
- `POST /ai/tasks` (intent, message, channel, context) → runs the LangGraph orchestration
- `GET /ai/tasks`, `GET /ai/tasks/{task_id}`, `GET /ai/tasks/{task_id}/executions`,
  `GET /ai/tasks/{task_id}/trace`, `GET /ai/tasks/{task_id}/approvals`
- `POST /ai/tasks/{task_id}/pause`, `/resume`, `/cancel`, `/retry`
- `POST /ai/tasks/{task_id}/instructions` (add instruction during execution)
- `POST /ai/tasks/{task_id}/feedback` (report incorrect AI result)
- `GET /ai/approvals` (pending for current user), `POST /ai/approvals/{id}/decision`
  (`approve|reject|modify|escalate|pause`, note, modifications)
- `GET /ai/command-centre` (live dashboard payload: running tasks, agent statuses, durations, tokens,
  costs, recent tool calls, failures, approvals)
- `GET /ai/agents` (registry with responsibilities + last run status)
- `GET /ai/health` (orchestrator/provider modes)
- `WS /api/v1/ws?topics=agents` (push agent execution events)

### forecasting / food-loss / quality / risk
- `POST /forecast/run` (kind, crop_id, state, horizon_days), `GET /forecast` (filters),
  `GET /forecast/{id}`, `GET /forecast/models` (registry + metrics), `POST /forecast/train`
- `GET /food-loss/risks` (perishability ranking, urgency class, remaining usable hours, storage and
  buyer recommendations), `GET /food-loss/urgency/{listing_id}`, `POST /food-loss/alerts/run`,
  `GET /food-loss/dashboard`, `POST /food-loss/rescue/{order_id}/verify` (verified rescue only after
  delivery confirmation)
- `POST /quality/assess` (listing_id + image or image_url; vision provider or labelled heuristic),
  `GET /quality/assessments`, `GET /quality/assessments/{id}`, `GET /quality/guide`
- `GET /risk/alerts`, `POST /risk/scan`, `POST /risk/alerts/{id}/review`, `GET /risk/dashboard`

### admin (`routers/admin.py`)
- `GET /admin/users`, `PATCH /admin/users/{id}` (role/status), `POST /admin/users/{id}/suspend`,
  `POST /admin/users/{id}/reactivate`, `POST /admin/users/{id}/verify`
- `GET /admin/verifications` (pending farmers/buyers/transporters), `POST /admin/verifications/{entity}/{id}`
- `GET /admin/listings` (moderation queue), `POST /admin/listings/{id}/moderate`
- `GET /admin/transactions`, `GET /admin/health`, `GET /admin/config`, `PUT /admin/config/{key}`
- `GET /admin/audit-logs`, `GET /admin/support-tickets`, `POST /admin/support-tickets`,
  `PATCH /admin/support-tickets/{id}`, `GET /admin/usage`

### analytics (`routers/analytics.py`)
- `GET /analytics/impact` (every metric has `value`, `unit`, `calculation`, `source`, `period`, `is_estimate`)
- `GET /analytics/impact/regional`, `GET /analytics/marketplace`, `GET /analytics/dashboard/{role}`
- `GET /analytics/metrics/definitions`, `POST /analytics/impact/snapshot` (staff)

### uploads (`routers/uploads.py`)
- `POST /uploads/image` (multipart; validates type/size via `storage.save_image`)

## Conventions for every module owner

1. **Own only your listed files.** Never edit shared files above, another owner's files, or
   `app/api/v1/router.py`. If a shared file genuinely needs a change, report it in your final message.
2. Validate all input with Pydantic schemas in `app/schemas/<domain>.py`; enforce authorization on the
   server with `require_permissions`/`require_roles` and ownership checks in the service layer.
3. Persist real data — no placeholder values. A metric you return must be computed from a query.
4. When a provider is unconfigured, return an explicitly labelled fallback (`is_demo`, `source`,
   `provider="heuristic"`, `"simulated"`) and never claim a live result.
5. Transactions: wrap multi-row mutations in one commit; use `with db.begin_nested()` or explicit
   `db.commit()` at the end of a service call. Never commit inside a loop.
6. Concurrency: inventory reservations must be atomic (conditional UPDATE on
   `quantity_reserved + qty <= quantity` and check `rowcount`), never read-modify-write.
7. Idempotency: payment webhooks and order creation must tolerate duplicate delivery.
8. Write tests in your own `tests/test_<domain>.py` files using the fixtures in `tests/conftest.py`
   (`client`, `auth("farmer_amina")`, `db`, `accounts`).
9. Run `../.venv/bin/python -m pytest -q tests/test_<your files>.py` before finishing; then run the
   whole suite once and report any failure that belongs to another owner.
10. Report at the end: files created, endpoints implemented, tests passing count, limitations,
    and anything the integrator must reconcile.
