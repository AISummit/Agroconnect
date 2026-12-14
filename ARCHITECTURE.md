# ARCHITECTURE

This document describes how AGROCONNECT AI is put together: the components that
exist today, the request flows that bind them, the multi-agent design, and the
decisions behind both. Statements are marked **implemented** when the code is in
the repository and **designed** when the contract exists but the module is still
being built (see [ROADMAP.md](ROADMAP.md) for live status).

---

## 1. System context

AGROCONNECT AI is a coordination platform, not a marketplace listing board. Its
job is to take an informal, phone-driven produce trade and give it:

1. **a shared source of truth** (one database of supply, demand, prices, orders,
   deliveries and their state machines),
2. **an explainable reason to pair a seller with a buyer**, and
3. **a safe automation layer** where AI proposes and humans commit.

Primary users: smallholder farmers, cooperative managers, wholesalers,
retailers, restaurants, transporters, cold-store operators, support officers and
administrators — all in Kwara State, Nigeria, trading in NGN.

External surfaces: web (Next.js), WhatsApp (Cloud API), voice notes,
SMS/email/push, and a mobile client.

---

## 2. Components

### 2.1 Runtime topology

```
                       ┌─────────────────────────────────────────────┐
  Browser / mobile ───►│  Next.js 15 (App Router, React 19, TS)      │
                       │  :3000  — server components + client fetches│
                       └───────────────┬─────────────────────────────┘
                                       │ HTTPS JSON  (+ WSS for events)
                       ┌───────────────▼─────────────────────────────┐
  WhatsApp webhook ───►│  FastAPI application (backend/app/main.py)  │
  Payment webhook  ───►│  :8000                                      │
                       │  ├─ middleware: GZip, request-id, rate-limit│
                       │  ├─ /api/v1/*  → 27 domain routers          │
                       │  ├─ /api/v1/ws → WebSocket fan-out          │
                       │  ├─ /health /ready /api/v1/meta /metrics    │
                       │  └─ /uploads/* → local static images        │
                       └───────────────┬─────────────────────────────┘
                                       │
              ┌────────────────────────┼─────────────────────────┐
              ▼                        ▼                         ▼
      ┌───────────────┐      ┌──────────────────┐      ┌──────────────────┐
      │ Services      │      │ AI orchestration │      │ Integrations     │
      │ (app/services)│      │ (app/ai)         │      │ (app/integrations)│
      └───────┬───────┘      └────────┬─────────┘      └────────┬─────────┘
              └───────────────────────┼─────────────────────────┘
                                      ▼
                       ┌──────────────────────────────────┐
                       │ SQLAlchemy 2.0 / 47 tables       │
                       │ SQLite (dev) · Postgres+PostGIS   │
                       └──────────────────────────────────┘
```

**Implemented:** `app/main.py` (app factory, middleware chain, health, ready,
meta, metrics, WebSocket), 27 domain router modules wired by
`app/api/v1/router.py`, `app/core/*`, `app/services/*`, `app/models.py`,
`app/seed.py`, Alembic migrations.

**Implemented as well:** all 27 domain routers (236 operations), the AI
orchestration package (`app/ai/`: `team.py`, `pipeline.py`, `service.py`,
`toolkit.py`, `llm.py`, `telemetry.py`, `checkpointing.py`), the provider
adapters (`app/integrations/`: payments, WhatsApp, voice) and the Pydantic
schemas (`app/schemas/`).

### 2.2 FastAPI application factory

`create_app()` in `backend/app/main.py`:

| Concern | Implementation |
|---|---|
| Lifespan | configures logging, binds the WebSocket manager to the event loop, `init_db()` (create-all for dev/demo), optional `ensure_seed_data()` when `DEMO_MODE`, ensures `UPLOAD_DIR` exists |
| Middleware order (outermost first) | `GZipMiddleware` (≥800 B) → `RequestContextMiddleware` (request id, timing, structured log) → `RateLimitMiddleware` (per-IP sliding window) → `CORSMiddleware` (`settings.cors_origins`) |
| Errors | `register_error_handlers()` — one envelope for `AppError`, validation, `IntegrityError`, Starlette HTTP and unhandled exceptions |
| API | `api_router` mounted at `settings.api_v1_prefix` (`/api/v1`) |
| Ops endpoints | `GET /health` (DB probe, `503` when degraded), `GET /ready`, `GET /api/v1/meta` (runtime modes), `GET /api/v1/metrics` (minimal Prometheus text) |
| Realtime | `WS /api/v1/ws?token=…&topics=agents,orders,deliveries,alerts` — token-authenticated, `ping`/`pong` keepalive |
| Static | `/uploads` served from `settings.upload_dir` (S3 URLs are absolute when S3 is configured) |

### 2.3 Service layer

`backend/app/services/` holds the logic that more than one router needs. It is
deliberately dependency-light and DB-first.

| Module | Responsibility | Key facts |
|---|---|---|
| `matching.py` | Explainable supply↔demand scoring | `WEIGHTS = {crop .28, quantity .22, distance .18, price .12, quality .08, timing .07, reliability .05}`, `MIN_SCORE = 35.0`, hard blockers, per-component `detail`, `upsert_match()` persists breakdown + explanation |
| `units.py` | Nigerian unit → kg normalisation | `DEFAULT_UNITS` (kg, g, tonne, bag_50, bag_100, basket, crate, tuber, bunch, piece, litre) each with a source note; `CROP_UNIT_OVERRIDES`; DB-first resolution via `kg_per_unit()` |
| `geo.py` | Distance and place lookup | haversine, `road_distance_km()` = haversine × **1.28** documented road factor, `resolve_coordinates()` (36 state centroids + 16 Kwara LGAs), `bounding_box()` for SQLite radius filtering |
| `audit.py` | Audit trail | `record(db, action, entity_type, entity_id, actor, before, after, ip_address, request_id)` + `snapshot()` |
| `notifications.py` | Notification persistence + dispatch | preferences per (channel, category), `dedupe_key`, retries counter, in-app WebSocket publish |
| `messaging.py` | Channel adapters | `send_sms`, `send_email`, `send_whatsapp_text`, `send_push`; never raise on provider outage; console adapters return `status="simulated"` |
| `storage.py` | Image intake | MIME allow-list (jpeg/png/webp), size cap, SHA-256-derived filename, S3 with **local fallback on failure** |
| `realtime.py` | WebSocket fan-out | topic registry (`TOPIC_AGENTS`, `TOPIC_ORDERS`, `TOPIC_MARKET`, `TOPIC_ALERTS`), per-user publish, loop-safe scheduling from sync code |
| `ids.py` | Business references | `business_reference("order") → ORD-…`, prefixes for listing/demand/quote/order/payment/delivery/ai_task/dispute/ticket/approval; time-sortable base + 6 random chars |

### 2.4 Persistence

* `/api/v1/*` uses `get_db()` — one `Session` per request, closed in `finally`.
* Scripts, jobs and agents use `session_scope()` — commit on success, rollback
  on exception.
* SQLite gets `PRAGMA foreign_keys=ON` and `journal_mode=WAL` on connect; the
  in-memory test database uses `StaticPool`.
* `init_db()` (`create_all`) exists for dev/demo/test. **Production path is
  Alembic** (`alembic upgrade head`), which also adds PostGIS geography columns
  and GiST indexes.

---

## 3. Request flows

### 3.1 The headline journey: listing → match → approval → order → payment → delivery

```
Farmer                 Backend                                    Buyer / Staff / Transporter
──────                 ───────                                    ──────────────────────────
POST /listings ───────► validate (Pydantic) → unit → kg
                        business_reference("listing")
                        audit.record(listing.created)
POST /listings/{id}/submit ─► status pending_review
                        staff: POST /listings/{id}/moderate ──────► status active
                                                                  ◄── POST /demand (buyer)
POST /matches/run ────► candidates (same crop, sellable, stock>0)
                        score_pair() per pair → breakdown
                        upsert_match() persists score/explanation
                        notify() + ws publish
   ◄── ranked matches with weights + blockers
                                                                  ◄── POST /matches/{id}/accept
AI proposes order ────► HumanApproval(kind=order_creation) ────────► human decides
POST /approvals/{id}/decision  (approve|reject|modify|escalate|pause)
POST /orders ─────────► atomic reservation:
                        UPDATE … SET quantity_reserved = quantity_reserved + qty
                        WHERE quantity_reserved + qty <= quantity  (check rowcount)
                        platform_fee = subtotal × 0.015
                        idempotency_key guards duplicate creation
POST /payments/initiate ─► provider authorization_url (demo provider → hosted demo URL)
webhook (verified) ───► PaymentEvent(event_id unique) → Payment.status = paid
                        Order.status → paid ; audit + notify
POST /logistics/assign ─► Delivery(assigned) ─────────────────────► transporter: POST /deliveries/{id}/status
                                                                  (tracking events appended)
                        buyer: POST /deliveries/{id}/confirm ────► delivery delivered
                        impact/verified rescue counted only now
```

### 3.2 Inbound WhatsApp message

```
Meta ──POST /api/v1/whatsapp/webhook──► verify X-Hub-Signature-256 (app secret)
                                        dedupe on external_message_id
                                        upsert Conversation(channel=whatsapp)
                                        Message(inbound) persisted
                                        intent detected → AI task created
                                        reply dispatched (or dry-run logged)
                                        human handover if confidence low / user asks
GET /api/v1/whatsapp/webhook ────────► hub.challenge echo (verify token)
POST /api/v1/whatsapp/simulate ──────► same path without Meta credentials (labelled)
```

### 3.3 Payment webhook (idempotent, signature-verified)

```
Provider ──POST /api/v1/payments/webhook/{provider}──►
   1. read raw body
   2. verify signature (Paystack HMAC-SHA512 / Flutterwave verif-hash)
   3. insert PaymentEvent(event_id=…, unique)  → duplicate delivery = no-op
   4. re-fetch the transaction server-side (POST /payments/verify semantics)
   5. update Payment + Order atomically, audit, notify
```

The demo provider calls the *same* handler through
`POST /payments/demo/{reference}/pay`, so the demo exercises production code
paths instead of a mock.

### 3.4 Read path (marketplace search)

```
GET /listings?q=&crop_id=&state=&lga=&grade=&min_price=&max_price=
             &available_before=&radius_km=&lat=&lon=&status=&farmer_id=&sort=
   → PageParams(page, per_page ≤ 100, sort, order)
   → filters applied in SQL (index ix_listings_search on crop_id/status/state)
   → radius: bounding box in SQL then haversine refinement (SQLite);
             ST_DWithin on the PostGIS geography column (PostgreSQL)
   → Page[ProduceListingOut] {items, meta{page,per_page,total,pages,has_next,has_prev}, filters}
```

---

## 4. Multi-agent design (LangGraph)

Full agent-by-agent detail lives in [AI_AGENTS.md](AI_AGENTS.md); this section
covers the structural decisions.

### 4.1 Why LangGraph

The alternative was a single "do everything" prompt. That fails here for three
reasons: (1) the work is a *pipeline* (parse → match → price → check → propose),
not a one-shot answer; (2) each step needs different tools and different
authority; (3) a run must survive a human taking 40 minutes to approve an order.
LangGraph gives an explicit graph, a serialisable state object and a checkpoint
store — which is exactly the "resumable, auditable pipeline" shape required.

### 4.2 State and checkpoint model

* One `AiTask` row per request: `task_id` (business id `AIT-…`), `intent`,
  `channel`, `status`, `request`, `plan`, `result`, `checkpoint`, token and cost
  counters, `approval_required`/`approval_id`, timings.
* One `AgentExecution` row per graph node execution: `agent_name`, `step_index`,
  `status`, `input`, `output`, `tool_calls`, `duration_ms`, `retries`,
  `tokens_in/out`, `cost_usd`, `error`.
* One `ToolInvocation` row per tool call: `tool_name`, `arguments`, `result`,
  `status`, `duration_ms`, `error`.
* One `HumanApproval` row per gate: `kind`, `title`, `summary`,
  `proposed_action`, `alternatives`, `required_roles`, `status`,
  `decided_by/at`, `decision_note`, `modifications`, `expires_at`.
* Checkpoint backend is configurable: `AGENT_CHECKPOINT_BACKEND=db` (default,
  survives restarts, stored on the task) or `memory` (tests/fast local runs).
* Pause/resume/cancel/retry are API operations on the task, so a long human wait
  costs no worker slot.

### 4.3 Graph shape (implemented)

`backend/app/ai/orchestration/graph.py::build_graph()`; `graph_topology()` is the
machine-readable version of this diagram.

```
request ──► detect_intent ──► planner ──► supervisor ◄──────────────────────┐
                                             │ conditional                  │
                     ┌────────┬──────────┬───┴──────┬──────────┬───────────┐│
                     ▼        ▼          ▼          ▼          ▼           ▼│
                  supply   demand  market_intel. matching  logistics  quality / negotiation / risk
                     └────────┴──────────┴──────────┴──────────┴───────────┘
                                             │ plan exhausted
                     ┌───────────────────────┴────────────────────────┐
                     ▼ approval required                               ▼ not required / nothing to commit
              approval_prepare ──► await_approval ──► apply_decision ──► finalize ──► END
                     └───────────────────────────────────────────────► finalize ──► END
```

* `ORCHESTRATION_NODES = (detect_intent, planner, supervisor,
  approval_prepare, await_approval, apply_decision, finalize)`.
* `await_approval` is the LangGraph `interrupt` point: the request returns, the
  task sits in `awaiting_approval`, and a decision resumes the run.
* Eight agents: `supply`, `demand`, `market_intelligence`, `matching`,
  `logistics`, `quality`, `negotiation`, `risk`. Only `new_listing` and
  `match_request` plans carry an approval.
* Full roster, tools and limits: [AI_AGENTS.md](AI_AGENTS.md).

### 4.4 Provider abstraction

`LLM_PROVIDER` selects `heuristic | openai | anthropic | openai_compatible`;
`VISION_PROVIDER` selects `heuristic | openai`. With `heuristic` (the default)
there is **no network call** and every output is deterministic, which makes
tests reproducible; the runtime label is `deterministic_fallback`
(`GET /api/v1/meta`). Agent text is always advisory: binding actions require an
approval decision.

---

## 5. Data flow and ownership

```
Pydantic schemas (app/schemas/*)  ← request validation, response shaping
        │
Routers (app/api/v1/routers/*)    ← HTTP, auth dependencies, pagination, status codes
        │
Services (app/services/*)         ← business rules, transactions, side effects
        │
Models (app/models.py)            ← 47 tables, one contract for API/agents/tests
```

Rules that keep this honest:

1. **Authorization is server-side.** `require_permissions()`/`require_roles()` on
   the route plus ownership checks in the service. The frontend never decides.
2. **One commit per logical operation.** Reservation + order + audit + notify
   are committed together; never inside a loop.
3. **Audit before commit** so an aborted transaction leaves no false history.
4. **No placeholder values.** Every metric is computed from a query, and every
   external fallback is labelled (`is_demo`, `source`, `provider="heuristic"`,
   `"simulated"`).
5. **Money as `Numeric(14, 2)` floats in NGN**, quantity as `Numeric(14, 3)` kg.

---

## 6. Infrastructure usage

### 6.1 PostgreSQL + PostGIS (`migrations/versions/*_postgis_geography.py`)

* SQLite is the default so the platform boots with zero services.
* On PostgreSQL the PostGIS migration enables `postgis` and adds
  `geom geometry(Point,4326)` + GiST indexes to `farms`, `produce_listings`,
  `demand_requests`, `storage_providers`, `deliveries` (plus `geom_pickup` on
  `deliveries`), backfilled from the latitude/longitude columns.
* Application code keeps computing with haversine so both engines agree; the
  GiST index is what makes `ST_DWithin` radius search fast at scale.
* Migration is a no-op on non-PostgreSQL dialects.

### 6.2 Redis (`REDIS_URL`, optional)

**Today (implemented):** `core/ratelimit.py` documents Redis-backed counters and
falls back to an in-process sliding window; the dependency `redis==5.2.1` is
pinned. **Planned:** Redis as the shared counter/queue backend when more than one
API worker runs. Without it, rate limits are per-process — correct for the
single-worker demo topology, approximate behind a multi-worker deployment.

### 6.3 Celery (`CELERY_BROKER_URL`, optional)

`JOBS_EAGER=true` (default) means jobs run inline in the API process; a `JobRun`
table records `task_name`, `queue`, `status`, `payload`, `result`, `error`,
`retries`, timings. When a broker is configured the same job functions run on the
worker service (`celery -A … worker`), and `JOBS_EAGER=false` stops inline
execution. `runtime_mode["queue"]` reports `celery` or `in_process`, so the API
never claims a queue it does not have.

### 6.4 S3 / object storage (`STORAGE_BACKEND`)

* `local`: files under `UPLOAD_DIR` (default `backend/uploads`), served at
  `/uploads/...`, URL shape `/uploads/<subdir>/<file>`.
* `s3`: `boto3.put_object` to `S3_BUCKET` (supports `S3_ENDPOINT_URL` for
  MinIO/R2/Spaces); public URL from `S3_PUBLIC_BASE_URL` or the AWS hostname.
* **Fail-safe:** if the S3 call raises, `save_image()` logs and writes locally
  instead of losing the upload. Validation (MIME allow-list, non-empty,
  ≤ `MAX_UPLOAD_BYTES`) happens before either path.

---

## 7. Offline, mobile and low-bandwidth

* **Server is the source of truth;** clients are caches. Every list endpoint is
  paginated (`per_page ≤ 100`) so a 2G client can pull one page.
* `users.preferences.low_data_mode` exists for a reduced-payload UI mode.
* Images are optional on listings; `primary_photo_url` may be null and quality
  assessment accepts either an upload or an `image_url`.
* WhatsApp/voice is a first-class channel precisely because it needs no
  smartphone app: a farmer can create a listing with a voice note.
* The webhook path dedupes on the provider message id, so a flaky mobile network
  that retries delivery cannot create duplicate conversations.
* **Mobile client:** the React Native/Expo app lives in `mobile/` and is
  typechecked in CI (`npx tsc --noEmit`). It is a thin client over the same
  `/api/v1` contract — no business rules are duplicated there. Status:
  [ROADMAP.md](ROADMAP.md).

---

## 8. Failure modes and fallbacks

| Failure | Behaviour | Where |
|---|---|---|
| Database down | `/health` returns `503` with `database: "unreachable"`; `/ready` returns `ready:false` | `main.py` |
| No LLM credential / provider down | Deterministic heuristic path; `runtime_mode.llm = "deterministic_fallback"`; agent output labelled | `app/ai`, `config.runtime_mode` |
| No vision credential | Labelled visual heuristic grade; `method` records which was used | `quality_assessments.method` |
| No payment credentials | `PAYMENT_PROVIDER=demo` → hosted demo URL + labelled simulator endpoint | `payments` router |
| Payment webhook duplicated | `payment_events.event_id` unique → second delivery is a no-op | `models.PaymentEvent` |
| Payment webhook unsigned | `signature_valid=false` recorded; state change rejected | `payments` router |
| WhatsApp not configured / dry-run | Message logged, `status="simulated"`, `provider="cloud_api"` | `services/messaging.py` |
| SMS/email/push unconfigured | Console adapter → `status="simulated"`, never an exception | `services/messaging.py` |
| S3 upload fails | Falls back to local disk, logs a warning | `services/storage.py` |
| Maps provider absent | Internal haversine × 1.28 road factor, basis stated in the response | `services/geo.py` |
| Market price stale | Row carries `stale`/`observed_at`; recommendation states its provenance | market router |
| Redis absent | In-process rate limiter (single-worker semantics) | `core/ratelimit.py` |
| Celery absent | `JOBS_EAGER` inline execution, `JobRun` still recorded | config + jobs |
| Agent step fails | `AGENT_MAX_RETRIES` retries, `AgentExecution.error` recorded, task → `failed` with trace | `ai_tasks`/`agent_executions` |
| Human never decides | Approval `expires_at`; task stays `awaiting_approval` (no silent auto-commit) | `human_approvals` |
| Reservation race | Conditional UPDATE + `rowcount` check → `409 ConflictError` | orders service |
| Duplicate order submit | `orders.idempotency_key` unique → same order returned | `models.Order` |
| Listing expires mid-deal | Matching adds `listing expired` blocker; order creation re-validates | matching + orders |

The rule behind the table: **degrade to a labelled fallback, never to a silent
lie.** `GET /api/v1/meta` is the single place that reports which mode is active.

---

## 9. Scaling notes

| Dimension | Today | Next step |
|---|---|---|
| API workers | Single uvicorn process | Multiple workers behind the reverse proxy **with Redis** for shared rate limits; WebSocket needs sticky sessions or a Redis pub/sub bridge |
| Radius queries | Bounding box + haversine in Python/SQL | `ST_DWithin` on the PostGIS `geom` columns (index already migrated) |
| Matching | Candidate cap 40 per side, scored in Python | Pre-filter by crop/state/date in SQL, batch score, cache weights |
| Listings search | Indexed `(crop_id, status, state)` | Full-text (`q`) via `tsvector` or Meilisearch; cursor pagination for deep pages |
| Images | App disk or S3 | CDN in front of S3; thumbnail generation on upload |
| Long jobs (forecast training, alert scans) | Inline (`JOBS_EAGER`) | Celery + Redis, one queue per job class, `JobRun` as the ledger |
| Agent cost | Token/cost per `AgentExecution` | Budget per task, model routing (small model for parsing), caching of identical prompts |
| DB size | Single Postgres | Read replica for analytics/impact; partition `audit_logs`, `market_price_observations`, `agent_executions` by month |

---

## 10. Architecture decision records (condensed)

**ADR-1 — SQLite for development, PostgreSQL+PostGIS for production.**
*Context:* the demo must run with no services; the real system needs geography
queries. *Decision:* one SQLAlchemy model set, dialect-agnostic services,
`create_all` for dev and Alembic for production. *Consequence:* distance maths is
computed in the application (haversine) so both engines return identical numbers;
PostGIS is an optional accelerator, not a correctness dependency.

**ADR-2 — Weighted additive scoring instead of a learned ranker.**
*Context:* no historical deal data on day one; farmers must trust the
recommendation. *Decision:* seven named components with published weights, hard
blockers, and a stored per-match breakdown plus a plain-English explanation.
*Consequence:* fully explainable and testable; a learned model can later replace
the weights without changing the API shape.

**ADR-3 — Human-in-the-loop for anything binding.**
*Context:* LLMs hallucinate; orders move money. *Decision:* agents propose,
`HumanApproval` gates `order_creation`, `binding_offer` and `price_change`;
the approval decision (including `modify`) is what drives the commit node.
*Consequence:* automation cannot spend money unobserved; the cost is one human
click per binding action, which the demo shows is deliberate.

**ADR-4 — Explicit provider abstraction with labelled fallbacks.**
*Context:* hackathon environments have no Meta/Paystack/OpenAI credentials, but
the demo must not lie. *Decision:* every integration is optional, degrading to a
deterministic path that reports `simulated`/`heuristic`/`sandbox_demo`; the
aggregate is exposed at `/api/v1/meta`. *Consequence:* the same code runs in
demo and production; demos are honest.

**ADR-5 — Demo payments go through the real webhook handler.**
*Context:* a mocked payment proves nothing about the webhook verification path.
*Decision:* `POST /payments/demo/{reference}/pay` posts a correctly signed event
into `/payments/webhook/demo`, sharing the idempotency and verification code.
*Consequence:* one code path to test; the demo is clearly labelled as a
simulator but exercises production logic.

**ADR-6 — Unit conversion as configuration, not code.**
*Context:* "a crate of tomatoes" is not universal. *Decision:* `units` and
`crop_units` tables with stated source notes; `qty_kg` is denormalised onto every
listing/demand/order row so historical prices stay reproducible even if a factor
is later corrected. *Consequence:* honest price comparison, at the cost of
keeping the denormalised kg column in sync on write.

**ADR-7 — Idempotency and atomic reservation in the database.**
*Context:* duplicate webhooks, retried mobile requests and two buyers racing for
the same stock are normal, not exceptional. *Decision:* unique
`payment_events.event_id`, unique `orders.idempotency_key`, and reservation via
conditional `UPDATE … WHERE quantity_reserved + qty <= quantity` with a
`rowcount` check. *Consequence:* correctness under concurrency without
application-level locks.

**ADR-8 — Server-side authorization driven by a permission catalogue.**
*Context:* roles overlap (a cooperative manager is both seller and buyer).
*Decision:* `PERMISSIONS` + `ROLE_PERMISSIONS` in `app/constants.py`, extended at
runtime by `role_permissions` rows, enforced by `require_permissions()`.
*Consequence:* one place to audit authority; administrators can grant without a
deploy.

**ADR-9 — Everything observable is a row.**
*Context:* "the AI did something" is not a debuggable statement. *Decision:*
`ai_tasks`, `agent_executions`, `tool_invocations`, `human_approvals`,
`audit_logs`, `job_runs` and `payment_events` record every step with timing,
tokens, cost and error. *Consequence:* the command centre is a query, not a log
scrape; the cost of observability is write volume, which is why those tables are
partition candidates.
