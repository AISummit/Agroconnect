#!/usr/bin/env bash
# =============================================================================
# scripts/seed.sh - create the schema and load the deterministic demo dataset
# =============================================================================
# Usage:
#   scripts/seed.sh              # create tables if needed, seed, print accounts
#   scripts/seed.sh --reset      # DROP everything first (destructive, local only)
#   scripts/seed.sh --migrate    # run `alembic upgrade head` instead of create_all
#
# There is no Redis/Postgres requirement: the default DATABASE_URL is SQLite at
# backend/agroconnect.db. Pass a different DATABASE_URL to target another DB.
#
# Seeding is idempotent: app.seed.ensure_seed_data() returns immediately when the
# users table already has rows.
# =============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PY=".venv/bin/python"
RESET=0
MIGRATE=0

for arg in "$@"; do
  case "$arg" in
    --reset)   RESET=1 ;;
    --migrate) MIGRATE=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

info() { printf '\033[36m[seed]\033[0m %s\n' "$*"; }

[[ -x "$PY" ]] || { echo "missing .venv - run 'make install' first" >&2; exit 1; }
[[ -f .env ]] || info "no .env found - using config.py defaults (SQLite, demo mode)"

if (( RESET )); then
  info "dropping all tables in ${DATABASE_URL:-the configured database}"
  (cd backend && "../$PY" - <<'EOF'
from app.core.db import drop_all, init_db
drop_all()
init_db()
print("schema recreated")
EOF
  )
fi

if (( MIGRATE )); then
  info "applying Alembic migrations"
  (cd backend && ../.venv/bin/alembic upgrade head)
fi

info "seeding demo data"
(cd backend && "../$PY" -m app.seed)

info "done - demo accounts use the password Demo1234! (see README.md)"
