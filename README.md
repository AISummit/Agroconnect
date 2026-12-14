# AGROCONNECT AI

> **Reducing food waste. Connecting farmers. Feeding communities.**

An AI-powered agricultural supply-chain coordination platform for Kwara State,
Nigeria. AGROCONNECT AI links smallholder farmers, cooperatives, wholesalers,
retailers, restaurants, transporters and cold-store operators in one system:
produce listings are matched to buyer demand, orders move through an explicit
state machine, payments and deliveries are tracked, and a LangGraph multi-agent
system does the analysis — with humans approving anything that commits money or
stock.

* **Backend** — FastAPI + SQLAlchemy 2.0 (Python 3.12), SQLite locally,
  PostgreSQL/PostGIS in production.
* **Frontend** — Next.js 15 (App Router) + React 19 + Tailwind CSS 4,
  TypeScript strict.
* **AI** — LangGraph orchestration over 47 SQLAlchemy tables of real platform
  data, with a deterministic heuristic fallback when no LLM credential exists.

---

## Table of contents

1. [The problem](#the-problem)
2. [What AGROCONNECT AI does](#what-agroconnect-ai-does)
3. [Architecture at a glance](#architecture-at-a-glance)
4. [Feature matrix by role](#feature-matrix-by-role)
5. [Quick start](#quick-start)
6. [Demo accounts](#demo-accounts)
7. [Demo scenario](#demo-scenario)
8. [Tests](#tests)
9. [Project structure](#project-structure)
10. [Configuration](#configuration)
11. [Documentation](#documentation)
12. [Known limitations](#known-limitations)
13. [License](#license)

---

## The problem

Kwara State produces tomatoes, pepper, onion, okra, maize, cassava, yam and
more. The failure mode is not low yield, it is **coordination**:

* A farmer with 200 crates of Grade-A tomatoes has 48 hours before the crop
  spoils, no reliable buyer list, and no idea what the Mandate Market price will
  be tomorrow.
* A wholesaler needs 100 crates at a Grade-B minimum and cannot see who has it.
* Transport is priced by phone calls and guesswork, and cold storage is
  invisible until it is too late.
* Nobody records *why* a deal was struck, so nobody can improve the next one.

The result is predictable: produce rots in farm gates while buyers pay retail
mark-ups in Ilorin.

## What AGROCONNECT AI does

| Capability | How it works |
|---|---|
| **Structured supply & demand** | Farmers list quantity, unit, grade, harvest date, geo and price. Buyers publish demand requests with minimum grade, ceiling price and a `required_by` date. Listing and demand references are human-readable (`LST-…`, `DMD-…`). |
| **Explainable matching** | A weighted additive score (crop 0.28, quantity 0.22, distance 0.18, price 0.12, quality 0.08, timing 0.07, reliability 0.05) with hard blockers. Every match stores its per-component breakdown, distance basis and human sentence — never a bare number. |
| **Unit normalisation** | Nigerian trade units (crate, basket, 50 kg / 100 kg bag, tuber, bunch) are converted to kg through configurable `units` / `crop_units` rows, so a crate-vs-kg price can always be recomputed. |
| **Market intelligence** | Price observations carry `source`, `observed_at`, `confidence`, `is_demo` and a staleness flag. Seeded demo prices are labelled; nothing is invented at request time. |
| **Quotes & orders** | Quote → counter-quote → accept, then an order with a validated status machine (`ORDER_TRANSITIONS`), atomic inventory reservation, a 1.5% platform fee and idempotent creation. |
| **Payments** | Pluggable provider (`demo` / Paystack / Flutterwave), server-side verification, HMAC-verified and idempotent webhooks, refunds. |
| **Logistics & delivery** | Transporter/vehicle registry, declared availability windows, a documented cost model, consolidation feasibility, assignment, tracking events and proof of delivery. |
| **Food-loss prevention** | Perishability-ranked risk list with remaining usable hours, urgency class, storage and buyer recommendations; rescue is only counted after delivery is confirmed. |
| **Multi-agent AI** | LangGraph agents with a persisted checkpoint per task, per-agent execution rows, tool invocation rows, token/cost accounting, and human approval gates for order creation, binding offers and price changes. |
| **Multi-channel** | WhatsApp Cloud API webhook with signature verification + message dedupe, voice-note transcription, SMS (Termii/Twilio), SMTP email, FCM push, in-app notifications and an authenticated WebSocket fan-out. |
| **Analytics that state their method** | Every impact metric carries `value`, `unit`, `calculation`, `source`, `period` and `is_estimate`. |

## Architecture at a glance

```
                   ┌──────────────────────────┐        ┌────────────────────────┐
   Farmer (web) ──►│  Next.js 15 frontend     │◄──────►│  FastAPI backend       │
   Buyer (web)  ──►│  React 19 / Tailwind 4   │  REST  │  /api/v1 (versioned)   │
   Staff (web)  ──►│  :3000                   │   +WS  │  :8000                 │
                   └──────────────────────────┘        └───────────┬────────────┘
   WhatsApp / voice ─────────────────────────────────────────────► │
                                                                   │
        ┌──────────────────────────────────────────────────────────┼───────────────┐
        │                                                          │               │
        ▼                                                          ▼               ▼
┌──────────────────┐   ┌──────────────────────┐   ┌────────────────────┐   ┌──────────────┐
│ LangGraph agents │   │ Services layer       │   │ SQLAlchemy 2.0     │   │ Integrations │
│ (app/ai)         │──►│ matching, units,     │──►│ SQLite (dev) or    │   │ WhatsApp,    │
│ state + checkpoints,│ geo, audit, storage, │   │ PostgreSQL+PostGIS │   │ Paystack,    │
│ approvals, tokens │   │ notifications, ids,  │   │ (prod) 47 tables   │   │ Flutterwave, │
│                   │   │ realtime             │   │                    │   │ SMS/email/FCM│
└──────────────────┘   └──────────────────────┘   └────────────────────┘   └──────────────┘
                                                              ▲
                              ┌───────────────────────────────┴──────────────┐
                              │ Optional infrastructure                      │
                              │ Redis (counters/queues) · Celery worker      │
                              │ S3-compatible object storage · FCM · Sentry  │
                              └──────────────────────────────────────────────┘
```

Request flow for the headline journey
(**listing → match → approval → order → payment → delivery**) is documented
step by step in [ARCHITECTURE.md](ARCHITECTURE.md#3-request-flows).

## Feature matrix by role

Roles are defined in `backend/app/constants.py` (`ALL_ROLES`,
`ROLE_PERMISSIONS`); the permission matrix is served at `GET /api/v1/auth/permissions`
and enforced server-side by `require_permissions()` / `require_roles()`.

| Capability | Farmer | Cooperative manager | Buyer (wholesaler / retailer / restaurant / buyer) | Transporter | Storage provider | Support officer | Admin |
|---|---|---|---|---|---|---|---|
| Create / edit own listings | ✅ | ✅ | — | — | — | — | ✅ |
| Moderate listings | — | ✅ | — | — | — | ✅ | ✅ |
| Publish demand requests | — | ✅ | ✅ | — | — | — | ✅ |
| Run / accept matches | ✅ (approve) | ✅ | ✅ | — | — | read | ✅ |
| Send & counter quotes | ✅ | ✅ | ✅ | — | — | — | ✅ |
| Create & advance orders | ✅ | ✅ | ✅ | — | — | read all | ✅ |
| Initiate payment | ✅ | ✅ | ✅ | — | — | verify | ✅ |
| Manage vehicles / availability | — | — | — | ✅ | — | read | ✅ |
| Assign transport | — | — | — | — | — | — | ✅ |
| Storage capacity | — | — | — | — | ✅ | read | ✅ |
| Delivery tracking & proof | — | — | confirm receipt | ✅ | — | read | ✅ |
| Market prices (write) | read | read | read | read | read | read | ✅ |
| AI tasks / approvals | ✅ | ✅ | ✅ | — | — | approve + observe | ✅ |
| Risk alerts | — | — | — | — | — | ✅ | ✅ |
| Verification, users, config, audit | — | — | — | — | — | partial | ✅ |
| Impact analytics | — | ✅ | — | — | — | ✅ | ✅ |

Note: a farmer also holds `order:create`, `order:update`, `order:update` and
`payment:initiate` because a farmer can sell directly; see
`ROLE_PERMISSIONS[ROLE_FARMER]` for the authoritative list.

## Quick start

### Prerequisites

* Python **3.12**
* Node.js **20+** and npm
* (optional) Docker + Docker Compose for the production-shaped stack

### 1. Backend (SQLite — no external services)

```bash
cd agroconnect-ai                      # repository root
python3 -m venv .venv                  # skip if .venv already exists
.venv/bin/pip install -r backend/requirements.txt

cp .env.example .env                   # optional; defaults already work

cd backend
../.venv/bin/python -m app.seed        # create tables + demo data, print accounts
../.venv/bin/uvicorn app.main:app --reload --port 8000
```

* API: <http://localhost:8000/api/v1>
* OpenAPI/Swagger: <http://localhost:8000/docs>
* Health: <http://localhost:8000/health>
* Provider modes: <http://localhost:8000/api/v1/meta>

`DEMO_MODE=true` (default) seeds the demo dataset on startup when the `users`
table is empty, so `python -m app.seed` is only needed to seed without booting
the server.

### 2. Frontend

```bash
cd frontend
npm install
npm run dev            # http://localhost:3000
```

### 3. Docker Compose (production-shaped)

```bash
cp .env.example .env   # set ENVIRONMENT=production and a real JWT_SECRET
docker compose up --build
docker compose exec backend alembic upgrade head   # if you skip auto-create
```

See [DEPLOYMENT.md](DEPLOYMENT.md) for the service list, healthchecks, TLS and
backup notes. Docker is **not** available in the reference development
container, so the compose file is validated syntactically (YAML parse) rather
than exercised — see [TESTING.md](TESTING.md#7-what-is-not-covered).

### One-liners

```bash
make install        # create .venv, install backend + frontend deps
make dev-backend    # uvicorn --reload on :8000
make dev-frontend   # next dev on :3000
make seed           # create tables + demo data
make test           # backend pytest
make demo           # run the scripted demo journey (see below)
make docker-up      # docker compose up --build
```

## Demo accounts

Every seeded account uses the password **`Demo1234!`** (`app/seed.py` →
`DEMO_PASSWORD`). Login accepts an email *or* phone number as `identifier`.

| Key | Email | Role | Seeded context |
|---|---|---|---|
| `admin` | `admin@agroconnect.ng` | admin | Zainab Bello, verifies accounts |
| `support` | `support@agroconnect.ng` | support_officer | Femi Adeyemi, moderation/risk/disputes |
| `farmer_amina` | `amina.farmer@agroconnect.ng` | farmer | 200 crates Grade-A tomato listing `LST-DEMO200` (48 h to expiry), pepper `LST-DEMOPE1` |
| `farmer_tunde` | `tunde.farmer@agroconnect.ng` | farmer | maize `LST-DEMOMA1`, onion `LST-DEMOON1` |
| `cooperative` | `manager@ilorin-coop.ng` | cooperative_manager | Ilorin Farmers Cooperative Union (48 members) |
| `buyer_a` | `buyer.a@agroconnect.ng` | wholesaler | Grace Fresh Produce, demand `DMD-DEMOA100` (100 crates, ceiling ₦19,000) |
| `buyer_b` | `buyer.b@agroconnect.ng` | retailer | Kwame Foods & Restaurant, demand `DMD-DEMOB100` (100 crates, ceiling ₦18,500) |
| `transporter` | `musa.transport@agroconnect.ng` | transporter | Musa Haulage, reefer truck `KWG-482-XA` (8,000 kg) |
| `storage` | `coldstore@agroconnect.ng` | storage_provider | Ilorin Cold Chain Hub (2–8 °C, 45,000 kg) |

Seeded market prices are demo observations from *Ilorin Mandate Market*,
*Offa Market* and *Omu-Aran Market*, each with `is_demo: true` and an
`observed_at` timestamp (6–40 hours old). The database also contains reference
crops, units and `platform_config` rows (fee rate, matching weights, logistics
rates, approval policy).

## Demo scenario

The hackathon journey, executable either by hand with `curl` or with the
scripted helper:

```bash
make demo                 # scripts/demo.sh — needs the API running on :8000
```

What it does (and what to narrate):

1. **Farmer lists** — Amina has 200 crates of tomatoes expiring in 48 h
   (`LST-DEMO200`). The food-loss view ranks it as urgent because the
   perishability window is closing.
2. **AI matches** — run matching for the listing; two wholesaler demands come
   back ranked with a full breakdown. Amina is told *why* buyer A beats buyer B
   (closer delivery point, higher ceiling price).
3. **Human approval** — creating an order from a match is an approval-gated
   agent action; the approval appears in `GET /ai/approvals` and is decided by
   `POST /ai/approvals/{id}/decision`.
4. **Order** — the order is created with an atomic reservation of 100 crates,
   a 1.5% platform fee, and an `idempotency_key` so a retry cannot double-book.
5. **Payment** — `POST /payments/initiate` returns an authorization URL. In demo
   mode `POST /payments/demo/{reference}/pay` simulates the provider callback
   through the *same* signature-verified webhook path, so the labelled demo
   exercises production code.
6. **Delivery** — logistics estimate → transporter assignment → tracking events
   → buyer confirmation, which is the only thing that flips impact/rescue
   metrics from "estimated" to "verified".

Expected artefact at the end: one `paid` order, one delivery with proof,
notifications on every channel the user enabled, an audit trail, and an updated
food-loss dashboard.

## Tests

```bash
# Backend (from agroconnect-ai/backend)
../.venv/bin/python -m pytest -q
../.venv/bin/python -m pytest --cov=app --cov-report=term-missing

# Frontend (from agroconnect-ai/frontend)
npm run lint
npm run build

# Mobile (TypeScript typecheck, when mobile/ exists)
cd mobile && npm install && npx tsc --noEmit
```

`tests/conftest.py` binds the app to a throwaway SQLite file, sets
`ENVIRONMENT=test`, disables rate limiting and reseeds the demo dataset for every
test, so suites are deterministic and order-independent. Coverage details and
known gaps: [TESTING.md](TESTING.md).

## Project structure

```
agroconnect-ai/
├── README.md                  ← you are here
├── ARCHITECTURE.md            components, flows, agent design, decisions
├── DATABASE.md                tables, relationships, conventions, migrations
├── API.md                     auth, envelope, endpoint table, curl examples
├── AI_AGENTS.md               agents, graph, approvals, observability
├── SECURITY.md                hashing, tokens, RBAC, webhooks, NDPA notes
├── DEPLOYMENT.md              local, compose, migrations, TLS, backups
├── TESTING.md                 how to run and what is covered
├── INTEGRATIONS.md            WhatsApp, payments, SMS, email, push, S3, maps
├── ROADMAP.md                 implemented vs deferred
├── docker-compose.yml         postgres+postgis, redis, backend, worker, frontend
├── Makefile                   install / dev / test / migrate / seed / docker
├── .env.example               every backend setting
├── .github/workflows/ci.yml   python + node + mobile + docker jobs
├── scripts/                   dev.sh, test.sh, seed.sh, demo.sh
├── backend/
│   ├── app/
│   │   ├── main.py            app factory, health, metrics, WebSocket
│   │   ├── constants.py       roles, permissions, statuses, transitions
│   │   ├── models.py          47 SQLAlchemy tables
│   │   ├── seed.py            deterministic demo dataset
│   │   ├── ai/                LangGraph agents, tools, checkpoints
│   │   ├── api/v1/routers/    one router per domain (27 modules)
│   │   ├── core/              config, db, security, deps, errors, pagination,
│   │   │                      ratelimit, logging
│   │   ├── integrations/      provider clients
│   │   ├── schemas/           Pydantic request/response models
│   │   └── services/          matching, units, geo, audit, ids, storage,
│   │                          notifications, messaging, realtime
│   ├── migrations/            Alembic (initial schema + PostGIS geography)
│   ├── tests/                 pytest suite (conftest seeds a fresh DB)
│   └── requirements.txt       pinned runtime + test dependencies
├── frontend/                  Next.js 15 App Router (TypeScript, Tailwind 4)
├── mobile/                    React Native / Expo client (see ROADMAP.md)
└── docs/BUILD_CONTRACT.md     integration contract shared by module owners
```

## Configuration

All configuration is environment-driven and validated by Pydantic Settings
(`backend/app/core/config.py`). Copy
[`.env.example`](.env.example); it documents every variable. The essentials:

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | SQLite `backend/agroconnect.db` | Use `postgresql+psycopg2://…` in production |
| `JWT_SECRET` | dev-only value | **Must** be set in any shared environment |
| `DEMO_MODE` | `true` | Seeds demo data; demo-only endpoints available |
| `PAYMENT_PROVIDER` | `demo` | `paystack` / `flutterwave` for real money |
| `LLM_PROVIDER` | `heuristic` | `openai` / `anthropic` / `openai_compatible` to use an LLM |
| `WHATSAPP_DRY_RUN` | `true` | Logs instead of calling Meta |
| `STORAGE_BACKEND` | `local` | `s3` for object storage |
| `RATE_LIMIT_PER_MINUTE` | `240` | Auth endpoints use `RATE_LIMIT_AUTH_PER_MINUTE` (30) |

`GET /api/v1/meta` reports which providers are live versus labelled fallback
(`settings.runtime_mode`), so a demo never silently pretends to be production.

## Documentation

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, request flows, agent design, data flow, scaling, failure modes, ADRs |
| [DATABASE.md](DATABASE.md) | All tables grouped by domain, keys, indexes, money/unit conventions, migrations |
| [API.md](API.md) | Auth flow, error envelope, pagination, versioning, endpoint reference with curl |
| [AI_AGENTS.md](AI_AGENTS.md) | Agent responsibilities, graph nodes/edges, approvals, observability, limits |
| [SECURITY.md](SECURITY.md) | Hashing, JWT rotation, RBAC, rate limits, uploads, webhooks, NDPA notes |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Local, Docker Compose, migrations, seed, health, TLS, backups, CI |
| [TESTING.md](TESTING.md) | Test commands, coverage, E2E scenarios, uncovered areas |
| [INTEGRATIONS.md](INTEGRATIONS.md) | Every external provider: env, contract, verification, fallback |
| [ROADMAP.md](ROADMAP.md) | Implemented today, deferred deliberately, next steps |

## Known limitations

* **Demo data is demo data.** Seeded prices and listings are `is_demo: true`.
  They are reference observations, not a live market feed.
* **Units are configuration.** Crate/basket/tuber weights are platform defaults
  with documented source notes; they vary by market in reality.
* **Distances are estimates.** Internal maps mode uses haversine × a documented
  1.28 road factor. No provider means no live traffic or routing.
* **LLM output is advice.** With `LLM_PROVIDER=heuristic` the system is fully
  deterministic; with an LLM configured, agent text is advisory and anything
  binding passes through a human approval gate.
* **Quality grading from a photo is a visual estimate,** not a certified
  inspection (see [AI_AGENTS.md](AI_AGENTS.md#82-quality)).
* **Risk scores are signals, never accusations.** They surface patterns for a
  human reviewer.
* **Single-worker assumptions.** The rate limiter is process-local unless
  `REDIS_URL` is configured; jobs run in-process unless a Celery broker is set.
* **Frontend and mobile are thin.** The frontend is a Next.js 15 App Router
  scaffold; screens are being built. See [ROADMAP.md](ROADMAP.md) for status.

## License

Proprietary — © 2026 AGROCONNECT AI. Built for the Kwara State agricultural
supply-chain challenge. The FastAPI/OpenAPI metadata declares
`license_info = {"name": "Proprietary"}`. No open-source licence is granted;
third-party dependencies keep their own licences (see
`backend/requirements.txt` and `frontend/package.json`).
