#!/usr/bin/env bash
# NMS Stage 11 isolated test-environment preflight (fail-closed, no bypass).
#
# Phases:
#   --phase pre   Safe env/compose parsing, identity checks, shell/libpq/Docker
#                 override rejection, and approved local Docker context checks.
#                 No DB access.
#   --phase full  pre + container/compose identity + live current_database()
#                 identity check using a mode-0600 passfile and password-free
#                 psql conninfo.
#
# Protects the shared resources: nms_test, port 55433, nms-db-test,
# nms-pgdata-test, docker-compose.db-test.yml, and the Stage 12/Gate 2
# resources, including their actual Compose networks and probe resources.
# Inputs are copied into a private 0700 directory before any check, so a
# repository-path replacement cannot change what is validated or started.
# Passwords, connection strings, and env contents are never printed. Any
# refusal exits 2 before a migration or test command can run.
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PATH="$SAFE_PATH"
export PATH
SAFE_INPUT="$ROOT/db/tests/safe_input.py"
INTERNAL_ENV_FILE="$ROOT/.env.stage11-test"
INTERNAL_COMPOSE_FILE="$ROOT/docker-compose.stage11-test.yml"
PHASE="full"

EXPECTED_DB="nms_stage11_test"
EXPECTED_PORT="55434"
EXPECTED_PROJECT="nms-stage11-test"
EXPECTED_SERVICE="db-stage11"
EXPECTED_CONTAINER="nms-db-stage11"
EXPECTED_VOLUME="nms-pgdata-stage11"
EXPECTED_VOLUME_LABEL="pgdata-stage11"
EXPECTED_IMAGE="timescale/timescaledb:2.15.3-pg16"
EXPECTED_CONTAINER_PORT="5432"
ALLOWED_HOSTS="localhost 127.0.0.1"
DOCKER_TIMEOUT_SECONDS=30
DOCKER_KILL_AFTER_SECONDS=5
PSQL_TIMEOUT_SECONDS=15

ENV_KEYS=(
  DATABASE_URL
  POSTGRES_USER
  POSTGRES_PASSWORD
  POSTGRES_DB
  STAGE11_POSTGRES_PORT
  STAGE11_EXPECTED_DB
  STAGE11_EXPECTED_PORT
)

UNSAFE_VARS=(
  DOCKER_HOST DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH DOCKER_CONFIG
  DOCKER_API_VERSION COMPOSE_PROJECT_NAME COMPOSE_FILE COMPOSE_PROFILES
  COMPOSE_ENV_FILES PGHOST PGHOSTADDR PGPORT PGDATABASE PGUSER PGPASSWORD PGSERVICE
  PGSERVICEFILE PGOPTIONS PGSSLMODE PGSSLCERT PGSSLKEY PGSSLROOTCERT
  PGPASSFILE PGCONNECT_TIMEOUT PGAPPNAME PGTARGETSESSIONATTRS
  PGCLIENTENCODING PGREQUIRESSL
)

refuse() { echo "stage11-preflight: refused: $1" >&2; exit 2; }

PASSFILE=""
PRIVATE_DIR=""
cleanup() {
  local status=$?
  [ -z "$PASSFILE" ] || rm -f -- "$PASSFILE" || true
  [ -z "$PRIVATE_DIR" ] || rm -rf -- "$PRIVATE_DIR" || true
  return "$status"
}
trap cleanup EXIT
trap 'cleanup || true; exit 130' INT
trap 'cleanup || true; exit 143' TERM

while [ $# -gt 0 ]; do
  case "$1" in
    --env-file)
      [ $# -ge 2 ] || refuse "--env-file requires a value"
      INTERNAL_ENV_FILE="$2"
      shift 2
      ;;
    --compose-file)
      [ $# -ge 2 ] || refuse "--compose-file requires a value"
      INTERNAL_COMPOSE_FILE="$2"
      shift 2
      ;;
    --phase)
      [ $# -ge 2 ] || refuse "--phase requires a value"
      PHASE="$2"
      shift 2
      ;;
    --help)
      sed -n '2,28p' "${BASH_SOURCE[0]}"
      exit 0
      ;;
    *)
      refuse "unknown argument: $1"
      ;;
  esac
done

[ "$PHASE" = "pre" ] || [ "$PHASE" = "full" ] || refuse "invalid phase '$PHASE'"

command -v python3 >/dev/null 2>&1 || refuse "python3 is required for safe input validation"
[ -f "$SAFE_INPUT" ] || refuse "safe input helper is missing"
PRIVATE_DIR="$(mktemp -d "$ROOT/.stage11-inputs-XXXXXX")" ||
  refuse "cannot create a private input directory"
chmod 700 "$PRIVATE_DIR" || refuse "cannot secure the private input directory"
env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" copy \
  --env "$INTERNAL_ENV_FILE" --compose "$INTERNAL_COMPOSE_FILE" --out-dir "$PRIVATE_DIR" ||
  refuse "env or compose input failed safe validation"
INTERNAL_ENV_FILE="$PRIVATE_DIR/env"
INTERNAL_COMPOSE_FILE="$PRIVATE_DIR/compose.yml"

echo "stage11-preflight: phase=$PHASE"

# ---------------------------------------------------------------- denylist
# Protected shared, Stage 12, and Gate 2 resources. Only line numbers are
# reported. Keep the delimiters so Stage 11 target names do not match.
DENY_RE='(^|[^A-Za-z0-9_-])(nms_test|nms-db-test|nms-pgdata-test|nms_stage12_test(_runner_fail)?|nms_stage12_probe|nms-db-stage12(-probe|-test)?|nms-pgdata-stage12(-probe|-test)?|nms-stage12-test(_default)?|nms-stage12-probe(_default)?|nms-s12gate2(_default)?|nms-db-s12gate2|nms-pgdata-s12gate2|nms_s12gate2(_default)?)([^A-Za-z0-9_-]|$)|(^|[^0-9])(55433|55435|55436|55437)([^0-9]|$)|docker-compose\.db-test\.yml|docker-compose\.stage12-test\.yml|docker-compose\.s12gate2\.yml'

scan_denylist() {
  local file="$1" out rc
  set +e
  out="$(grep -nE "$DENY_RE" "$file")"
  rc=$?
  set -e
  case "$rc" in
    0) : ;;
    1) return 0 ;;
    *) refuse "cannot scan $(basename "$file") for protected resources" ;;
  esac
  out="$(printf '%s\n' "$out" | grep -vE '^[0-9]+:[[:space:]]*#')" || true
  [ -n "$out" ] || return 0
  out="$(printf '%s\n' "$out" | cut -d: -f1 | tr '\n' ' ')"
  refuse "$(basename "$file") references protected resources (line(s): $out)"
}

scan_denylist "$INTERNAL_ENV_FILE"
scan_denylist "$INTERNAL_COMPOSE_FILE"

env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" \
  validate-stage11-compose --path "$INTERNAL_COMPOSE_FILE" ||
  refuse "compose file failed semantic validation"

env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" \
  validate-stage11-env --path "$INTERNAL_ENV_FILE" >/dev/null 2>&1 ||
  refuse "env file failed Stage 11 credential validation"

# ---------------------------------------------------------------- overrides
declare -A PRE=()
for v in "${ENV_KEYS[@]}"; do
  PRE[$v]="${!v:-}"
done
for v in "${UNSAFE_VARS[@]}"; do
  [ -z "${!v:-}" ] || refuse "${v} is set (unset it)"
done

# The env file is data, never shell code. Values are parsed into local shell
# variables and are not exported to child processes.
for v in "${ENV_KEYS[@]}"; do
  unset "$v"
done

load_env_file() {
  local line key value
  declare -A seen=()
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    [ -z "$line" ] && continue
    case "$line" in \#*) continue ;; esac
    case "$line" in *=*) : ;; *) refuse "malformed line in env file" ;; esac
    key="${line%%=*}"
    value="${line#*=}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || refuse "malformed key in env file"
    case " ${ENV_KEYS[*]} " in
      *" $key "*) : ;;
      *) refuse "unexpected key in env file" ;;
    esac
    [ -z "${seen[$key]+x}" ] || refuse "duplicate key in env file"
    seen[$key]=1
    printf -v "$key" '%s' "$value"
  done < "$INTERNAL_ENV_FILE"
}

load_env_file

for v in "${ENV_KEYS[@]}"; do
  [ -n "${!v:-}" ] || refuse "$v missing from $INTERNAL_ENV_FILE"
done

for v in "${ENV_KEYS[@]}"; do
  if [ -n "${PRE[$v]}" ] && [ "${PRE[$v]}" != "${!v:-}" ]; then
    refuse "environment variable $v conflicts with $INTERNAL_ENV_FILE"
  fi
done
if [ "$PHASE" = "full" ] && [ -z "${PRE[DATABASE_URL]}" ]; then
  refuse "DATABASE_URL is not exported; export the validated Stage 11 value before running the migration runner"
fi

SECRET_ENV_UNSET=()
for v in "${UNSAFE_VARS[@]}"; do
  SECRET_ENV_UNSET+=(-u "$v")
done
for v in "${ENV_KEYS[@]}"; do
  SECRET_ENV_UNSET+=(-u "$v")
done
SECRET_ENV_UNSET+=(
  -u CALLER_DATABASE_URL
  -u STAGE12_MAIN_DATABASE_URL
  -u STAGE12_RUNNER_FAILURE_DATABASE_URL
  -u DOCKER_AUTH_CONFIG
)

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
command -v timeout >/dev/null 2>&1 || refuse "timeout is required for bounded Docker checks"
docker_bounded() {
  env "${SECRET_ENV_UNSET[@]}" timeout \
    --signal=TERM --kill-after="${DOCKER_KILL_AFTER_SECONDS}s" \
    "${DOCKER_TIMEOUT_SECONDS}s" docker "$@"
}
ctx="$(docker_bounded context show 2>/dev/null)" ||
  refuse "cannot determine the Docker context"
[ "$ctx" = "default" ] || refuse "Docker context '$ctx' is not the approved local context 'default'"
docker_bounded info >/dev/null 2>&1 ||
  refuse "Docker daemon is unavailable"
docker_bounded compose version >/dev/null 2>&1 ||
  refuse "docker compose is unavailable"

# ---------------------------------------------------------------- full phase
docker_inspect_field() {
  local kind="$1" label="$2" format="$3" name="$4" out rc
  set +e
  out="$(docker_bounded "$kind" inspect --format "$format" "$name" 2>/dev/null)"
  rc=$?
  set -e
  [ "$rc" -eq 0 ] || refuse "cannot inspect $label (Docker error)"
  printf '%s' "$out"
}

check_container_identity() {
  local name project service image mount running volume_project volume_label
  name="$(docker_inspect_field container "container name" '{{.Name}}' "$EXPECTED_CONTAINER")"
  [ "$name" = "/$EXPECTED_CONTAINER" ] || refuse "container name mismatch"
  project="$(docker_inspect_field container "container project label" '{{ index .Config.Labels "com.docker.compose.project" }}' "$EXPECTED_CONTAINER")"
  [ "$project" = "$EXPECTED_PROJECT" ] || refuse "container project label mismatch"
  service="$(docker_inspect_field container "container service label" '{{ index .Config.Labels "com.docker.compose.service" }}' "$EXPECTED_CONTAINER")"
  [ "$service" = "$EXPECTED_SERVICE" ] || refuse "container service label mismatch"
  image="$(docker_inspect_field container "container image" '{{.Config.Image}}' "$EXPECTED_CONTAINER")"
  [ "$image" = "$EXPECTED_IMAGE" ] || refuse "container image mismatch"
  mount="$(docker_inspect_field container "container data volume" '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$EXPECTED_CONTAINER")"
  [ "$mount" = "$EXPECTED_VOLUME" ] || refuse "container data volume mismatch"
  running="$(docker_inspect_field container "container state" '{{.State.Running}}' "$EXPECTED_CONTAINER")"
  [ "$running" = "true" ] || refuse "target container is not running"

  volume_project="$(docker_inspect_field volume "volume project label" '{{ index .Labels "com.docker.compose.project" }}' "$EXPECTED_VOLUME")"
  [ "$volume_project" = "$EXPECTED_PROJECT" ] || refuse "volume project label mismatch"
  volume_label="$(docker_inspect_field volume "volume label" '{{ index .Labels "com.docker.compose.volume" }}' "$EXPECTED_VOLUME")"
  [ "$volume_label" = "$EXPECTED_VOLUME_LABEL" ] || refuse "volume label mismatch"
}

if [ "$PHASE" = "full" ]; then
  set +e
  pub="$(docker_bounded compose --env-file "$INTERNAL_ENV_FILE" -f "$INTERNAL_COMPOSE_FILE" -p "$EXPECTED_PROJECT" \
          port "$EXPECTED_SERVICE" 5432 2>/dev/null)"
  pub_rc=$?
  set -e
  [ "$pub_rc" -eq 0 ] || refuse "cannot resolve the published database port (Compose error)"
  [ "$pub" = "127.0.0.1:$EXPECTED_PORT" ] ||
    refuse "published port must bind 127.0.0.1:$EXPECTED_PORT"
  if printf '%s\n' "$pub" | grep -qE ':(55433|55435|55436|55437)$'; then
    refuse "published port is a protected resource"
  fi

  check_container_identity

  command -v psql >/dev/null 2>&1 ||
    refuse "local psql is required for the live identity check"
  PSQL_BIN="$(command -v psql)"
  case "$PSQL_BIN" in
    /*) : ;;
    *) refuse "local psql path is not absolute" ;;
  esac
  [ -x "$PSQL_BIN" ] || refuse "local psql is not executable"

  PASSFILE="$(mktemp "$ROOT/.stage11-pgpass-XXXXXX")" ||
    refuse "live credential setup failed"
  chmod 600 "$PASSFILE" ||
    refuse "live credential setup failed"
  if ! PSQL_CONNINFO="$(
    printf '%s' "$DATABASE_URL" |
      env "${SECRET_ENV_UNSET[@]}" python3 -B \
        "$ROOT/db/tests/stage12_passfile.py" \
        --url-stdin --out "$PASSFILE" --conninfo
  )"; then
    refuse "live credential setup failed"
  fi
  [ -n "${PSQL_CONNINFO:-}" ] || refuse "live credential setup failed"
  [ -s "$PASSFILE" ] || refuse "live credential setup failed"
  [ "$(stat -c '%a' -- "$PASSFILE")" = "600" ] ||
    refuse "live credential setup failed"
  PSQL_CONNINFO="$PSQL_CONNINFO connect_timeout=5 application_name='nms-stage11-preflight'"

  ident=""
  rc=0
  for attempt in 1 2 3; do
    set +e
    ident="$(env "${SECRET_ENV_UNSET[@]}" \
      PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=5000" \
      timeout --signal=TERM --kill-after=2s "${PSQL_TIMEOUT_SECONDS}s" \
      "$PSQL_BIN" "$PSQL_CONNINFO" -X -q -tA -w -v ON_ERROR_STOP=1 \
      -c "SELECT current_database() || '|' || inet_server_port() || '|' || current_setting('transaction_read_only')" 2>/dev/null)"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ] && [ -n "$ident" ]; then
      break
    fi
    if [ "$attempt" -lt 3 ]; then
      sleep 2
    fi
  done
  [ "$rc" -eq 0 ] || refuse "live connection check failed"
  [ -n "$ident" ] || refuse "live connection check failed"
  case "$ident" in
    *$'\n'*) refuse "live connection check returned unexpected output" ;;
  esac
  live_db=""
  live_port=""
  live_ro=""
  live_extra=""
  IFS='|' read -r live_db live_port live_ro live_extra <<< "$ident"
  [ -z "${live_extra:-}" ] || refuse "live connection check returned unexpected output"
  [ -n "$live_db" ] && [ -n "$live_port" ] && [ -n "$live_ro" ] ||
    refuse "live connection check returned incomplete output"
  [ "$live_db" = "$EXPECTED_DB" ] || refuse "live current_database() is not $EXPECTED_DB"
  [ "$live_port" = "$EXPECTED_CONTAINER_PORT" ] ||
    refuse "live server port is not $EXPECTED_CONTAINER_PORT"
  [ "$live_ro" = "on" ] || refuse "live transaction is not read-only"
  echo "stage11-preflight: live database=$live_db container_side_port=$live_port (informational)"
fi

echo "stage11-preflight: OK ($PHASE)"
