#!/usr/bin/env bash
# =============================================================================
# scripts/test.sh - run every check the project expects to pass
# =============================================================================
# Usage:
#   scripts/test.sh             # backend pytest + frontend lint/build (+ mobile tsc)
#   scripts/test.sh backend     # backend only
#   scripts/test.sh frontend    # frontend only
#   scripts/test.sh mobile      # mobile typecheck only
#   COVERAGE=1 scripts/test.sh backend   # add --cov=app report
#
# The backend suite is run from backend/ because tests/conftest.py binds the app
# to a throwaway SQLite file and needs the working directory to resolve
# `migrations/`-relative paths the same way the app does.
# =============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PY=".venv/bin/python"
TARGET="${1:-all}"
FAILED=()

info() { printf '\033[36m[test]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[test]\033[0m %s\n' "$*" >&2; }
fail() { printf '\033[31m[test]\033[0m %s\n' "$*" >&2; }

run_backend() {
  [[ -x "$PY" ]] || { fail "missing .venv - run 'make install' first"; return 1; }
  info "backend: pytest"
  if [[ "${COVERAGE:-0}" == "1" ]]; then
    (cd backend && "../$PY" -m pytest -q --cov=app --cov-report=term-missing)
  else
    (cd backend && "../$PY" -m pytest -q)
  fi
  info "backend: byte-compile (syntax/import sanity)"
  (cd backend && "../$PY" -m compileall -q app)
}

run_frontend() {
  [[ -d frontend/node_modules ]] || { info "installing frontend dependencies"; (cd frontend && npm install); }
  info "frontend: lint"
  (cd frontend && npm run lint)
  info "frontend: build (type-checks the app)"
  (cd frontend && npm run build)
  if node -e "process.exit(require('./frontend/package.json').scripts.test ? 0 : 1)" 2>/dev/null; then
    info "frontend: test"
    (cd frontend && npm test -- --run)
  else
    warn "frontend has no 'test' script in package.json - Vitest suite not configured yet"
  fi
}

run_mobile() {
  if [[ ! -d mobile ]]; then
    warn "no mobile/ directory - skipping typecheck"
    return 0
  fi
  info "mobile: tsc --noEmit"
  (cd mobile && { [[ -d node_modules ]] || npm install; } && npx tsc --noEmit)
}

case "$TARGET" in
  backend)  run_backend  || FAILED+=("backend") ;;
  frontend) run_frontend || FAILED+=("frontend") ;;
  mobile)   run_mobile   || FAILED+=("mobile") ;;
  all)
    run_backend  || FAILED+=("backend")
    run_frontend || FAILED+=("frontend")
    run_mobile   || FAILED+=("mobile")
    ;;
  *) fail "unknown target '$TARGET' (use: all | backend | frontend | mobile)"; exit 2 ;;
esac

if (( ${#FAILED[@]} )); then
  fail "failed: ${FAILED[*]}"
  exit 1
fi
info "all requested checks passed"
