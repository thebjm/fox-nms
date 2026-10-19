#!/usr/bin/env bash
# NMS Stage 11 isolated test-environment preflight (fail-closed, no bypass).
#
# Phases:
#   --phase pre   Environment/compose files exist; URL + expected values
#                 aligned; shell/libpq/Docker overrides rejected; approved
#                 local Docker context verified. No DB access.
#   --phase full  pre + Compose host-port publication check + live
#                 current_database() identity check.
#
# Protects the shared resources: nms_test, port 55433, nms-db-test,
# nms-pgdata-test, docker-compose.db-test.yml. Passwords are never printed.
# Any refusal exits 2 before any migration/test command can run.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="$ROOT/.env.stage11-test"
COMPOSE_FILE="$ROOT/docker-compose.stage11-test.yml"
PHASE="full"

EXPECTED_DB="nms_stage11_test"
EXPECTED_PORT="55434"
EXPECTED_PROJECT="nms-stage11-test"
ALLOWED_HOSTS="localhost 127.0.0.1"

while [ $# -gt 0 ]; do
  case "$1" in
    --env-file)     ENV_FILE="$2"; shift 2 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --phase)        PHASE="$2"; shift 2 ;;
    *) echo "stage11-preflight: unknown argument: $1" >&2; exit 2 ;;
  esac
done

refuse() { echo "stage11-preflight: refused: $1" >&2; exit 2; }

[ "$PHASE" = "pre" ] || [ "$PHASE" = "full" ] || refuse "invalid phase '$PHASE'"
[ -f "$ENV_FILE" ] || refuse "missing env file $ENV_FILE (copy .env.stage11-test.example)"
[ -f "$COMPOSE_FILE" ] || refuse "missing compose file $COMPOSE_FILE"

echo "stage11-preflight: phase=$PHASE"

# ---------------------------------------------------------------- denylist
deny_re='nms_test|55433|nms-db-test|nms-pgdata-test|docker-compose\.db-test\.yml'
deny_hits="$(grep -vE '^[[:space:]]*#' "$ENV_FILE" | grep -nE "$deny_re" || true)"
if [ -n "$deny_hits" ]; then
  echo "$deny_hits" >&2
  refuse "env file references protected shared resources"
fi
deny_hits="$(grep -vE '^[[:space:]]*#' "$COMPOSE_FILE" | grep -nE "$deny_re" || true)"
if [ -n "$deny_hits" ]; then
  echo "$deny_hits" >&2
  refuse "compose file references protected shared resources"
fi

# ---------------------------------------------------------------- shell overrides
declare -A PRE=()
for v in DATABASE_URL POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB \
         STAGE11_POSTGRES_PORT STAGE11_EXPECTED_DB STAGE11_EXPECTED_PORT; do
  PRE[$v]="${!v:-}"
done
for v in PGHOST PGPORT PGDATABASE PGUSER PGSERVICE PGSERVICEFILE PGOPTIONS; do
  [ -z "${!v:-}" ] || refuse "libpq override $v is set (unset it)"
done
[ -z "${DOCKER_HOST:-}" ]       || refuse "DOCKER_HOST is set (unset it)"
[ -z "${DOCKER_CONTEXT:-}" ]    || refuse "DOCKER_CONTEXT is set (unset it)"
[ -z "${DOCKER_TLS_VERIFY:-}" ] || refuse "DOCKER_TLS_VERIFY is set (unset it)"
[ -z "${DOCKER_CERT_PATH:-}" ]  || refuse "DOCKER_CERT_PATH is set (unset it)"

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

for v in "${!PRE[@]}"; do
  if [ -n "${PRE[$v]}" ] && [ "${PRE[$v]}" != "${!v:-}" ]; then
    refuse "environment variable $v conflicts with $ENV_FILE"
  fi
done
if [ "$PHASE" = "full" ] && [ -z "${PRE[DATABASE_URL]}" ]; then
  refuse "DATABASE_URL is not exported; run: set -a; . ./.env.stage11-test; set +a"
fi

for v in DATABASE_URL POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB \
         STAGE11_POSTGRES_PORT STAGE11_EXPECTED_DB STAGE11_EXPECTED_PORT; do
  [ -n "${!v:-}" ] || refuse "$v missing from $ENV_FILE"
done

# ---------------------------------------------------------------- URL parse
url_re='^postgres(ql)?://([^:/@]+):([^@]*)@([^:/@]+):([0-9]+)/([^/?]+)$'
[[ "$DATABASE_URL" =~ $url_re ]] || refuse "malformed DATABASE_URL"
url_user="${BASH_REMATCH[2]}"
url_pass="${BASH_REMATCH[3]}"
url_host="${BASH_REMATCH[4]}"
url_port="${BASH_REMATCH[5]}"
url_db="${BASH_REMATCH[6]}"

case " $ALLOWED_HOSTS " in
  *" $url_host "*) : ;;
  *) refuse "DATABASE_URL host is not an approved local endpoint" ;;
esac
[ "$url_port" = "$EXPECTED_PORT" ] || refuse "DATABASE_URL host port must be $EXPECTED_PORT"
[ "$url_db" = "$EXPECTED_DB" ]     || refuse "DATABASE_URL database must be $EXPECTED_DB"
[ "$url_db" != "nms_test" ]        || refuse "protected database nms_test"
[ "$url_port" != "55433" ]         || refuse "protected port 55433"
[ "$STAGE11_EXPECTED_DB" = "$EXPECTED_DB" ]     || refuse "STAGE11_EXPECTED_DB mismatch"
[ "$STAGE11_EXPECTED_PORT" = "$EXPECTED_PORT" ] || refuse "STAGE11_EXPECTED_PORT mismatch"
[ "$STAGE11_POSTGRES_PORT" = "$EXPECTED_PORT" ] || refuse "STAGE11_POSTGRES_PORT mismatch"
[ "$POSTGRES_DB" = "$EXPECTED_DB" ]             || refuse "POSTGRES_DB mismatch"
[ "$url_port" = "$STAGE11_EXPECTED_PORT" ]      || refuse "URL port != STAGE11_EXPECTED_PORT"
[ "$url_db" = "$STAGE11_EXPECTED_DB" ]          || refuse "URL database != STAGE11_EXPECTED_DB"
[ "$url_user" = "$POSTGRES_USER" ]              || refuse "URL user != POSTGRES_USER"
[ "$url_pass" = "$POSTGRES_PASSWORD" ]          || refuse "URL password != POSTGRES_PASSWORD"
case "$url_pass" in
  *[!A-Za-z0-9._~-]*) refuse "URL password uses reserved characters; strict in-memory comparison refused" ;;
esac

# ---------------------------------------------------------------- docker engine
command -v docker >/dev/null 2>&1 || refuse "docker CLI not found"
ctx="$(docker context show 2>/dev/null || true)"
[ "$ctx" = "default" ] || refuse "Docker context '$ctx' is not the approved local context 'default'"

# ---------------------------------------------------------------- full phase
if [ "$PHASE" = "full" ]; then
  pub="$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" -p "$EXPECTED_PROJECT" \
          port db-stage11 5432 2>/dev/null || true)"
  [ -n "$pub" ] || refuse "cannot resolve db-stage11 published port (isolated stack not up?)"
  case "$pub" in
    *":$EXPECTED_PORT") : ;;
    *) refuse "published port does not end with :$EXPECTED_PORT" ;;
  esac

  PSQL_DEFAULT="psql"
  if ! command -v psql >/dev/null 2>&1; then
    PSQL_DEFAULT="$ROOT/db/scripts/psql-docker.sh"
  fi
  PSQL_CMD="${PSQL_CMD:-$PSQL_DEFAULT}"
  ident=""
  for attempt in 1 2 3; do
    ident="$("$PSQL_CMD" "$DATABASE_URL" -tA -c \
             "SELECT current_database() || '|' || inet_server_port()" 2>/dev/null || true)"
    [ -n "$ident" ] && break
    [ "$attempt" -lt 3 ] && sleep 2
  done
  [ -n "$ident" ] || refuse "live connection check failed"
  live_db="${ident%%|*}"
  live_port="${ident##*|}"
  [ "$live_db" = "$EXPECTED_DB" ] || refuse "live current_database() is not $EXPECTED_DB"
  echo "stage11-preflight: live database=$live_db container_side_port=$live_port (informational)"
fi

echo "stage11-preflight: OK ($PHASE)"
