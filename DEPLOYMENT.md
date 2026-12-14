# DEPLOYMENT

How to run AGROCONNECT AI locally, as a Docker Compose stack, and in production.
Commands are runnable as written from the repository root
(`agroconnect-ai/`) unless stated otherwise.

---

## 1. Local development (SQLite, no services)

The fastest path. Nothing external is required — no Postgres, no Redis, no
provider credentials.

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cp .env.example .env                     # optional: defaults already work

cd backend
../.venv/bin/python -m app.seed          # create tables + demo data (idempotent)
../.venv/bin/uvicorn app.main:app --reload --port 8000
```

```bash
cd frontend
npm install
npm run dev                              # http://localhost:3000
```

Or simply:

```bash
make install      # .venv + backend deps + frontend deps
make seed         # schema + demo data
make dev-backend  # :8000
make dev-frontend # :3000
```

**What "local" means:**

| Concern | Default |
|---|---|
| Database | SQLite at `backend/agroconnect.db` (`PRAGMA foreign_keys=ON`, WAL) |
| Schema | `init_db()` → `Base.metadata.create_all` at startup (dev/demo/test only) |
| Seed | automatic at startup when `DEMO_MODE=true` and `users` is empty |
| Jobs | inline in the API process (`JOBS_EAGER=true`) — no worker |
| Rate limits | in-process sliding window |
| Uploads | `backend/uploads/`, served at `/uploads/...` |
| AI | `LLM_PROVIDER=heuristic` — deterministic, no network |
| Payments | `PAYMENT_PROVIDER=demo` — hosted demo URL + labelled simulator |

Health: `GET /health` (200 ok / 503 degraded), `GET /ready`,
`GET /api/v1/meta` (provider modes). Docs: `/docs`, `/redoc`,
`/openapi.json`.

> Recreating the database from scratch: `make clean` removes
> `backend/agroconnect.db`, then `make seed`.

---

## 2. Docker Compose (production-shaped)

`docker-compose.yml` at the repository root defines four always-on services and
one optional worker.

```bash
cp .env.example .env
# set at minimum:
#   ENVIRONMENT=production
#   DEBUG=false
#   DEMO_MODE=false            # true only for a demo deployment
#   JWT_SECRET=<32+ random bytes>
#   POSTGRES_PASSWORD=<random>

docker compose up --build          # foreground
docker compose up --build -d       # detached
docker compose ps
docker compose logs -f backend
docker compose down                # stop and remove containers (volumes kept)
docker compose down -v             # also delete the database/upload volumes
```

### 2.1 Services

| Service | Image | Port | Purpose | Healthcheck |
|---|---|---|---|---|
| `db` | `postgis/postgis:16-3.4` | 5432 | PostgreSQL 16 + PostGIS (production DB) | `pg_isready` |
| `redis` | `redis:7-alpine` | 6379 | Shared counters/queue backend (`appendonly yes`) | `redis-cli ping` |
| `backend` | built from `backend/Dockerfile` | 8000 | FastAPI; runs `alembic upgrade head` then uvicorn | `GET /health` via Python |
| `worker` | same backend image | — | Celery worker, **opt-in profile** | `celery inspect ping` |
| `frontend` | built from `frontend/Dockerfile` | 3000 | Next.js production server | `wget --spider /` |

Volumes: `db_data` (Postgres), `redis_data` (AOF), `uploads` (images when
`STORAGE_BACKEND=local`). All services `restart: unless-stopped` except `db`
(still restarting on failure) and both depend on healthy `db`/`redis`.

`environment:` in compose overrides `.env` so the backend always uses the
containerised Postgres (`postgresql+psycopg2://…@db:5432/…`) instead of the
SQLite default. The same `.env` file works for local dev and compose; only the
database URL is rewritten.

### 2.2 Worker

Jobs run **in-process by default** (`JOBS_EAGER=true`), which is correct for a
single-container demo and recorded in `job_runs` either way. The worker service
is behind a profile because it needs a Celery application object:

```bash
docker compose --profile workers up --build
```

It runs `celery -A app.jobs worker`; that module (`app/jobs.py` exposing
`celery_app`) is the integration point with
`CELERY_BROKER_URL`/`CELERY_RESULT_BACKEND` (Redis DBs 1 and 2 in compose).
Until it exists, leave the profile off — the API is fully functional without a
worker. `GET /api/v1/meta` reports `queue: "celery"` only when a broker is
configured.

### 2.3 Migrations inside Compose

The `backend` command is:

```sh
alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

So the schema is migrated before the API starts, and the PostGIS migration
(which is a no-op on SQLite) applies automatically on the Postgres service. For
zero-downtime deploys run migrations as a separate one-shot job before rolling
the API:

```bash
docker compose run --rm backend alembic upgrade head
```

Run **one** migration process at a time; concurrent `upgrade head` on the same
database can deadlock.

### 2.4 Seed inside Compose

```bash
docker compose exec backend python -m app.seed
# or, for a demo deployment where DEMO_MODE=true, it already ran at boot
```

---

## 3. Configuration matrix

Every variable is in [`.env.example`](.env.example); this is the short version by
environment.

| Variable | Local dev | CI | Demo deployment | Production |
|---|---|---|---|---|
| `ENVIRONMENT` | `development` | `test` | `production` | `production` |
| `DEBUG` | `true` | `true` | `false` | `false` |
| `DEMO_MODE` | `true` | `true` | `true` | **`false`** |
| `DEMO_RESET_ON_START` | `false` | `false` | `false` | `false` |
| `DATABASE_URL` | SQLite file | SQLite temp file | Postgres+PostGIS | Postgres+PostGIS (managed, backups on) |
| `JWT_SECRET` | dev default | test value | random | random, from secret manager |
| `CORS_ORIGINS` | localhost:3000/8081/19006 | — | real frontend origin | real frontend origin(s) only |
| `REDIS_URL` | empty | empty | `redis://redis:6379/0` | managed Redis |
| `JOBS_EAGER` | `true` | `true` | `true` | `false` + worker |
| `STORAGE_BACKEND` | `local` | `local` | `local` | `s3` |
| `LLM_PROVIDER` | `heuristic` | `heuristic` | `heuristic` or `openai` | per budget |
| `PAYMENT_PROVIDER` | `demo` | `demo` | `demo` | `paystack` / `flutterwave` |
| `WHATSAPP_DRY_RUN` | `true` | `true` | `true` | `false` |
| `SMS_PROVIDER` / `EMAIL_PROVIDER` | `console` | `console` | `console` or real | `termii`/`twilio`, `smtp` |
| `LOG_JSON` | `false` | `false` | `true` | `true` |
| `RATE_LIMIT_PER_MINUTE` | 240 | high (tests) | 240 | tune per traffic |

### 3.1 Demo mode vs production — no silent mocks

The platform never pretends a fallback is live:

* `settings.runtime_mode` (from `app/core/config.py`) reports, per provider,
  `live` / `deterministic_fallback` / `sandbox_demo` / `dry_run` / `in_process`.
  It is exposed at `GET /api/v1/meta` and shown in the UI.
* Every demo or fallback artefact is labelled at row level: `is_demo` on
  listings, demand, prices, orders, forecasts, assessments and alerts;
  `source`/`observed_at` on prices; `method`/`assessed_by` on quality
  assessments; `status="simulated"`/`provider="console"` on notifications.
* `DEMO_MODE=true` only controls seeding and the availability of demo-only
  endpoints (e.g. the demo payment simulator). It does not change business rules.

**Therefore:** if `/api/v1/meta` says `demo_mode: true` or shows
`sandbox_demo`/`dry_run` where a client expects money and messages, that is a
configuration bug, not a hidden fallback.

---

## 4. Migrations (Alembic)

```bash
cd backend
../.venv/bin/alembic upgrade head          # apply all
../.venv/bin/alembic current               # current revision
../.venv/bin/alembic history --verbose     # full chain
../.venv/bin/alembic revision --autogenerate -m "message"
../.venv/bin/alembic downgrade -1
```

| Revision | Effect |
|---|---|
| `b274411ee700` | initial schema (47 tables) |
| `b274411ee701` | PostGIS extension, `geom` columns + GiST indexes (PostgreSQL only) |

Workflow for a schema change:

1. Edit `backend/app/models.py` (single source of truth).
2. `make revision m="describe the change"` and **read the generated file**.
3. Check batch-mode blocks for SQLite (`render_as_batch` is on) and server
   defaults for Postgres.
4. Write the `downgrade()`.
5. `alembic upgrade head` on a copy, then on SQLite and Postgres.
6. Commit the model change and the migration together.

Deployment order: **migrate first, then roll the API** when the change is
backwards compatible; use an expand/contract pair of releases when it is not
(add nullable column → backfill → enforce → remove old).

---

## 5. Health checks, readiness and monitoring

| Endpoint | Meaning | Use for |
|---|---|---|
| `GET /health` | `{status, database, version, environment, uptime_seconds}`; `200` ok, `503` when the DB probe fails | Load balancer / orchestrator liveness+DB |
| `GET /ready` | `{ready: bool}` (DB reachable) | Readiness gate before routing traffic |
| `GET /api/v1/meta` | app name/version, `demo_mode`, `currency: "NGN"`, **`modes`** per provider | Post-deploy verification |
| `GET /api/v1/metrics` | minimal Prometheus text: uptime + row counts for users, listings, orders, agent executions | Uptime dashboards |
| `GET /admin/health` | admin-only platform health detail | Operator view |

Logging: one line per `/api/v1` request with `request_id`, path, method, status
and `duration_ms`; `LOG_JSON=true` emits structured objects carrying
`request_id`, `user_id`, `agent`, `task_id` where available. The `X-Request-ID`
header is echoed to clients and included in error envelopes, so a user-reported
error can be traced to a log line.

Recommended alerts: `/health` failing for >2 minutes; 5xx rate > 1%; p95 latency
> 2 s on `/api/v1/listings`; payment webhooks returning non-2xx; `agent_executions`
failure ratio > 10%.

---

## 6. Reverse proxy and TLS

Terminate TLS at nginx/Caddy/a cloud load balancer; the app serves plain HTTP on
:8000.

```nginx
# /etc/nginx/conf.d/agroconnect.conf (excerpt)
upstream agroconnect_api { server 127.0.0.1:8000; keepalive 32; }

server {
    listen 443 ssl http2;
    server_name api.agroconnect.ng;

    ssl_certificate     /etc/letsencrypt/live/api.agroconnect.ng/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/api.agroconnect.ng/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options SAMEORIGIN always;

    client_max_body_size 6m;          # MAX_UPLOAD_BYTES is 5 MiB

    location / {
        proxy_pass http://agroconnect_api;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        # The app reads the first X-Forwarded-For entry for audit IPs.
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Request-ID      $request_id;
        proxy_read_timeout 60s;
    }

    # WebSocket fan-out (agents/orders/deliveries/alerts)
    location /api/v1/ws {
        proxy_pass http://agroconnect_api;
        proxy_http_version 1.1;
        proxy_set_header Upgrade    $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 3600s;
    }
}

server {
    listen 80;
    server_name api.agroconnect.ng;
    return 301 https://$host$request_uri;
}
```

Notes:

* **`X-Forwarded-For` must be overwritten by the proxy** — `client_meta()` trusts
  the first entry for audit IPs.
* **WebSockets need upgrade headers** and must not be buffered; sticky sessions
  are required if you run more than one API worker (or bridge events through
  Redis).
* Serve the frontend on its own hostname and set `CORS_ORIGINS` to exactly that
  origin.
* `client_max_body_size` must exceed `MAX_UPLOAD_BYTES` (5 MiB) or uploads fail
  at the proxy with `413`.

---

## 7. Backups and restore

| Data | Method | Frequency | Retention |
|---|---|---|---|
| PostgreSQL | `pg_dump -Fc` (+ WAL archiving for PITR) | daily + before each migration | 30 days |
| `uploads` volume / S3 bucket | volume snapshot or bucket versioning | daily | 30 days |
| `.env` / secrets | secret manager, never in the repo | on change | — |
| Redis | AOF (`appendonly yes`) — cache/queue only | continuous | not critical |
| SQLite (local only) | copy `backend/agroconnect.db` | ad hoc | — |

```bash
# backup
docker compose exec -T db pg_dump -U agroconnect -Fc agroconnect > agroconnect-$(date +%F).dump

# restore into a fresh database
docker compose exec -T db pg_restore -U agroconnect -d agroconnect --clean --if-exists < agroconnect-2026-12-14.dump

# verify by restoring, not by trusting the cron job
docker compose exec backend python -c "
from app.core.db import SessionLocal
from sqlalchemy import text
with SessionLocal() as db:
    print('users:', db.execute(text('select count(*) from users')).scalar())
"
```

PostGIS note: `pg_dump` of a PostGIS database needs the `postgis` extension
available at restore time — use the same `postgis/postgis:16-3.4` image.

---

## 8. CI/CD

`.github/workflows/ci.yml` runs on push to `main`/`develop`, every pull request
and `workflow_dispatch`:

| Job | Steps |
|---|---|
| `backend` | Python 3.12, `pip install -r backend/requirements.txt`, `compileall`, `ruff check` (only when a ruff config exists), `pytest`, coverage artifact |
| `frontend` | Node 20, `npm ci`, `npm run lint`, `npm run build`, `npm test` when a `test` script exists |
| `mobile` | `npm ci` + `npx tsc --noEmit` when `mobile/package.json` exists (skipped otherwise) |
| `config` | `docker-compose.yml` parses; every `Settings` field is documented in `.env.example` |
| `docker` | builds `backend` and `frontend` images (no push) |

Deployment is intentionally left to the operator: the images
(`agroconnect/backend`, `agroconnect/frontend`) are the artefact, and the release
sequence is:

```bash
alembic upgrade head            # or: docker compose run --rm backend alembic upgrade head
docker compose up -d backend frontend
curl -fsS https://api.example/v1/../../health   # expect 200
curl -fsS https://api.example/../api/v1/meta    # expect demo_mode:false, modes as intended
```

---

## 9. Production checklist

- [ ] `ENVIRONMENT=production`, `DEBUG=false`, `DEMO_MODE=false`
- [ ] `JWT_SECRET` random (≥32 bytes) and stored in a secret manager
- [ ] `DATABASE_URL` uses a least-privilege user; PostGIS extension available
- [ ] `alembic upgrade head` applied; `GET /health` → 200
- [ ] `GET /api/v1/meta` shows the intended `modes` (no accidental `demo`/`dry_run`)
- [ ] `CORS_ORIGINS` restricted to real frontend origins
- [ ] TLS valid, HTTP→HTTPS redirect, HSTS enabled
- [ ] `MAX_UPLOAD_BYTES` < proxy `client_max_body_size`
- [ ] `STORAGE_BACKEND=s3` (or a backed-up uploads volume)
- [ ] Backup + **restore** rehearsed; PITR available if the data matters
- [ ] Alerting on `/health`, 5xx rate and webhook failures
- [ ] `LOG_JSON=true`, logs shipped, `X-Request-ID` preserved end-to-end
- [ ] Provider webhooks registered with the *production* URL and secrets
- [ ] Rate limits tuned; Redis configured if more than one API worker
- [ ] Retention job scheduled (see [DATABASE.md](DATABASE.md#7-retention-and-growth))

---

## 10. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `503` from `/health`, `database: "unreachable"` | DB not up / bad `DATABASE_URL` | `docker compose ps`, check credentials, `alembic current` |
| Startup fails on `GeomFromText`/`ST_` | PostGIS migration ran on a non-PostGIS database | use the `postgis/postgis` image (or let the migration no-op on SQLite) |
| Login returns 401 for demo users | demo data not seeded | `make seed` / `docker compose exec backend python -m app.seed` |
| `429 rate_limited` in tests | rate limits not disabled | `tests/conftest.py` sets them high; check `RATE_LIMIT_*` in env |
| Uploads 404 after restart | `uploads` volume not mounted | mount `uploads:/app/uploads` |
| Payments stay `initiated` | webhook not reaching the API / signature invalid | check provider dashboard deliveries, `payment_events.signature_valid` |
| WhatsApp replies never arrive | `WHATSAPP_DRY_RUN=true` or webhook not verified | set `false`, re-verify the callback URL |
| AI answers look generic | `LLM_PROVIDER=heuristic` (by design) | configure a provider, or accept the deterministic path |
| `npm ci` fails in CI | `package-lock.json` out of sync | `npm install` locally and commit the lockfile |
| Container starts as root / permission denied on `uploads` | volume owned by another uid | backend runs as uid 1001 (`app`); `chown 1001:1001` the volume |
