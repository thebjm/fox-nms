#!/usr/bin/env bash
# NMS Stage 12 isolated test-environment preflight (fail-closed, no bypass).
#
# Modes:
#   --mode initial         Refuse any pre-existing Stage 12 project, container,
#                          volume, or port. No database access.
#   --mode rerun           Verify the existing Stage 12 project, container,
#                          service, image, volume, labels, and published port.
#                          With --phase full, also verify live database identity.
#   --mode runner-failure  Require a valid approval file, first verify the main
#                          Stage 12 environment, then allow only
#                          nms_stage12_test_runner_fail. With --phase full,
#                          verify both live database identities.
#
# Phases:
#   --phase pre            Static/Docker identity checks only. No DB access.
#   --phase full           pre + live current_database() identity checks.
#
# Strict URL mode:
#   --strict-url           Require a non-empty inherited DATABASE_URL that
#                          exactly matches the safely parsed, validated Stage 12
#                          URL. Fail-closed; callers without the flag retain
#                          their existing behavior.
#
# Passwords, connection strings, approval-file contents, and env contents are
# never printed. Any refusal exits 2 before a migration or test command can run.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PATH="$SAFE_PATH"
export PATH
ENV_FILE="$ROOT/.env.stage12-test"
COMPOSE_YML="$ROOT/docker-compose.stage12-test.yml"
SHARED_VALIDATOR="$ROOT/db/tests/stage12_env.py"
SAFE_INPUT="$ROOT/db/tests/safe_input.py"
MODE=""
PHASE="full"
APPROVAL_FILE=""
STRICT_URL=0

EXPECTED_PROJECT="nms-stage12-test"
EXPECTED_SERVICE="db-stage12-test"
EXPECTED_CONTAINER="nms-db-stage12-test"
EXPECTED_DB="nms_stage12_test"
FAILURE_DB="nms_stage12_test_runner_fail"
EXPECTED_PORT="55436"
EXPECTED_VOLUME="nms-pgdata-stage12-test"
EXPECTED_VOLUME_LABEL="pgdata-stage12-test"
EXPECTED_IMAGE="timescale/timescaledb:2.15.3-pg16"
ALLOWED_HOSTS="localhost 127.0.0.1"
PROTECTED_PORTS=(55433 55434 55435 55437)
PROTECTED_CONTAINERS=(nms-db-test nms-db-stage11 nms-db-stage12 nms-db-s12gate2)

refuse() { echo "stage12-preflight: refused: $1" >&2; exit 2; }

UNSAFE_VARS=(
  DOCKER_HOST DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH DOCKER_CONFIG
  DOCKER_API_VERSION COMPOSE_PROJECT_NAME COMPOSE_FILE COMPOSE_PROFILES
  COMPOSE_ENV_FILES PGHOST PGHOSTADDR PGPORT PGDATABASE PGUSER PGPASSWORD PGSERVICE
  PGSERVICEFILE PGOPTIONS PGSSLMODE PGSSLCERT PGSSLKEY PGSSLROOTCERT
  PGPASSFILE PGCONNECT_TIMEOUT PGAPPNAME PGTARGETSESSIONATTRS
  PGCLIENTENCODING PGREQUIRESSL
)

SECRET_ENV_UNSET=()
for v in "${UNSAFE_VARS[@]}"; do
  SECRET_ENV_UNSET+=(-u "$v")
done
SECRET_ENV_UNSET+=(
  -u DATABASE_URL -u CALLER_DATABASE_URL
  -u STAGE12_MAIN_DATABASE_URL -u STAGE12_RUNNER_FAILURE_DATABASE_URL
  -u POSTGRES_PASSWORD
)

PASSFILE=""
PRIVATE_DIR=""
cleanup_passfile() {
  local status=$?
  [ -z "$PASSFILE" ] || rm -f -- "$PASSFILE" || true
  [ -z "$PRIVATE_DIR" ] || rm -rf -- "$PRIVATE_DIR" || true
  return "$status"
}
trap cleanup_passfile EXIT
trap 'cleanup_passfile || true; exit 130' INT
trap 'cleanup_passfile || true; exit 143' TERM

while [ $# -gt 0 ]; do
  case "$1" in
    --mode)
      [ $# -ge 2 ] || refuse "--mode requires a value"
      MODE="$2"
      shift 2
      ;;
    --phase)
      [ $# -ge 2 ] || refuse "--phase requires a value"
      PHASE="$2"
      shift 2
      ;;
    --env-file)
      [ $# -ge 2 ] || refuse "--env-file requires a value"
      ENV_FILE="$2"
      shift 2
      ;;
    --compose-file)
      [ $# -ge 2 ] || refuse "--compose-file requires a value"
      COMPOSE_YML="$2"
      shift 2
      ;;
    --approval-file)
      [ $# -ge 2 ] || refuse "--approval-file requires a value"
      APPROVAL_FILE="$2"
      shift 2
      ;;
    --strict-url)
      STRICT_URL=1
      shift
      ;;
    --help)
      sed -n '2,26p' "${BASH_SOURCE[0]}"
      exit 0
      ;;
    *)
      refuse "unknown argument: $1"
      ;;
  esac
done

[ -n "$MODE" ] || refuse "mode is required (initial|rerun|runner-failure)"
case "$MODE" in initial|rerun|runner-failure) : ;; *) refuse "invalid mode '$MODE'" ;; esac
case "$PHASE" in pre|full) : ;; *) refuse "invalid phase '$PHASE'" ;; esac
if [ -n "$APPROVAL_FILE" ] && [ "$MODE" != "runner-failure" ]; then
  refuse "--approval-file is only valid for runner-failure"
fi

command -v python3 >/dev/null 2>&1 || refuse "python3 is required for shared validation"

check_approval() {
  if [ -n "$APPROVAL_FILE" ]; then
    env "${SECRET_ENV_UNSET[@]}" python3 "$SHARED_VALIDATOR" --check-approval "$APPROVAL_FILE" >/dev/null ||
      refuse "runner-failure approval refused"
  else
    env "${SECRET_ENV_UNSET[@]}" python3 "$SHARED_VALIDATOR" --check-approval >/dev/null ||
      refuse "runner-failure approval refused"
  fi
}

[ -f "$SAFE_INPUT" ] || refuse "safe input helper is missing"
if [ "$MODE" = "runner-failure" ]; then
  check_approval
fi

PRIVATE_DIR="$(mktemp -d "$ROOT/.stage12-inputs-XXXXXX")" ||
  refuse "cannot create a private input directory"
chmod 700 "$PRIVATE_DIR" || refuse "cannot secure the private input directory"
env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" copy   --env "$ENV_FILE" --compose "$COMPOSE_YML" --out-dir "$PRIVATE_DIR" ||
  refuse "env or compose input failed safe validation"
ENV_FILE="$PRIVATE_DIR/env"
COMPOSE_YML="$PRIVATE_DIR/compose.yml"
env "${SECRET_ENV_UNSET[@]}" python3 "$SHARED_VALIDATOR" --validate-env "$ENV_FILE" >/dev/null ||
  refuse "env file failed shared validation"
env "${SECRET_ENV_UNSET[@]}" python3 "$SHARED_VALIDATOR" --validate-compose "$COMPOSE_YML" >/dev/null ||
  refuse "compose file failed shared semantic validation"

echo "stage12-preflight: mode=$MODE phase=$PHASE"

# The local env file must be ignored and must never be tracked.
if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git -C "$ROOT" check-ignore -q -- ".env.stage12-test" || refuse "env file is not gitignored"
  if git -C "$ROOT" ls-files --error-unmatch -- ".env.stage12-test" >/dev/null 2>&1; then
    refuse "env file is tracked (remove it from the index)"
  fi
fi

# ---------------------------------------------------------------- denylist
# Protected shared, Stage 11, and port-55435 probe resources. Delimiters keep
# the Stage 12 target names (for example nms-db-stage12-test) from matching.
DENY_RE='(^|[^A-Za-z0-9_-])(nms_test|nms-db-test|nms-pgdata-test|nms_stage11_test|nms-db-stage11|nms-pgdata-stage11|nms-stage11-test(_default)?|nms_stage12_probe|nms-db-stage12|nms-pgdata-stage12|nms-stage12-probe(_default)?|nms-s12gate2(_default)?|nms-db-s12gate2|nms-pgdata-s12gate2|nms_s12gate2(_default)?)([^A-Za-z0-9_-]|$)|(^|[^0-9])(55433|55434|55435|55437)([^0-9]|$)|docker-compose\.db-test\.yml|docker-compose\.stage11-test\.yml|docker-compose\.s12gate2\.yml'

scan_denylist() {
  local file="$1" out rc
  set +e
  out="$(grep -vE '^[[:space:]]*#' "$file" | grep -nE "$DENY_RE")"
  rc=$?
  set -e
  case "$rc" in
    0)
      out="$(printf '%s\n' "$out" | cut -d: -f1 | tr '\n' ' ')"
      refuse "$(basename "$file") references protected resources (line(s): $out)"
      ;;
    1) return 0 ;;
    *) refuse "cannot scan $(basename "$file") for protected resources" ;;
  esac
}

scan_denylist "$ENV_FILE"
scan_denylist "$COMPOSE_YML"

check_compose_identity() {
  local images password_items
  grep -qE '^name:[[:space:]]*"?nms-stage12-test"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose project name mismatch"
  grep -qE '^[[:space:]]+db-stage12-test:[[:space:]]*$' "$COMPOSE_YML" || refuse "compose service mismatch"
  grep -qE '^[[:space:]]+container_name:[[:space:]]*"?nms-db-stage12-test"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose container_name mismatch"
  images="$(awk '/^[[:space:]]+image:[[:space:]]*/ {n++} END {print n+0}' "$COMPOSE_YML")"
  [ "$images" = "1" ] || refuse "compose file must define exactly one image"
  grep -qE '^[[:space:]]+image:[[:space:]]*"?timescale/timescaledb:2.15.3-pg16"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose image mismatch"
  grep -qE '^[[:space:]]+pgdata-stage12-test:[[:space:]]*$' "$COMPOSE_YML" || refuse "compose volume key mismatch"
  grep -qE '^[[:space:]]+name:[[:space:]]*"?nms-pgdata-stage12-test"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose volume name mismatch"
  grep -qE 'com\.docker\.compose\.project:[[:space:]]*"?nms-stage12-test"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose project label mismatch"
  grep -qE 'com\.docker\.compose\.service:[[:space:]]*"?db-stage12-test"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose service label mismatch"
  grep -qE 'com\.docker\.compose\.volume:[[:space:]]*"?pgdata-stage12-test"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose volume label mismatch"
  grep -qE '^[[:space:]]+-[[:space:]]*"?127\.0\.0\.1:55436:5432"?[[:space:]]*$' "$COMPOSE_YML" || refuse "compose port must bind 127.0.0.1:55436"
  if grep -qE '0\.0\.0\.0|\[::\]' "$COMPOSE_YML"; then
    refuse "compose must not publish on a wildcard address"
  fi
  password_items="$(awk '/^[[:space:]]+POSTGRES_PASSWORD:/ {n++} END {print n+0}' "$COMPOSE_YML")"
  [ "$password_items" = "1" ] || refuse "compose must define exactly one POSTGRES_PASSWORD"
  grep -qF '${POSTGRES_PASSWORD:?set a unique non-placeholder POSTGRES_PASSWORD}' "$COMPOSE_YML" || refuse "compose POSTGRES_PASSWORD must be required"
  grep -qF '${POSTGRES_USER:?set POSTGRES_USER}' "$COMPOSE_YML" || refuse "compose POSTGRES_USER must be required"
  grep -qF '${POSTGRES_DB:?set POSTGRES_DB}' "$COMPOSE_YML" || refuse "compose POSTGRES_DB must be required"
  if grep -qF '${POSTGRES_PASSWORD:-' "$COMPOSE_YML" ||
     grep -qF '${POSTGRES_USER:-' "$COMPOSE_YML" ||
     grep -qF '${POSTGRES_DB:-' "$COMPOSE_YML"; then
    refuse "compose POSTGRES identity must not have fallbacks"
  fi
}

check_compose_identity

# ---------------------------------------------------------------- overrides
assert_no_unsafe_overrides() {
  local v
  for v in "${UNSAFE_VARS[@]}"; do
    [ -z "${!v:-}" ] || refuse "${v} is set (unset it)"
  done
}

assert_no_unsafe_overrides

unset CALLER_DATABASE_URL
CALLER_DATABASE_URL="${DATABASE_URL:-}"
export -n CALLER_DATABASE_URL
if [ "$STRICT_URL" -eq 1 ] && [ -z "$CALLER_DATABASE_URL" ]; then
  refuse "DATABASE_URL is not exported; export the validated Stage 12 value before running the migration runner"
fi

ENV_KEYS=(
  POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB
  STAGE12_POSTGRES_PORT STAGE12_EXPECTED_DB STAGE12_EXPECTED_PORT
  STAGE12_EXPECTED_PROJECT STAGE12_EXPECTED_SERVICE
  STAGE12_EXPECTED_CONTAINER STAGE12_EXPECTED_VOLUME
  STAGE12_EXPECTED_VOLUME_LABEL STAGE12_EXPECTED_IMAGE
  DATABASE_URL STAGE12_RUNNER_FAILURE_DATABASE_URL
)

for v in "${ENV_KEYS[@]}"; do
  unset "$v"
done
unset STAGE12_MAIN_DATABASE_URL

# Parse only allow-listed keys. This avoids executing env-file shell content and
# avoids accidental output of values.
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
  done < "$ENV_FILE"
}

load_env_file
assert_no_unsafe_overrides

for v in "${ENV_KEYS[@]}"; do
  [ -n "${!v:-}" ] || refuse "required key missing from env file"
done

assert_password_quality() {
  local password="$1" lower
  [ "${#password}" -ge 16 ] || refuse "POSTGRES_PASSWORD is too short"
  case "$password" in
    *[!A-Za-z0-9._~-]*) refuse "POSTGRES_PASSWORD uses reserved characters" ;;
  esac
  lower="${password,,}"
  case "$lower" in
    password|postgres|test|nms|stage12|stage12-test)
      refuse "POSTGRES_PASSWORD is a default placeholder" ;;
  esac
  case "$lower" in
    *change-me*|*change_me*|*changeme*|*placeholder*|*example*|*test-only*|*test_only*|*testonly*)
      refuse "POSTGRES_PASSWORD is a placeholder; generate a unique value" ;;
  esac
}

assert_password_quality "$POSTGRES_PASSWORD"

# ---------------------------------------------------------------- identity
[ "$STAGE12_EXPECTED_PROJECT" = "$EXPECTED_PROJECT" ] || refuse "STAGE12_EXPECTED_PROJECT mismatch"
[ "$STAGE12_EXPECTED_SERVICE" = "$EXPECTED_SERVICE" ] || refuse "STAGE12_EXPECTED_SERVICE mismatch"
[ "$STAGE12_EXPECTED_CONTAINER" = "$EXPECTED_CONTAINER" ] || refuse "STAGE12_EXPECTED_CONTAINER mismatch"
[ "$STAGE12_EXPECTED_DB" = "$EXPECTED_DB" ] || refuse "STAGE12_EXPECTED_DB mismatch"
[ "$STAGE12_EXPECTED_PORT" = "$EXPECTED_PORT" ] || refuse "STAGE12_EXPECTED_PORT mismatch"
[ "$STAGE12_POSTGRES_PORT" = "$EXPECTED_PORT" ] || refuse "STAGE12_POSTGRES_PORT mismatch"
[ "$STAGE12_EXPECTED_VOLUME" = "$EXPECTED_VOLUME" ] || refuse "STAGE12_EXPECTED_VOLUME mismatch"
[ "$STAGE12_EXPECTED_VOLUME_LABEL" = "$EXPECTED_VOLUME_LABEL" ] || refuse "STAGE12_EXPECTED_VOLUME_LABEL mismatch"
[ "$STAGE12_EXPECTED_IMAGE" = "$EXPECTED_IMAGE" ] || refuse "STAGE12_EXPECTED_IMAGE mismatch"
[ "$POSTGRES_DB" = "$EXPECTED_DB" ] || refuse "POSTGRES_DB mismatch"

# ---------------------------------------------------------------- URL parse
parse_url() {
  local url="$1" label="$2"
  local url_re='^postgres(ql)?://([^:/@]+):([^@]*)@([^:/@]+):([0-9]+)/([^/?]+)$'
  [[ "$url" =~ $url_re ]] || refuse "$label is malformed"
  P_USER="${BASH_REMATCH[2]}"
  P_PASS="${BASH_REMATCH[3]}"
  P_HOST="${BASH_REMATCH[4]}"
  P_PORT="${BASH_REMATCH[5]}"
  P_DB="${BASH_REMATCH[6]}"
  case " $ALLOWED_HOSTS " in
    *" $P_HOST "*) : ;;
    *) refuse "$label host is not an approved local endpoint" ;;
  esac
  [ "$P_PORT" = "$EXPECTED_PORT" ] || refuse "$label port must be $EXPECTED_PORT"
  [ "$P_USER" = "$POSTGRES_USER" ] || refuse "$label user != POSTGRES_USER"
  [ "$P_PASS" = "$POSTGRES_PASSWORD" ] || refuse "$label password != POSTGRES_PASSWORD"
  case "$P_PASS" in
    *[!A-Za-z0-9._~-]*) refuse "$label password uses reserved characters; strict comparison refused" ;;
  esac
}

parse_url "$DATABASE_URL" "DATABASE_URL"
[ "$P_DB" = "$EXPECTED_DB" ] || refuse "DATABASE_URL database must be $EXPECTED_DB"
if [ "$STRICT_URL" -eq 1 ] && [ "$CALLER_DATABASE_URL" != "$DATABASE_URL" ]; then
  refuse "caller DATABASE_URL does not match the validated Stage 12 environment configuration"
fi

# ---------------------------------------------------------------- Docker
command -v docker >/dev/null 2>&1 || refuse "docker CLI not found"
ctx="$(env "${SECRET_ENV_UNSET[@]}" docker context show 2>/dev/null)" || refuse "cannot determine the Docker context"
[ "$ctx" = "default" ] || refuse "Docker context '$ctx' is not the approved local context 'default'"
env "${SECRET_ENV_UNSET[@]}" docker info >/dev/null 2>&1 || refuse "Docker daemon is unavailable"
env "${SECRET_ENV_UNSET[@]}" docker compose version >/dev/null 2>&1 || refuse "docker compose is unavailable"
echo "stage12-preflight: docker_context=$ctx compose_project=$EXPECTED_PROJECT"

port_listening() {
  local port="$1" out status
  if command -v ss >/dev/null 2>&1; then
    if ! out="$(ss -H -ltn "sport = :$port" 2>&1)"; then
      refuse "cannot inspect host port $port with ss"
    fi
    if grep -q '[^[:space:]]' <<<"$out"; then
      return 0
    fi
    return 1
  fi
  if command -v lsof >/dev/null 2>&1; then
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
      return 0
    else
      status=$?
    fi
    case "$status" in
      1) return 1 ;;
      *) refuse "cannot inspect host port $port with lsof" ;;
    esac
  fi
  refuse "cannot verify host port $port (ss/lsof unavailable)"
}

docker_resource_exists() {
  local kind="$1" name="$2" out rc lower
  set +e
  out="$(env "${SECRET_ENV_UNSET[@]}" docker "$kind" inspect "$name" 2>&1)"
  rc=$?
  set -e
  if [ "$rc" -eq 0 ]; then
    return 0
  fi
  if [ "$rc" -eq 1 ]; then
    lower="${out,,}"
    case "$kind" in
      container)
        case "$lower" in
          *"no such container"*|*"no such object"*) return 1 ;;
        esac
        ;;
      volume)
        case "$lower" in
          *"no such volume"*|*"no such object"*) return 1 ;;
        esac
        ;;
      network)
        case "$lower" in
          *"no such network"*|*"no such object"*|*"not found"*) return 1 ;;
        esac
        ;;
    esac
  fi
  refuse "cannot inspect $kind $name (Docker error)"
}

docker_list_ids() {
  local out rc
  set +e
  out="$(env "${SECRET_ENV_UNSET[@]}" docker "$@" 2>/dev/null)"
  rc=$?
  set -e
  [ "$rc" -eq 0 ] || refuse "Docker list command failed"
  printf '%s' "$out"
}

docker_field() {
  local label="$1" format="$2"
  shift 2
  local out rc
  set +e
  out="$(env "${SECRET_ENV_UNSET[@]}" "$@" --format "$format" 2>/dev/null)"
  rc=$?
  set -e
  [ "$rc" -eq 0 ] || refuse "cannot read $label (Docker error)"
  printf '%s' "$out"
}

check_protected_resources() {
  local port name running
  for port in "${PROTECTED_PORTS[@]}"; do
    if port_listening "$port"; then
      refuse "protected host port $port has a listener"
    fi
  done
  for name in "${PROTECTED_CONTAINERS[@]}"; do
    if docker_resource_exists container "$name"; then
      running="$(docker_field "container $name state" '{{.State.Running}}' docker inspect "$name")"
      if [ "$running" = "true" ]; then
        refuse "protected container $name is running"
      fi
    fi
  done
}

check_initial() {
  if port_listening "$EXPECTED_PORT"; then
    refuse "host port $EXPECTED_PORT is already in use"
  fi
  if docker_resource_exists volume "$EXPECTED_VOLUME"; then
    refuse "target volume $EXPECTED_VOLUME already exists"
  fi
  if docker_resource_exists container "$EXPECTED_CONTAINER"; then
    refuse "target container $EXPECTED_CONTAINER already exists"
  fi
  local ids
  ids="$(docker_list_ids ps -a --filter "label=com.docker.compose.project=$EXPECTED_PROJECT" -q)"
  [ -z "$ids" ] || refuse "target Compose project already has containers"
  ids="$(docker_list_ids volume ls --filter "label=com.docker.compose.project=$EXPECTED_PROJECT" -q)"
  [ -z "$ids" ] || refuse "target Compose project already has volumes"
  ids="$(docker_list_ids network ls --filter "label=com.docker.compose.project=$EXPECTED_PROJECT" -q)"
  [ -z "$ids" ] || refuse "target Compose project already has networks"
}

check_rerun_identity() {
  docker_resource_exists container "$EXPECTED_CONTAINER" || refuse "target container is missing"
  local name project service image running label nets pub rc mount
  name="$(docker_field "container name" '{{.Name}}' docker inspect "$EXPECTED_CONTAINER")"
  [ "$name" = "/$EXPECTED_CONTAINER" ] || refuse "container name mismatch"
  project="$(docker_field "container project label" '{{ index .Config.Labels "com.docker.compose.project" }}' docker inspect "$EXPECTED_CONTAINER")"
  [ "$project" = "$EXPECTED_PROJECT" ] || refuse "container project label mismatch"
  service="$(docker_field "container service label" '{{ index .Config.Labels "com.docker.compose.service" }}' docker inspect "$EXPECTED_CONTAINER")"
  [ "$service" = "$EXPECTED_SERVICE" ] || refuse "container service label mismatch"
  image="$(docker_field "container image" '{{.Config.Image}}' docker inspect "$EXPECTED_CONTAINER")"
  [ "$image" = "$EXPECTED_IMAGE" ] || refuse "container image mismatch"
  mount="$(docker_field "container data volume" '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' docker inspect "$EXPECTED_CONTAINER")"
  [ "$mount" = "$EXPECTED_VOLUME" ] || refuse "container data volume mismatch"
  running="$(docker_field "container state" '{{.State.Running}}' docker inspect "$EXPECTED_CONTAINER")"
  if [ "$PHASE" = "full" ] || [ "$MODE" = "runner-failure" ]; then
    [ "$running" = "true" ] || refuse "target container is not running"
  fi

  docker_resource_exists volume "$EXPECTED_VOLUME" || refuse "target volume is missing"
  project="$(docker_field "volume project label" '{{ index .Labels "com.docker.compose.project" }}' docker volume inspect "$EXPECTED_VOLUME")"
  [ "$project" = "$EXPECTED_PROJECT" ] || refuse "volume project label mismatch"
  label="$(docker_field "volume label" '{{ index .Labels "com.docker.compose.volume" }}' docker volume inspect "$EXPECTED_VOLUME")"
  [ "$label" = "$EXPECTED_VOLUME_LABEL" ] || refuse "volume label mismatch"

  nets="$(docker_list_ids network ls --filter "label=com.docker.compose.project=$EXPECTED_PROJECT" -q)"
  [ -n "$nets" ] || refuse "target Compose project network is missing"

  set +e
  pub="$(env "${SECRET_ENV_UNSET[@]}" docker compose --env-file "$ENV_FILE" -f "$COMPOSE_YML" -p "$EXPECTED_PROJECT" \
         port "$EXPECTED_SERVICE" 5432 2>/dev/null)"
  rc=$?
  set -e
  [ "$rc" -eq 0 ] || refuse "cannot resolve the published database port (Compose error)"
  [ -n "$pub" ] || refuse "cannot resolve the published database port"
  [ "$pub" = "127.0.0.1:$EXPECTED_PORT" ] || refuse "published port must bind 127.0.0.1:$EXPECTED_PORT"
  if grep -qE ':(55433|55434|55435|55437)$' <<<"$pub"; then
    refuse "published port is a protected resource"
  fi
}

check_live_db() {
  local want_db="$1" label="$2" url="$3"
  local ident live_db live_port attempt rc
  python3 -B -c 'import psycopg' >/dev/null 2>&1 ||
    refuse "$label live check requires psycopg; refusing to create a container"
  if [ -z "$PASSFILE" ]; then
    PASSFILE="$(mktemp "$ROOT/.stage12-pgpass-XXXXXX")" ||
      refuse "$label live credential setup failed"
    chmod 600 "$PASSFILE" ||
      refuse "$label live credential setup failed"
  fi
  if ! printf '%s' "$url" |
       env "${SECRET_ENV_UNSET[@]}" python3 -B \
         "$ROOT/db/tests/stage12_passfile.py" \
         --url-stdin --out "$PASSFILE" >/dev/null; then
    refuse "$label live credential setup failed"
  fi
  [ -s "$PASSFILE" ] || refuse "$label live credential setup failed"
  [ "$(stat -c '%a' -- "$PASSFILE")" = "600" ] ||
    refuse "$label live credential setup failed"
  ident=""
  for attempt in 1 2 3; do
    set +e
    ident="$(env "${SECRET_ENV_UNSET[@]}" \
             PGHOST="$P_HOST" PGPORT="$P_PORT" PGDATABASE="$want_db" \
             PGUSER="$P_USER" PGPASSFILE="$PASSFILE" PGCONNECT_TIMEOUT=5 \
             python3 "$SHARED_VALIDATOR" --check-live-db "$want_db" 2>/dev/null)"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ] && [ -n "$ident" ]; then
      break
    fi
    if [ "$attempt" -lt 3 ]; then
      sleep 2
    fi
  done
  [ -n "$ident" ] || refuse "$label live connection check failed"
  live_db="${ident%%|*}"
  live_port="${ident##*|}"
  [ "$live_db" = "$want_db" ] || refuse "$label live current_database() mismatch"
  case "$live_port" in
    ''|*[!0-9]*) refuse "$label live server port is invalid" ;;
  esac
  echo "stage12-preflight: live database=$live_db container_side_port=$live_port (informational)"
}

check_runner_failure() {
  parse_url "$STAGE12_RUNNER_FAILURE_DATABASE_URL" "runner-failure DATABASE_URL"
  [ "$P_DB" = "$FAILURE_DB" ] || refuse "runner-failure target must be $FAILURE_DB"
  [ "$STAGE12_RUNNER_FAILURE_DATABASE_URL" != "$DATABASE_URL" ] || refuse "runner-failure target must not be the main database"
  if [ "$PHASE" = "full" ]; then
    check_live_db "$FAILURE_DB" "runner-failure database" "$STAGE12_RUNNER_FAILURE_DATABASE_URL"
  fi
}

check_protected_resources

case "$MODE" in
  initial)
    check_initial
    echo "stage12-preflight: OK (initial, no database access)"
    ;;
  rerun)
    check_rerun_identity
    if [ "$PHASE" = "full" ]; then
      check_live_db "$EXPECTED_DB" "main database" "$DATABASE_URL"
    fi
    echo "stage12-preflight: OK ($PHASE)"
    ;;
  runner-failure)
    check_rerun_identity
    if [ "$PHASE" = "full" ]; then
      check_live_db "$EXPECTED_DB" "main database" "$DATABASE_URL"
    fi
    check_runner_failure
    echo "stage12-preflight: OK (runner-failure, $PHASE)"
    ;;
esac
