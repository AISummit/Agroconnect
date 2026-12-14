#!/usr/bin/env bash
# =============================================================================
# scripts/demo.sh - scripted walk through the AGROCONNECT AI demo journey
# =============================================================================
# Usage:
#   scripts/demo.sh                      # against http://localhost:8000
#   BASE_URL=http://127.0.0.1:8000 scripts/demo.sh
#
# The API must be running and seeded (DEMO_MODE=true seeds on boot, or run
# `make seed`). The script is read-mostly and safe to repeat:
#   * it logs in as the demo farmer/buyer,
#   * reads the demo listing and demand,
#   * runs matching and prints the ranked explanations,
#   * and stops before creating money-moving state unless ALLOW_WRITES=1.
#
# Every step prints the exact HTTP status; an endpoint that a module owner has
# not implemented yet is reported as "not available yet" instead of aborting, so
# the script stays useful while the API is being built.
# =============================================================================
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
API="$BASE_URL/api/v1"
PASSWORD="${DEMO_PASSWORD:-Demo1234!}"
ALLOW_WRITES="${ALLOW_WRITES:-0}"
LISTING_REF="${LISTING_REF:-LST-DEMO200}"
DEMAND_REF="${DEMAND_REF:-DMD-DEMOA100}"

step()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
info()  { printf '   %s\n' "$*"; }
warn()  { printf '\033[33m   ! %s\033[0m\n' "$*" >&2; }

json() { python3 -c "import json,sys;d=json.load(sys.stdin);print(json.dumps(d,indent=2)[:${2:-1200}])" 2>/dev/null || cat; }

# call METHOD PATH [BODY] [TOKEN] -> body on stdout, sets HTTP_STATUS
call() {
  local method="$1" path="$2" body="${3:-}" token="${4:-}"
  local args=(-sS -X "$method" "$API$path" -H "Content-Type: application/json")
  [[ -n "$token" ]] && args+=(-H "Authorization: Bearer $token")
  [[ -n "$body"  ]] && args+=(-d "$body")
  local out
  out="$(curl "${args[@]}" -w '\n%{http_code}' 2>/dev/null || true)"
  HTTP_STATUS="$(printf '%s' "$out" | tail -n1)"
  printf '%s' "$out" | sed '$d'
}

login() {
  local identifier="$1"
  call POST /auth/login "{\"identifier\":\"$identifier\",\"password\":\"$PASSWORD\"}"
}

field() { python3 -c "
import json,sys
path = sys.argv[1].split('.')
try:
    cur = json.load(sys.stdin)
    for p in path:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    print(cur)
except Exception:
    print('')
" "$1"; }

step "0. Health and provider modes"
call GET "/meta" "" "" >/tmp/agro_meta.json || true
if [[ "$HTTP_STATUS" != "200" ]]; then
  warn "API not reachable at $BASE_URL (start it with 'make dev-backend')"
  exit 1
fi
python3 -m json.tool < /tmp/agro_meta.json 2>/dev/null | head -20 || true
info "GET /health -> $(curl -s -o /dev/null -w '%{http_code}' "$BASE_URL/health")"

step "1. Farmer login (amina.farmer@agroconnect.ng)"
login "amina.farmer@agroconnect.ng" >/tmp/agro_farmer.json
FARMER_TOKEN="$(python3 -c "import json;print(json.load(open('/tmp/agro_farmer.json')).get('access_token',''))" 2>/dev/null || true)"
if [[ -z "$FARMER_TOKEN" ]]; then
  warn "login failed (status $HTTP_STATUS) - is the demo data seeded? run 'make seed'"
  cat /tmp/agro_farmer.json 2>/dev/null | head -20
  exit 1
fi
info "access token received (expires_at: $(python3 -c "import json;print(json.load(open('/tmp/agro_farmer.json')).get('expires_at',''))" 2>/dev/null))"

step "2. Buyer login (buyer.a@agroconnect.ng - wholesaler)"
login "buyer.a@agroconnect.ng" >/tmp/agro_buyer.json
BUYER_TOKEN="$(python3 -c "import json;print(json.load(open('/tmp/agro_buyer.json')).get('access_token',''))" 2>/dev/null || true)"
info "buyer token: $([[ -n $BUYER_TOKEN ]] && echo received || echo missing)"

step "3. Marketplace: active tomato listings"
call GET "/listings?crop_name=tomato&per_page=5" "" "$BUYER_TOKEN" >/tmp/agro_listings.json || true
info "GET /listings -> $HTTP_STATUS"
LISTING_ID="$(python3 -c "
import json
try:
    items = json.load(open('/tmp/agro_listings.json')).get('items', [])
    match = [i for i in items if i.get('reference') == '$LISTING_REF'] or items
    print(match[0]['id'] if match else '')
except Exception:
    print('')
" 2>/dev/null || true)"
[[ -n "$LISTING_ID" ]] && info "listing $LISTING_REF = $LISTING_ID" || warn "listing id not found (endpoint may be unimplemented)"

step "4. AI matching: rank buyers for the farmer's listing"
if [[ -n "$LISTING_ID" ]]; then
  call POST "/matches/run" "{\"listing_id\":\"$LISTING_ID\",\"limit\":5}" "$FARMER_TOKEN" >/tmp/agro_matches.json || true
  info "POST /matches/run -> $HTTP_STATUS"
  python3 - <<'EOF' 2>/dev/null || warn "no ranked matches parsed (endpoint may be unimplemented)"
import json
try:
    data = json.load(open('/tmp/agro_matches.json'))
except Exception:
    raise SystemExit(1)
rows = data.get('items', data if isinstance(data, list) else data.get('matches', []))
if not isinstance(rows, list) or not rows:
    raise SystemExit(1)
for r in rows[:5]:
    print(f"   score={r.get('score')} feasible={r.get('feasible', r.get('status'))} "
          f"distance_km={r.get('distance_km')}")
    expl = r.get('explanation')
    if expl:
        print(f"     {expl[:300]}")
EOF
else
  warn "skipping matching: no listing id"
fi

step "5. Market intelligence: price recommendation for tomatoes in Kwara"
call GET "/market/recommendation?crop_id=&state=Kwara&grade=A" "" "$BUYER_TOKEN" >/tmp/agro_price.json || true
info "GET /market/recommendation -> $HTTP_STATUS"
python3 -m json.tool < /tmp/agro_price.json 2>/dev/null | head -25 || true

step "6. Food-loss urgency for the expiring listing"
if [[ -n "$LISTING_ID" ]]; then
  call GET "/food-loss/urgency/$LISTING_ID" "" "$FARMER_TOKEN" >/tmp/agro_loss.json || true
  info "GET /food-loss/urgency/{id} -> $HTTP_STATUS"
  python3 -m json.tool < /tmp/agro_loss.json 2>/dev/null | head -20 || true
fi

step "7. AI task: ask the orchestrator for buyers"
call POST "/ai/tasks" '{"intent":"find_buyers","message":"Who wants 200 crates of Grade A tomatoes?","channel":"web"}' "$FARMER_TOKEN" >/tmp/agro_task.json || true
info "POST /ai/tasks -> $HTTP_STATUS"
TASK_ID="$(python3 -c "import json;print(json.load(open('/tmp/agro_task.json')).get('task_id',''))" 2>/dev/null || true)"
[[ -n "$TASK_ID" ]] && info "task_id = $TASK_ID (GET /ai/tasks/$TASK_ID/trace for the step log)" || true

step "8. Pending human approvals"
call GET "/ai/approvals" "" "$BUYER_TOKEN" >/tmp/agro_approvals.json || true
info "GET /ai/approvals -> $HTTP_STATUS"
python3 -m json.tool < /tmp/agro_approvals.json 2>/dev/null | head -20 || true

if [[ "$ALLOW_WRITES" == "1" && -n "$LISTING_ID" && -n "$BUYER_TOKEN" ]]; then
  step "9. Order + demo payment (ALLOW_WRITES=1)"
  call POST "/orders" "{\"listing_id\":\"$LISTING_ID\",\"quantity\":100,\"unit\":\"crate\"}" "$BUYER_TOKEN" >/tmp/agro_order.json || true
  info "POST /orders -> $HTTP_STATUS"
  ORDER_ID="$(python3 -c "import json;print(json.load(open('/tmp/agro_order.json')).get('id',''))" 2>/dev/null || true)"
  if [[ -n "$ORDER_ID" ]]; then
    call POST "/payments/initiate" "{\"order_id\":\"$ORDER_ID\"}" "$BUYER_TOKEN" >/tmp/agro_pay.json || true
    info "POST /payments/initiate -> $HTTP_STATUS"
    REF="$(python3 -c "import json;print(json.load(open('/tmp/agro_pay.json')).get('reference',''))" 2>/dev/null || true)"
    if [[ -n "$REF" ]]; then
      call POST "/payments/demo/$REF/pay" "{}" "$BUYER_TOKEN" >/tmp/agro_paid.json || true
      info "POST /payments/demo/$REF/pay -> $HTTP_STATUS (simulated provider callback)"
    fi
  fi
else
  info "skipping order/payment (set ALLOW_WRITES=1 to create demo state)"
fi

step "Demo complete"
info "Swagger UI: $BASE_URL/docs"
info "Command centre: GET $API/ai/command-centre"
