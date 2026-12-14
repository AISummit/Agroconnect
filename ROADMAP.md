# ROADMAP

What is implemented **today**, what is deliberately deferred and why, and what
comes next. Status here is a snapshot of the repository — when in doubt,
`ls backend/app/api/v1/routers/` and `GET /openapi.json` are the truth.

Legend: ✅ implemented · 🟡 partial / contract only · ⬜ planned

---

## 1. Implemented now

### 1.1 Backend platform (✅)

| Area | Evidence |
|---|---|
| App factory, middleware chain, error envelope | `backend/app/main.py`, `app/core/errors.py` |
| 47-table schema + Alembic history (incl. PostGIS) | `app/models.py`, `migrations/versions/*` |
| Deterministic demo seed (9 accounts, 16 crops, prices, listings, demand) | `app/seed.py` |
| Auth: Argon2id/PBKDF2, JWT access + rotating hashed refresh, OTP, password reset, MFA, sessions, lockout | `core/security.py`, `routers/auth.py` |
| RBAC: 45 permissions × 10 roles, runtime-extensible | `app/constants.py`, `core/deps.py` |
| Explainable matching with blockers and stored breakdown | `services/matching.py` |
| Unit normalisation (crate/basket/bag/tuber/bunch → kg) | `services/units.py` |
| Geo: haversine + documented road factor, state/LGA centroids | `services/geo.py` |
| Audit trail, notifications (dedupe + preferences), messaging adapters | `services/{audit,notifications,messaging}.py` |
| Storage: MIME/size validation, S3 with local fallback | `services/storage.py` |
| WebSocket fan-out by topic | `services/realtime.py`, `main.py` |
| Health/ready/meta/metrics endpoints | `main.py` |
| WhatsApp transport: signature verify, text/template/media, dry-run | `integrations/whatsapp.py` |
| Payments: demo/Paystack/Flutterwave initialize + verify + signed webhooks | `integrations/payments.py` |
| Speech: Whisper transcription / TTS when an LLM key exists | `integrations/voice.py` |

### 1.2 API surface

| Domain | Router | Status |
|---|---|---|
| auth (login/refresh/OTP/MFA/sessions/permissions) | `auth.py` | ✅ |
| users (me, avatar, password, preferences) | `users.py` | ✅ |
| farmers (profile, farms, planting records, cooperatives) | `farmers.py` | ✅ |
| crops (catalogue, units, conversion) | `crops.py` | ✅ |
| listings (CRUD, submit, moderate, images, voice, matches, duplicates) | `listings.py` | ✅ |
| buyers | `buyers.py` | ✅ |
| demand (CRUD, close, matches, quotes, recurring, summary) | `demand.py` | ✅ |
| matching (run, accept/reject, weights) | `matching.py` | ✅ |
| quotes (send/accept/reject/counter/history) | `quotes.py` | ✅ |
| orders (create, submit, approve, advance, timeline, invoice, stats) | `orders.py` | ✅ |
| payments (initiate, verify, webhook, refund, demo pay) | `payments.py` | ✅ |
| market (prices, trend, compare, recommendation, sources, staleness) | `market.py` | ✅ |
| logistics + deliveries (transporters, vehicles, availability, estimate, assign, consolidate) | `logistics.py`, `deliveries.py` | ✅ |
| storage providers / reservations | `storage.py` | ✅ |
| disputes | `disputes.py` | ✅ |
| notifications | `notifications.py` | ✅ |
| conversations + WhatsApp webhooks/commands | `conversations.py`, `whatsapp.py` | ✅ |
| forecasting | `forecasting.py` | ✅ |
| food loss | `foodloss.py` | ✅ |
| quality assessment | `quality.py` | ✅ |
| risk alerts | `risk.py` | ✅ |
| admin (users, verification, moderation, config, audit, tickets, usage) | `admin.py` | ✅ |
| analytics (impact, regional, marketplace, dashboards, definitions) | `analytics.py` | ✅ |
| uploads | `uploads.py` | ✅ |
| **AI orchestration** (`/ai/tasks`, approvals, command centre, agents, health) | `ai.py` (16 endpoints) | ✅ |

### 1.3 AI layer

| Piece | Status |
|---|---|
| Agent roster: supply, demand, market, matching, logistics, quality, negotiation, risk, recommendation (`app/ai/team.py`) | ✅ |
| LangGraph pipeline: planner → planned agents → recommendation → approval/failure → finalize (`app/ai/pipeline.py`) | ✅ |
| Intent plans (8 intents) + synonyms, JSON-safe `AgentState` | ✅ |
| Tools (`app/ai/toolkit.py`) recorded as `ToolInvocation` rows | ✅ |
| LLM abstraction: heuristic / openai / anthropic / openai_compatible (`app/ai/llm.py`) | ✅ |
| Human approval gates for `new_listing` + `match_request` (`human_approvals`) | ✅ |
| Observability: `agent_executions`, trace endpoint, command centre, WebSocket topic | ✅ |
| Durable task checkpoint mirror (`app/ai/checkpointing.py`) | ✅ (LangGraph saver is in-process; a suspended run resumes from the mirror after a restart) |
| Orchestration tests (`tests/test_agents.py`) | ✅ |

### 1.4 Clients

| Client | Status |
|---|---|
| Frontend foundation: design system (`components/ui/*`), API client (`lib/api/*`), auth context, hooks per domain, charts, domain cards | ✅ |
| Landing page, login, register, forgot-password | ✅ |
| Dashboards: farmer, buyer, transporter | ✅ (first pass) |
| Remaining role surfaces (cooperative manager, storage, support/admin console, marketplace browse, listing/order detail, approvals inbox, command centre) | 🟡 in progress |
| Vitest unit tests | 🟡 toolchain installed (`vitest`, `jsdom`, Testing Library); `test` script and suites pending |
| Mobile (Expo Router client): app config, tsconfig, env convention | 🟡 scaffold + types; screens in progress |

### 1.5 Tooling and delivery

| Item | Status |
|---|---|
| `docker-compose.yml` (Postgres+PostGIS, Redis, backend, worker profile, frontend, volumes, healthchecks) | ✅ |
| `backend/Dockerfile`, `frontend/Dockerfile` (multi-stage, non-root) + `.dockerignore`s | ✅ (reviewed, not built here — no Docker daemon) |
| `Makefile`, `scripts/{dev,test,seed,demo}.sh` | ✅ |
| `.github/workflows/ci.yml` (backend, frontend, mobile, config, docker jobs) | ✅ |
| `.env.example` covering all 85 `Settings` fields + `frontend/.env.example` + `mobile/.env.example` | ✅ |

---

## 2. Deliberately deferred (and why)

| Deferred | Why | What would unblock it |
|---|---|---|
| **PostgreSQL/PostGIS in CI** | The reference environment has no Postgres; SQLite keeps the suite fast and dependency-free. The PostGIS migration is a dialect-guarded no-op. | A `services: postgis` CI job running `alembic upgrade head` + the geography queries |
| **Celery worker + `app/jobs.py`** | Jobs are fast enough to run inline (`JOBS_EAGER=true`); a broker adds an operational dependency the demo does not need. | A `celery_app` module + Redis; compose profile already exists |
| **Redis-backed rate limiting** | Single-process demo; the in-process window is exact for one worker. | Wire `REDIS_URL` into `core/ratelimit.py` |
| **Live LLM/vision by default** | Determinism for tests and demos; a key is a cost and a network dependency. Heuristic paths must stay correct anyway. | Set `LLM_PROVIDER` + `LLM_API_KEY` |
| **Real market data feed** (`MARKET_DATA_PROVIDER=remote`) | No licensed feed; seeded observations are labelled `is_demo`. | Implement the fetch + provenance pipeline; keep `stale` semantics |
| **Google/OSM routing** | Internal haversine × 1.28 is adequate for Kwara-scale distances and needs no key. | A routing adapter behind `MAPS_PROVIDER` |
| **FCM HTTP v1** | Legacy `key=` API still supported; v1 needs a service-account flow. | Service-account OAuth2 + `FCM_PROJECT_ID` |
| **Twilio SMS** | Termii is the Nigeria-first provider; console fallback covers demos. `twilio` is validated in settings but has no adapter. | `send_sms` twilio branch + `TWILIO_*` settings |
| **Sentry** | `SENTRY_DSN` is configured but no SDK is initialised; structured logs + request ids cover local work. | `sentry_sdk.init()` in `create_app()` |
| **Data export / erasure endpoints (NDPA)** | Needs product decisions on scope and format. | `GET /users/me/export`, `DELETE /users/me` |
| **Automatic retention purge** | Policy is documented; running it needs a scheduler. | A cron/Celery job deleting by the DATABASE.md retention table |
| **Browser E2E (Playwright)** | Frontend screens are still being built; tests would churn. | Playwright covering E2E-1 in TESTING.md |
| **Load/stress testing** | Traffic profile unknown before pilot. | k6/Locust against `/listings` search + matching |

---

## 3. Prioritised next steps

### P0 — finish the current scope

1. **AI orchestration hardening**: durable (DB-backed) LangGraph checkpointer so a
   suspended task can be resumed by a *different* process, plus tests that force
   each agent's failure path and the `modify` approval branch.
2. **Frontend completion**: marketplace browse, listing detail + create, demand,
   quotes, order detail/timeline, approvals inbox, food-loss dashboard, admin
   and support consoles, storage role surface.
3. **Frontend tests**: add a `test` script (Vitest) and suites for the API
   client, auth context and critical components.
4. **Mobile screens**: login, listings, demand, orders, notifications on the
   Expo Router client; `npm run typecheck` in CI already guards types.
5. **Reconcile the known inconsistencies** listed below (router-level naming,
   Twilio/maps/market-data settings that are configured but unused).

### P1 — production readiness

6. **Postgres + PostGIS CI job** (migrate from zero, run the geography paths on
   real PostGIS, round-trip `downgrade`).
7. **Celery worker** + Redis rate limiting; remove the `JOBS_EAGER` assumption
   from any handler that assumes synchronous completion.
8. **Security hardening** from SECURITY.md §10: CSP/security headers, magic-byte
   upload validation, MFA secret encryption, refresh-token `family_id`.
9. **Observability**: Sentry init, Prometheus counters beyond row counts,
   dashboard for webhook failures and agent failure ratio.
10. **Backup/restore rehearsal** documented with real timings; PITR if the pilot
    data matters.

### P2 — market fit and scale

11. **Real price ingestion** with per-source provenance and conflict handling.
12. **Routing provider** (Google/OSRM) with traffic-aware ETAs, keeping internal
    distance as fallback.
13. **Learned ranking** replacing the static weights once there is deal history
    (the API shape already carries `breakdown` and `weights`).
14. **Search**: Postgres full-text or Meilisearch for `q`, cursor pagination for
    deep pages, CDN for images.
15. **NDPA data-subject tooling** and an automated retention job.
16. **Pilot instrumentation**: impact metrics with `is_estimate` vs `verified`
    clearly separated in the UI, and a public "method" page.

---

## 4. Known inconsistencies to reconcile

Collected while writing this documentation; each is a small, real mismatch
between code and contract.

1. **Table count.** `docs/BUILD_CONTRACT.md` says "49 tables";
   `Base.metadata.tables` has **47**. Documentation uses 47.
2. **Two AI module layouts.** The runtime uses `app/ai/orchestration/`
   (`graph.py`, `service.py`, `tools.py`, `state.py`, `providers.py`, `orders.py`,
   `observability.py`, `demo.py`). The earlier layout — `agents.py`, `graph.py`,
   `pipeline.py`, `team.py`, `toolkit.py`, `telemetry.py`, `checkpointing.py`,
   `orchestrator.py`, `tools.py`, `observability.py`, `checkpoints.py`,
   `_state.py`, `llm.py` — is still importable. Harmless (re-exports/older
   implementation) but confusing: delete one layout or state which is
   canonical.
3. **`SMS_PROVIDER=twilio`** is an accepted setting but `send_sms()` has no
   Twilio branch (it falls through to the console adapter).
4. **`MAPS_PROVIDER=google|osm`** (and `GOOGLE_MAPS_API_KEY`, `OSM_ROUTE_URL`)
   are accepted but unused — distance is always internal haversine × 1.28.
5. **`MARKET_DATA_PROVIDER=remote` / `MARKET_DATA_URL`** are unused; prices come
   from the database only.
6. **`FCM_PROJECT_ID`** is unused (legacy `key=` FCM endpoint only).
7. **`SENTRY_DSN`** is unused (no SDK initialised).
8. **`REDIS_URL` / `CELERY_*`** are unused by application code today (only
   `runtime_mode` reports them); the worker service expects an `app/jobs.py`.
9. **Frontend `package.json` has no `test` script** although the Vitest +
   Testing Library toolchain is installed; CI and `scripts/test.sh` handle its
   absence.
10. **`mobile/` has no `package-lock.json`**; CI falls back to `npm install` when
    the lockfile is absent.
