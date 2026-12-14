#!/usr/bin/env bash
# =============================================================================
# AGROCONNECT AI - one-command launcher
# =============================================================================
#   ./start.sh            install what is missing, then start API + web app
#   ./start.sh open       print the URLs again (and try to open a browser)
#   ./start.sh status     health of both services
#   ./start.sh stop       stop both
#   ./start.sh restart    stop then start
#   ./start.sh logs       follow both logs (Ctrl-C to leave)
#   ./start.sh reset      stop, delete the demo database, start with fresh seed data
#   ./start.sh install    only install backend + frontend dependencies
#
# First run takes a few minutes (Python venv + npm install); later runs are
# seconds. Logs and PID files live in .run/.
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"
RUN_DIR="$ROOT/.run"
VENV="$ROOT/.venv"
PY="$VENV/bin/python"

mkdir -p "$RUN_DIR"

# Where the browser should point. Inside a container the loopback interface is
# not the user's browser, so advertise the machine's first non-loopback address.
if [ -n "${HOST_IP:-}" ]; then
  ACCESS_HOST="$HOST_IP"
elif [ -f /.dockerenv ]; then
  ACCESS_HOST="$(hostname -I 2>/dev/null | awk '{print $1}')"
  [ -n "$ACCESS_HOST" ] || ACCESS_HOST="127.0.0.1"
else
  ACCESS_HOST="127.0.0.1"
fi

API_BASE="http://${ACCESS_HOST}:${API_PORT}"
WEB_BASE="http://${ACCESS_HOST}:${WEB_PORT}"
CORS_ORIGINS="[\"http://localhost:${WEB_PORT}\",\"http://127.0.0.1:${WEB_PORT}\",\"http://${ACCESS_HOST}:${WEB_PORT}\"]"

blue() { printf '\033[36m[agro]\033[0m %s\n' "$*"; }
red()  { printf '\033[31m[agro]\033[0m %s\n' "$*" >&2; }
ok()   { printf '\033[32m[agro]\033[0m %s\n' "$*"; }

pid_of_port() { ss -ltnp 2>/dev/null | grep ":$1 " | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u | head -1; }

wait_for() {
  local url="$1" name="$2" limit="${3:-45}" i
  for i in $(seq 1 "$limit"); do
    if curl --http1.1 -fsS -m 5 -o /dev/null "$url" 2>/dev/null; then return 0; fi
    sleep 1
  done
  red "$name did not become ready at $url - see $RUN_DIR"
  return 1
}

need_install() {
  [ -x "$PY" ] || return 0
  [ -d "$ROOT/frontend/node_modules" ] || return 0
  return 1
}

do_install() {
  if [ ! -x "$PY" ]; then
    blue "creating Python virtualenv (.venv)"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install --quiet --upgrade pip
  fi
  blue "installing backend dependencies (first run can take a minute)"
  "$VENV/bin/pip" install --quiet -r "$ROOT/backend/requirements.txt"
  if [ ! -d "$ROOT/frontend/node_modules" ]; then
    blue "installing frontend dependencies (first run can take a few minutes)"
    ( cd "$ROOT/frontend" && npm install --no-audit --no-fund )
  fi
  [ -f "$ROOT/.env" ] || { blue "creating .env from .env.example"; cp "$ROOT/.env.example" "$ROOT/.env"; }
  ok "install complete"
}

do_stop() {
  local name port pid
  for name in api web; do
    case "$name" in api) port="$API_PORT" ;; web) port="$WEB_PORT" ;; esac
    pid=""
    [ -f "$RUN_DIR/$name.pid" ] && pid="$(cat "$RUN_DIR/$name.pid" 2>/dev/null || true)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    else
      pid="$(pid_of_port "$port" || true)"
      [ -n "$pid" ] && kill "$pid" 2>/dev/null || true
    fi
    rm -f "$RUN_DIR/$name.pid"
  done
  sleep 2
  for name in api web; do
    case "$name" in api) port="$API_PORT" ;; web) port="$WEB_PORT" ;; esac
    pid="$(pid_of_port "$port" || true)"
    [ -n "$pid" ] && kill -9 "$pid" 2>/dev/null || true
  done
  ok "stopped"
}

print_urls() {
  echo
  ok "AGROCONNECT AI is running"
  echo "  Web app : ${WEB_BASE}"
  echo "  API     : ${API_BASE}   (docs at ${API_BASE}/docs)"
  echo "  Logs    : ${RUN_DIR}/api.log , ${RUN_DIR}/web.log"
  echo "  Stop    : ./start.sh stop"
  echo
  echo "  Demo accounts (password: Demo1234!):"
  printf '    %-14s %s\n' \
    farmer        amina.farmer@agroconnect.ng \
    buyer         buyer.a@agroconnect.ng \
    transporter   musa.transport@agroconnect.ng \
    cooperative   manager@ilorin-coop.ng \
    admin         admin@agroconnect.ng
  echo
}

do_open() {
  print_urls
  if command -v xdg-open >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    xdg-open "$WEB_BASE" >/dev/null 2>&1 || true
  elif command -v open >/dev/null 2>&1; then
    open "$WEB_BASE" >/dev/null 2>&1 || true
  fi
}

do_start() {
  if need_install; then
    blue "first run: installing dependencies"
    do_install
  fi

  do_stop >/dev/null 2>&1 || true

  blue "starting API on ${API_BASE}"
  (
    cd "$ROOT/backend"
    CORS_ORIGINS="$CORS_ORIGINS" nohup "$PY" -m uvicorn app.main:app \
      --host 0.0.0.0 --port "$API_PORT" > "$RUN_DIR/api.log" 2>&1 &
    echo $! > "$RUN_DIR/api.pid"
  )
  wait_for "${API_BASE}/health" "API" 90 || { tail -25 "$RUN_DIR/api.log"; exit 1; }

  blue "starting web app on ${WEB_BASE}"
  (
    cd "$ROOT/frontend"
    ACCESS_CODE_VALUE=""
    if [ -f "$ROOT/.env" ]; then
      ACCESS_CODE_VALUE="$(grep -E '^ACCESS_CODE=' "$ROOT/.env" | tail -1 | cut -d= -f2-)"
    fi
    ACCESS_CODE="$ACCESS_CODE_VALUE" NEXT_PUBLIC_API_URL="${API_BASE}/api/v1" nohup npm run dev -- \
      -H 0.0.0.0 -p "$WEB_PORT" > "$RUN_DIR/web.log" 2>&1 &
    echo $! > "$RUN_DIR/web.pid"
  )
  wait_for "${WEB_BASE}/" "web app" 180 || { tail -25 "$RUN_DIR/web.log"; exit 1; }

  do_open
}

do_status() {
  local code
  code="$(curl --http1.1 -s -o /dev/null -w '%{http_code}' -m 4 "${API_BASE}/health" 2>/dev/null || echo 000)"
  printf 'API  %-24s %s\n' "${API_BASE}" "$code"
  code="$(curl --http1.1 -s -o /dev/null -w '%{http_code}' -m 10 "${WEB_BASE}/" 2>/dev/null || echo 000)"
  printf 'Web  %-24s %s\n' "${WEB_BASE}" "$code"
}

case "${1:-start}" in
  start)   do_start ;;
  open)    do_open ;;
  stop)    do_stop ;;
  restart) do_stop >/dev/null 2>&1 || true; do_start ;;
  status)  do_status ;;
  logs)    tail -n 40 -f "$RUN_DIR/api.log" "$RUN_DIR/web.log" ;;
  install) do_install ;;
  reset)
    do_stop >/dev/null 2>&1 || true
    rm -f "$ROOT/backend/agroconnect.db"
    ok "demo database deleted - it will be re-seeded on start"
    do_start
    ;;
  *)
    sed -n '3,20p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
