# syntax=docker/dockerfile:1

# =============================================================================
# AGROCONNECT AI backend image
# =============================================================================
# Multi-stage: wheels are built once in `builder`; the runtime stage only
# receives installed packages and application code, and runs as a non-root user.
#
#   docker build -t agroconnect/backend ./backend
#   docker run --rm -p 8000:8000 --env-file ../.env agroconnect/backend
#
# Migrations are NOT run automatically here - docker-compose.yml runs
# `alembic upgrade head` as the service command so the schema is explicit.
# =============================================================================

# ---------- builder ----------------------------------------------------------
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Safety net for architectures without manylinux wheels (psycopg2-binary,
# Pillow and numpy normally resolve to wheels).
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /wheels
COPY requirements.txt .
RUN pip wheel --wheel-dir /wheels -r requirements.txt

# ---------- runtime ----------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UPLOAD_DIR=/app/uploads

RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 1001 app \
 && useradd --system --uid 1001 --gid app --create-home --home-dir /app app

WORKDIR /app

COPY requirements.txt .
COPY --from=builder /wheels /wheels
RUN pip install --no-index --find-links=/wheels -r requirements.txt && rm -rf /wheels

COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app app ./app

RUN mkdir -p /app/uploads && chown -R app:app /app/uploads

USER app

EXPOSE 8000

# Liveness for orchestrators that ignore the compose healthcheck.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD curl -fsS http://localhost:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
