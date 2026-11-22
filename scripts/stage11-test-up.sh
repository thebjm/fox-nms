#!/usr/bin/env bash
# Stage 11 isolated environment control. ONLY uniquely named Stage 11
# resources: project nms-stage11-test, container nms-db-stage11, volume
# nms-pgdata-stage11, compose file docker-compose.stage11-test.yml.
# Never touches nms_test / 55433 / nms-db-test / nms-pgdata-test.
#
# Usage:
#   scripts/stage11-test-up.sh up     # preflight(pre) -> start -> preflight(full)
#   scripts/stage11-test-up.sh down   # preflight(pre) -> scoped teardown
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PATH="$SAFE_PATH"
export PATH
ENV="${STAGE11_ENV_FILE:-$ROOT/.env.stage11-test}"
COMPOSE="$ROOT/docker-compose.stage11-test.yml"
PREFLIGHT="$ROOT/db/scripts/stage11-preflight.sh"
SAFE_INPUT="$ROOT/db/tests/safe_input.py"
PROJECT="nms-stage11-test"
COMPOSE_TIMEOUT_SECONDS=180
COMPOSE_CONFIG_TIMEOUT_SECONDS=60
COMPOSE_WAIT_TIMEOUT_SECONDS=120
COMPOSE_KILL_AFTER_SECONDS=10

PRIVATE_DIR=""
cleanup() {
  local status=$?
  [ -z "$PRIVATE_DIR" ] || rm -rf -- "$PRIVATE_DIR" || true
  return "$status"
}
trap cleanup EXIT
trap 'cleanup || true; exit 130' INT
trap 'cleanup || true; exit 143' TERM

cmd="${1:-}"
shift || true

refuse() { echo "stage11-test-up: refused: $1" >&2; exit 2; }
[ "$#" -eq 0 ] || refuse "unexpected argument: $1"
command -v python3 >/dev/null 2>&1 || refuse "python3 is required for safe input validation"
command -v timeout >/dev/null 2>&1 || refuse "timeout is required for bounded Compose checks"
[ -f "$SAFE_INPUT" ] || refuse "safe input helper is missing"

strip_docker_env() {
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH \
      -u DOCKER_CONFIG -u DOCKER_API_VERSION -u COMPOSE_PROJECT_NAME \
      -u COMPOSE_FILE -u COMPOSE_PROFILES -u COMPOSE_ENV_FILES \
      -u DOCKER_AUTH_CONFIG -u PGHOST -u PGHOSTADDR -u PGPORT -u PGDATABASE \
      -u PGUSER -u PGPASSWORD -u PGSERVICE -u PGSERVICEFILE -u PGOPTIONS \
      -u PGSSLMODE -u PGSSLCERT -u PGSSLKEY -u PGSSLROOTCERT -u PGPASSFILE \
      -u PGCONNECT_TIMEOUT -u PGAPPNAME -u PGTARGETSESSIONATTRS \
      -u PGCLIENTENCODING -u PGREQUIRESSL \
      -u DATABASE_URL -u CALLER_DATABASE_URL \
      -u STAGE12_MAIN_DATABASE_URL -u STAGE12_RUNNER_FAILURE_DATABASE_URL \
      -u POSTGRES_USER -u POSTGRES_PASSWORD -u POSTGRES_DB \
      -u STAGE11_POSTGRES_PORT -u STAGE11_EXPECTED_DB -u STAGE11_EXPECTED_PORT \
      "$@"
}

validate_compose_config() {
  strip_docker_env timeout \
    --signal=TERM --kill-after="${COMPOSE_KILL_AFTER_SECONDS}s" \
    "${COMPOSE_CONFIG_TIMEOUT_SECONDS}s" \
    docker compose --env-file "$ENV_SEALED" -f "$COMPOSE_SEALED" -p "$PROJECT" \
    config --quiet >/dev/null 2>&1 ||
    refuse "compose configuration validation failed"
}

case "$cmd" in
  up|down) : ;;
  *)
    echo "usage: scripts/stage11-test-up.sh {up|down}" >&2
    exit 2
    ;;
esac

PRIVATE_DIR="$(mktemp -d "$ROOT/.stage11-inputs-XXXXXX")" ||
  refuse "cannot create a private input directory"
chmod 700 "$PRIVATE_DIR" || refuse "cannot secure the private input directory"
env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" copy \
  --env "$ENV" --compose "$COMPOSE" --out-dir "$PRIVATE_DIR" ||
  refuse "env or compose input failed safe validation"
ENV_SEALED="$PRIVATE_DIR/env"
COMPOSE_SEALED="$PRIVATE_DIR/compose.yml"

read_database_url() {
  local url
  url="$(env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" \
    read-database-url --path "$ENV_SEALED")" ||
    refuse "cannot read DATABASE_URL safely"
  [ -n "$url" ] || refuse "DATABASE_URL missing from env file"
  printf '%s' "$url"
}

case "$cmd" in
  up)
    "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" --phase pre
    validate_compose_config
    DATABASE_URL_VALUE="$(read_database_url)"
    strip_docker_env timeout \
      --signal=TERM --kill-after="${COMPOSE_KILL_AFTER_SECONDS}s" \
      "${COMPOSE_TIMEOUT_SECONDS}s" \
      docker compose --env-file "$ENV_SEALED" -f "$COMPOSE_SEALED" -p "$PROJECT" \
      up -d --wait --wait-timeout "$COMPOSE_WAIT_TIMEOUT_SECONDS"
    DATABASE_URL="$DATABASE_URL_VALUE" "$PREFLIGHT" \
      --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" --phase full
    ;;
  down)
    "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" --phase pre
    validate_compose_config
    strip_docker_env timeout \
      --signal=TERM --kill-after="${COMPOSE_KILL_AFTER_SECONDS}s" \
      "${COMPOSE_TIMEOUT_SECONDS}s" \
      docker compose --env-file "$ENV_SEALED" -f "$COMPOSE_SEALED" -p "$PROJECT" \
      down -v --remove-orphans
    ;;
esac
