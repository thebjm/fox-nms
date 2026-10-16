#!/usr/bin/env bash
# NMS Phase 1 dev helper: enforce --env-file, freeze guards, and
# environment-precedence guards. No database writes.
# Usage:
#   scripts/dev-up.sh up --build api-dev web-dev        # approved default
#   scripts/dev-up.sh --profile dev-db up --build dev-db # optional, explicit only
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV="$ROOT/.env.dev"
[ -f "$ENV" ] || { echo "missing .env.dev (copy from .env.dev.example)"; exit 2; }
fail() { echo "refusing: $1"; exit 2; }
grep -q "55433" "$ENV" && fail ".env.dev contains forbidden port 55433"
grep -q "nms_test" "$ENV" && fail ".env.dev contains forbidden database name nms_test"
grep -q "nms-db-test" "$ENV" && fail ".env.dev contains forbidden container nms-db-test"
grep -q "nms-pgdata-test" "$ENV" && fail ".env.dev contains forbidden volume nms-pgdata-test"
grep -qE '^[[:space:]]*pgdata-test' "$ENV" && fail ".env.dev contains forbidden volume pgdata-test"
grep -qE '^[[:space:]]*DATABASE_URL[[:space:]]*=' "$ENV" && \
  fail ".env.dev sets DATABASE_URL (only DEV_DATABASE_URL is allowed)"
grep -qE '^[[:space:]]*COMPOSE_PROFILES[[:space:]]*=' "$ENV" && \
  fail ".env.dev sets COMPOSE_PROFILES (use explicit --profile dev-db argument instead)"
grep -qE '^[[:space:]]*APP_PORT[[:space:]]*=[[:space:]]*8000([[:space:]]*(#.*)?)?$' "$ENV" || \
  fail "APP_PORT must be 8000"
grep -qE '^[[:space:]]*WEB_PORT[[:space:]]*=[[:space:]]*5173([[:space:]]*(#.*)?)?$' "$ENV" || \
  fail "WEB_PORT must be 5173"
grep -qE '^[[:space:]]*API_VERSION[[:space:]]*=[[:space:]]*[^[:space:]#]+' "$ENV" || \
  fail "API_VERSION must be set"
# Precedence guard: strip ONLY known conflicting names so approved .env.dev
# values govern interpolation. Unrelated shell variables pass through.
# NOTE: -p nms-dev outranks any exported COMPOSE_PROJECT_NAME.
exec env -u APP_PORT -u WEB_PORT \
  -u DEV_POSTGRES_PORT -u DEV_POSTGRES_USER -u DEV_POSTGRES_PASSWORD -u DEV_POSTGRES_DB \
  -u DEV_DATABASE_URL \
  -u DATABASE_URL -u POSTGRES_PORT -u POSTGRES_USER -u POSTGRES_PASSWORD -u POSTGRES_DB \
  -u COMPOSE_PROFILES \
  docker compose --env-file "$ENV" -p nms-dev -f "$ROOT/docker-compose.dev.yml" "$@"
