#!/usr/bin/env bash
# Smoke-test a running Broiest Chat API, locally, in CI, or against a deployed host.
#
#   scripts/smoke_test.sh http://localhost:9400 <api-key>
#
# Needs no data: it checks that the server boots, the public pages load, API-key auth is enforced,
# and the MCP endpoint answers with all of its tools. Expects a server that requires a key
# (any ENVIRONMENT other than development/dev).
set -uo pipefail

BASE_URL="${1:?usage: $0 <base-url> <api-key>}"
API_KEY="${2:?usage: $0 <base-url> <api-key>}"
BASE_URL="${BASE_URL%/}"
failures=0

check() {  # check <description> <expected-status> <curl args...>
  local description="$1" expected="$2"
  shift 2
  local status
  status=$(curl -s -o /tmp/smoke_body -w '%{http_code}' "$@")
  if [[ "$status" == "$expected" ]]; then
    echo "ok    $description ($status)"
  else
    echo "FAIL  $description: expected $expected, got $status"
    head -c 500 /tmp/smoke_body; echo
    failures=$((failures + 1))
  fi
}

contains() {  # contains <description> <text>
  if grep -q -- "$2" /tmp/smoke_body; then
    echo "ok    $1"
  else
    echo "FAIL  $1: response did not contain '$2'"
    head -c 500 /tmp/smoke_body; echo
    failures=$((failures + 1))
  fi
}

mcp() {  # mcp <api-key> <json-rpc body>
  curl -s -o /tmp/smoke_body -w '%{http_code}' -X POST "$BASE_URL/mcp" \
    -H "X-API-Key: $1" -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" -H "MCP-Protocol-Version: 2025-06-18" -d "$2"
}

check "GET /health is public" 200 "$BASE_URL/health"
contains "/health reports status" '"status"'
check "GET / serves Swagger UI" 200 "$BASE_URL/"
contains "/ is Swagger UI" "swagger-ui"
check "GET /openapi.json is public" 200 "$BASE_URL/openapi.json"
contains "OpenAPI schema lists /transcript" '"/transcript"'
check "GET /info is public" 200 "$BASE_URL/info"

check "GET /rooms without a key is refused" 401 "$BASE_URL/rooms"
check "GET /rooms with a wrong key is refused" 401 -H "X-API-Key: wrong-key" "$BASE_URL/rooms"
# An out-of-range window fails validation (422) only after auth passes, without needing any data.
check "X-API-Key is accepted" 422 -H "X-API-Key: $API_KEY" "$BASE_URL/chats?days=31"
check "Bearer token is accepted" 422 -H "Authorization: Bearer $API_KEY" "$BASE_URL/chats?days=31"

status=$(mcp "wrong-key" '{"jsonrpc":"2.0","id":1,"method":"tools/list"}')
if [[ "$status" == "401" ]]; then echo "ok    MCP without a valid key is refused (401)"; else
  echo "FAIL  MCP without a valid key: expected 401, got $status"; failures=$((failures + 1)); fi

status=$(mcp "$API_KEY" '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke","version":"0"}}}')
if [[ "$status" == "200" ]]; then echo "ok    MCP initialize (200)"; else
  echo "FAIL  MCP initialize: expected 200, got $status"; failures=$((failures + 1)); fi
contains "MCP server sends instructions" "Suggested workflow"

status=$(mcp "$API_KEY" '{"jsonrpc":"2.0","id":2,"method":"tools/list"}')
if [[ "$status" == "200" ]]; then echo "ok    MCP tools/list (200)"; else
  echo "FAIL  MCP tools/list: expected 200, got $status"; failures=$((failures + 1)); fi
for tool in list_rooms get_trending_terms get_transcript get_chats get_activity; do
  contains "MCP exposes $tool" "\"name\":\"$tool\""
done

echo
if (( failures > 0 )); then
  echo "$failures smoke check(s) failed"
  exit 1
fi
echo "All smoke checks passed"
