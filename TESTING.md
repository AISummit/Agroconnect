# TESTING

How the project is tested, what each layer covers, and — explicitly — what is
**not** covered. Counts and file lists change as module owners land work; the
commands and fixtures are stable.

---

## 1. Quick reference

```bash
# everything (backend + frontend + mobile typecheck)
scripts/test.sh

# backend only
cd backend && ../.venv/bin/python -m pytest -q

# backend with coverage
cd backend && ../.venv/bin/python -m pytest -q --cov=app --cov-report=term-missing

# one file / one test
cd backend && ../.venv/bin/python -m pytest -q tests/test_auth.py
cd backend && ../.venv/bin/python -m pytest -q tests/test_auth.py::test_login_returns_tokens

# frontend
cd frontend && npm run lint && npm run build

# mobile (when mobile/ exists)
cd mobile && npm install && npx tsc --noEmit

# the demo journey (API must be running)
scripts/demo.sh
```

`make test`, `make coverage`, `make lint`, `make typecheck-mobile` wrap the same
commands.

---

## 2. Backend tests (pytest)

### 2.1 Configuration

`backend/tests/conftest.py` configures the environment **before** importing the
app, so the settings cache and the SQLAlchemy engine bind to a throwaway
database:

| Variable | Test value |
|---|---|
| `DATABASE_URL` | `sqlite:///<tmpdir>/test.db` (fresh temp dir per run) |
| `ENVIRONMENT` | `test` |
| `DEMO_MODE` | `true` |
| `DEMO_RESET_ON_START` | `false` |
| `JWT_SECRET` | `test-secret-do-not-use-in-production` |
| `RATE_LIMIT_PER_MINUTE` / `RATE_LIMIT_AUTH_PER_MINUTE` | `100000` (limits off) |
| `UPLOAD_DIR` | `<tmpdir>/uploads` |
| `LLM_PROVIDER` | `heuristic` (no network) |
| `PAYMENT_PROVIDER` | `demo` |
| `WHATSAPP_DRY_RUN` | `true` |
| `LOG_LEVEL` | `WARNING` |

### 2.2 Fixtures

| Fixture | Provides |
|---|---|
| `client` (session) | `TestClient(app)` with the lifespan running (tables created, demo data seeded) |
| `fresh_db` (**autouse**) | drops and recreates all tables and re-seeds before **every** test — order-independent, no cross-test bleed |
| `db` | a `SessionLocal()` for direct assertions/queries |
| `token_factory` | `token_factory("farmer_amina")` → cached access token via `POST /auth/login` |
| `auth` | `auth("farmer_amina")` → `{"Authorization": "Bearer …"}` header dict |
| `accounts` | `{key: User}` for every seeded account (by email) |

Account keys are the `DEMO_ACCOUNTS` keys: `admin`, `support`, `farmer_amina`,
`farmer_tunde`, `cooperative`, `buyer_a`, `buyer_b`, `transporter`, `storage`.

### 2.3 Test files

| File | Focus |
|---|---|
| `test_auth.py` | Registration, login by email/phone, refresh rotation + reuse rejection, logout/session revocation, OTP, password reset, MFA, permissions |
| `test_users.py` | Profile read/update, avatar, password change, preferences, public profile access rules |
| `test_farmers.py`, `test_farmers_listings.py` | Farmer/cooperative profiles, farms, planting records, verification, analytics; listing ownership |
| `test_crops.py` | Crop catalogue, unit list/creation, unit conversion endpoint |
| `test_listings.py` | Create/edit/submit/moderate listings, images, search filters, duplicates, voice intake |
| `test_buyers.py` | Buyer profiles and verification |
| `test_demand.py` | Demand CRUD, close, recurring templates, summary aggregation |
| `test_matching.py` | `POST /matches/run` scoring, blockers, persisted breakdown, weights endpoint, accept/reject |
| `test_quotes.py` | Quote lifecycle, counter chain via `parent_quote_id`, history |
| `test_orders.py`, `test_orders_payments.py` | Order creation, atomic reservation, transitions, timeline, invoice, stats; order→payment integration |
| `test_payments.py` | Initiate/verify, demo simulator through the verified webhook, idempotent redelivery, refunds |
| `test_market.py` | Price observations, trend, compare, recommendation provenance, staleness |
| `test_logistics.py`, `test_storage.py`, `test_deliveries.py` | Transport estimates, availability, assignment, consolidation; storage capacity; tracking/proof/confirm |
| `test_disputes.py` | Raise/review/resolve disputes |
| `test_notifications.py` | In-app list/unread/read-all, preferences, test dispatch |
| `test_conversations.py`, `test_whatsapp.py` | Conversation state, handover; webhook signature, dedupe, dry-run simulate, outbound send |
| `test_agents.py` | AI orchestration: task creation, trace, approvals, pause/resume/cancel/retry (heuristic provider) |
| `test_forecasting.py`, `test_foodloss.py`, `test_quality.py`, `test_risk.py` | Forecast runs, urgency ranking, quality assessment (`method` labelling), risk alerts |
| `test_admin.py`, `test_analytics.py` | Admin user/verification/moderation/config/audit surfaces; impact metrics with `calculation`/`source` |

Run the whole suite for the current pass/fail state:

```bash
cd backend && ../.venv/bin/python -m pytest -q
cd backend && ../.venv/bin/python -m pytest -q --maxfail=1 -x   # stop at first failure
```

### 2.4 Conventions every suite should follow

1. Assert on **persisted state**, not only the response body (`db` fixture), so a
   handler cannot pass by returning a plausible dict.
2. Cover the **negative** path: 401 without a token, 403 for the wrong role,
   404 for another user's record, 409 for a violated constraint.
3. Never rely on execution order — `fresh_db` gives every test a clean platform.
4. No network. `LLM_PROVIDER=heuristic`, `PAYMENT_PROVIDER=demo`,
   `WHATSAPP_DRY_RUN=true` are already set; if a test needs an HTTP provider,
   monkeypatch the adapter rather than calling out.
5. Label demo data in assertions (`is_demo is True`) where the row supports it.

---

## 3. Frontend

| Check | Command | What it proves |
|---|---|---|
| Install | `npm ci` (CI) / `npm install` (local) | Lockfile resolves |
| Lint | `npm run lint` | ESLint (`next/core-web-vitals`, `next/typescript`) passes |
| Build | `npm run build` | Production build succeeds **and** TypeScript type-checks the app |
| Unit tests | `npm test` *(when the script exists)* | Vitest + Testing Library |

`package.json` already carries the Vitest/Testing-Library toolchain
(`vitest`, `jsdom`, `@testing-library/react`, `@vitejs/plugin-react`). The
`test` script is added by the frontend owner; `scripts/test.sh` and CI run it
only when it exists and otherwise report "no test script" rather than failing.

---

## 4. Mobile

`mobile/` is a TypeScript client checked with:

```bash
cd mobile && npm install && npx tsc --noEmit
```

CI skips the job when `mobile/package.json` is absent. There is no device/emulator
test in CI: the client is verified by the type checker and by manual runs against
a locally served API.

---

## 5. Critical end-to-end scenarios

These are the journeys the platform must get right. They are described as
sequences of API calls so they can be automated later or walked by hand with
`curl`/Swagger (`/docs`).

### E2E-1 Listing → match → approval → order → payment → delivery (happy path)

1. `POST /auth/login` as `farmer_amina`; `POST /listings` (tomato, 200 crates,
   grade A, Asa) → `POST /listings/{id}/submit` → staff
   `POST /listings/{id}/moderate` approve → status `active`.
2. Login as `buyer_a`; `POST /demand` (100 crates, grade B min, ceiling price).
3. `POST /matches/run` for the listing → ranked matches with `score`,
   `breakdown`, `explanation`, no blockers for the seeded pair.
4. `POST /matches/{id}/accept` (or an AI-proposed order) → `HumanApproval`
   created (`kind="order_creation"`, `status="pending"`).
5. `GET /ai/approvals` as buyer/farmer → `POST /ai/approvals/{id}/decision`
   `{"decision":"approve"}`.
6. `POST /orders` with `idempotency_key` → order in `draft`/`awaiting_approval`,
   `quantity_reserved` increased by exactly the ordered crates,
   `platform_fee == subtotal * 0.015`.
7. `POST /payments/initiate` → `authorization_url` + `reference`; then
   `POST /payments/demo/{reference}/pay` → payment `paid`, order `paid`,
   `payment_events` row with `signature_valid: true`.
   **Assert idempotency:** replay the same demo event → still one payment, no
   double credit.
8. `POST /logistics/estimate` → `POST /logistics/assign` → `Delivery(assigned)`
   → `POST /deliveries/{id}/status` twice (pickup, in_transit) → tracking has 2+
   events → `POST /deliveries/{id}/proof` (photo + signature) → buyer
   `POST /deliveries/{id}/confirm` → order `completed`.
9. Impact/verified rescue is only counted after step 8.

### E2E-2 Concurrency: two buyers, one listing

Two `POST /orders` for the same listing whose combined quantity exceeds stock:
one succeeds, the other returns `409` (conditional UPDATE `rowcount` check), and
`quantity_reserved` never exceeds `quantity`.

### E2E-3 Food-loss urgency

A listing whose `expires_at` is inside the crop's `perishability_hours` appears
in `GET /food-loss/risks` with a higher urgency class and fewer remaining usable
hours than a longer-lived crop; `POST /food-loss/alerts/run` records alerts.

### E2E-4 WhatsApp inbound (no Meta credentials)

`POST /whatsapp/simulate` (or a signed `POST /whatsapp/webhook`) creates
`conversations` + `messages` rows, dispatches an AI task and returns a reply with
`simulated: true`; replaying the same payload creates **no** duplicate message.

### E2E-5 RBAC negative matrix

For at least one endpoint per domain: no token → `401`; wrong role → `403` with
`error.code` in `{missing_permission, role_not_allowed}`; another user's resource
→ `404`/`403` (never the record).

### E2E-6 Provider fallback honesty

With no credentials configured: `GET /api/v1/meta` reports
`deterministic_fallback`/`dry_run`/`sandbox_demo`/`console`/`local`, and the
corresponding rows carry `is_demo`/`source`/`method`/`status="simulated"`.

### E2E-7 Demo script

`scripts/demo.sh` (see [§6](#6-running-the-demo-script)) walks steps 1–5 of
E2E-1 read-only and prints each HTTP status. Run it before every demo.

---

## 6. Running the demo script

```bash
# terminal 1
make seed && make dev-backend

# terminal 2
scripts/demo.sh                       # read-only walk-through
ALLOW_WRITES=1 scripts/demo.sh        # also creates an order and pays it (demo provider)
BASE_URL=http://127.0.0.1:8000 scripts/demo.sh
```

It logs in as the demo farmer and buyer, reads the demo listing
(`LST-DEMO200`), runs matching, fetches a price recommendation and food-loss
urgency, creates an AI task, lists pending approvals, and (with
`ALLOW_WRITES=1`) creates an order and pays it through the demo provider.
Endpoints that are not implemented yet print `not available yet` instead of
aborting — the script is a smoke test during development and a narration script
during a demo.

---

## 7. What is NOT covered

Be explicit about these when reporting test status.

| Gap | Impact |
|---|---|
| **Docker is not exercised in the reference environment.** `docker-compose.yml` and `.github/workflows/ci.yml` are validated as YAML (`yaml.safe_load`) and the Dockerfiles are review-only; images are built only in CI (`docker` job). | A compose/Dockerfile regression is caught late — at CI, not locally |
| **No PostgreSQL/PostGIS test run.** SQLite is the test engine; the PostGIS migration is a no-op there. | Geography/GiST behaviour is unverified until a Postgres job exists |
| **No live provider calls.** WhatsApp/Meta, Paystack, Flutterwave, Termii, SMTP, FCM and S3 are stubbed by the dry-run/console/local paths. | Provider contract drift (field names, error shapes) is not detected |
| **No load, soak or concurrency stress tests.** | Throughput and p95 latency under real traffic are estimates |
| **No WebSocket integration test.** | The fan-out path (`/api/v1/ws`) is verified manually |
| **No visual/UI E2E (Playwright).** Frontend is verified by lint + build; the Vitest suite (when added) is component-level | Click-through regressions are unverified |
| **No mobile device tests.** Type checker only | Runtime/mobile-specific behaviour is unverified |
| **No migration up/down round-trip test.** | A broken `downgrade()` shows up only when used |
| **No coverage threshold enforced.** Coverage is reported, not gated | Coverage can drift down silently |
| **Rate limiting is disabled in tests** (`RATE_LIMIT_*=100000`) | The limiter's own behaviour needs a dedicated test with low limits |

---

## 8. Adding tests

* **Backend:** `tests/test_<domain>.py`, use `client`, `auth(...)`, `db`,
  `accounts`. Assert DB state. Keep the suite green before handing off.
* **Frontend:** `*.test.tsx` beside the component (or under `__tests__/`), run
  with Vitest + Testing Library; mock `fetch` rather than hitting a live API.
* **Registration:** new backend dependencies go into
  `backend/requirements.txt` (pinned) — CI installs only from that file, so an
  unpinned import that works locally will fail in CI.
