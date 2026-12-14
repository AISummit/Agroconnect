#!/usr/bin/env bash
# =============================================================================
# scripts/dev.sh - start the development stack in two terminals
# =============================================================================
# Usage:
#   scripts/dev.sh backend     # uvicorn --reload on :8000 (default)
#   scripts/dev.sh frontend    # next dev on :3000
#   scripts/dev.sh both        # run both in this shell, Ctrl-C stops both
#
# Creates .venv if missing, seeds the demo dataset if the database is empty.
# =============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PY=".venv/bin/python"
UVICORN=".venv/bin/uvicorn"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-3000}"
TARGET="${1:-backend}"

info() { printf '\033[36m[dev]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[dev]\033[0m %s\n' "$*" >&2; exit 1; }

ensure_venv() {
  if [[ ! -x "$PY" ]]; then
    info "creating .venv"
    python3 -m venv .venv
    .venv/bin/pip install --upgrade pip >/dev/null
    .venv/bin/pip install -r backend/requirements.txt
  fi
}

ensure_env() {
  if [[ ! -f .env ]]; then
    info "no .env found - copying .env.example (defaults are dev-safe)"
    cp .env.example .env
  fi
}

ensure_seed() {
  info "ensuring demo data (idempotent)"
  (cd backend && "../$PY" -m app.seed)
}

run_backend() {
  ensure_venv
  ensure_env
  ensure_seed
  info "API      http://localhost:${BACKEND_PORT}/api/v1"
  info "Swagger  http://localhost:${BACKEND_PORT}/docs"
  (cd backend && "../$UVICORN" app.main:app --reload --port "$BACKEND_PORT")
}

run_frontend() {
  if [[ ! -d frontend/node_modules ]]; then
    info "installing frontend dependencies"
    (cd frontend && npm install)
  fi
  info "frontend http://localhost:${FRONTEND_PORT}"
  (cd frontend && npm run dev)
}

case "$TARGET" in
  backend)  run_backend ;;
  frontend) run_frontend ;;
  both)
    ensure_venv
    ensure_env
    ensure_seed
    info "starting API and frontend; Ctrl-C stops both"
    run_backend & BACKEND_PID=$!
    trap 'kill "$BACKEND_PID" 2>/dev/null || true; wait "$BACKEND_PID" 2>/dev/null || true' EXIT
    run_frontend
    ;;
  *)
    fail "unknown target '$TARGET' (use: backend | frontend | both)"
    ;;
esac
