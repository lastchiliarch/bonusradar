#!/usr/bin/env bash
# End-to-end smoke test against a running server.
#
#   .venv/bin/python -m app.main serve --backend memory &
#   ./scripts/dev-smoke.sh
#
# Override the target with BASE_URL=http://127.0.0.1:8000 ./scripts/dev-smoke.sh
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
USERNAME="${USERNAME:-smoke_$(date +%s)}"
PASSWORD="${PASSWORD:-Passw0rd!}"
CARD_CODE="${CARD_CODE:-hsbc_hk_pulse}"
COOKIE_JAR="$(mktemp -t bonusradar-cookies.XXXXXX)"
trap 'rm -f "$COOKIE_JAR"' EXIT

say() { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }
check() {
  local code="$1"
  local expected="$2"
  if [[ "$code" != "$expected" ]]; then
    echo "FAILED: expected HTTP $expected, got $code"
    exit 1
  fi
}

say "health"
code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE_URL/health")
echo "GET /health -> $code"
check "$code" 200

say "register + session"
code=$(curl -s -c "$COOKIE_JAR" -o /tmp/br-register.json -w '%{http_code}' \
  -X POST "$BASE_URL/api/auth/register" \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"$USERNAME\",\"password\":\"$PASSWORD\"}")
echo "POST /api/auth/register ($USERNAME) -> $code"
check "$code" 201
python3 -c "import json;d=json.load(open('/tmp/br-register.json'));print('  user_uid =', d['user_uid'], '| status =', d['status_label'])"

say "session introspection"
code=$(curl -s -b "$COOKIE_JAR" -o /tmp/br-me.json -w '%{http_code}' "$BASE_URL/api/account/profile")
echo "GET /api/account/profile -> $code"
check "$code" 200
python3 -c "import json;d=json.load(open('/tmp/br-me.json'));print('  username =', d['username'])"

say "wallet"
code=$(curl -s -b "$COOKIE_JAR" -o /tmp/br-card.json -w '%{http_code}' \
  -X POST "$BASE_URL/api/user/cards" \
  -H 'Content-Type: application/json' \
  -d "{\"product_code\":\"$CARD_CODE\",\"user_label\":\"smoke\"}")
echo "POST /api/user/cards ($CARD_CODE) -> $code"
check "$code" 201
python3 -c "import json;d=json.load(open('/tmp/br-card.json'));print('  ', d['product_name'], '|', d['issuer_name'])"

code=$(curl -s -b "$COOKIE_JAR" -o /tmp/br-cards.json -w '%{http_code}' "$BASE_URL/api/user/cards")
echo "GET /api/user/cards -> $code"
check "$code" 200
python3 -c "import json;d=json.load(open('/tmp/br-cards.json'));print('  total =', d['total'])"

say "matches"
code=$(curl -s -b "$COOKIE_JAR" -o /tmp/br-matches.json -w '%{http_code}' "$BASE_URL/api/account/activity-matches")
echo "GET /api/account/activity-matches -> $code"
check "$code" 200
python3 -c "import json;d=json.load(open('/tmp/br-matches.json'));print('  total =', d['total'], '| my cards =', d['user_card_total'])"

say "anonymous access is rejected"
code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE_URL/api/user/cards")
echo "GET /api/user/cards (no cookie) -> $code"
check "$code" 401

say "logout"
code=$(curl -s -b "$COOKIE_JAR" -o /dev/null -w '%{http_code}' -X POST "$BASE_URL/api/auth/logout")
echo "POST /api/auth/logout -> $code"
check "$code" 200

code=$(curl -s -b "$COOKIE_JAR" -o /dev/null -w '%{http_code}' "$BASE_URL/api/account/profile")
echo "GET /api/account/profile (after logout) -> $code"
check "$code" 401

printf '\n\033[32mSMOKE OK\033[0m  (%s)\n' "$BASE_URL"
