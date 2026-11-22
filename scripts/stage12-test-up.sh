#!/usr/bin/env bash
# Stage 12 isolated environment control. ONLY uniquely named Stage 12
# resources: project nms-stage12-test, container nms-db-stage12-test, volume
# nms-pgdata-stage12-test, compose file docker-compose.stage12-test.yml.
# Never touches shared, Stage 11, or probe resources.
#
# Usage:
#   scripts/stage12-test-up.sh init            # preflight(initial) -> start -> rerun(full)
#   scripts/stage12-test-up.sh rerun           # preflight(rerun, full); no creation
#   scripts/stage12-test-up.sh down            # preflight(rerun, pre) -> scoped teardown
#   scripts/stage12-test-up.sh runner-failure [--approval-file PATH]
#                                              # approval gate -> preflight(runner-failure, full)
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PATH="$SAFE_PATH"
export PATH
ENV="$ROOT/.env.stage12-test"
COMPOSE="$ROOT/docker-compose.stage12-test.yml"
PREFLIGHT="$ROOT/db/scripts/stage12-preflight.sh"
SHARED_VALIDATOR="$ROOT/db/tests/stage12_env.py"
SAFE_INPUT="$ROOT/db/tests/safe_input.py"
PROJECT="nms-stage12-test"
APPROVAL_FILE=""
ENV_KEYS=(
  POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB
  STAGE12_POSTGRES_PORT STAGE12_EXPECTED_DB STAGE12_EXPECTED_PORT
  STAGE12_EXPECTED_PROJECT STAGE12_EXPECTED_SERVICE
  STAGE12_EXPECTED_CONTAINER STAGE12_EXPECTED_VOLUME
  STAGE12_EXPECTED_VOLUME_LABEL STAGE12_EXPECTED_IMAGE
  DATABASE_URL STAGE12_RUNNER_FAILURE_DATABASE_URL
)

PRIVATE_DIR=""
cleanup() {
  local status=$?
  [ -z "$PRIVATE_DIR" ] || rm -rf -- "$PRIVATE_DIR" || true
  return "$status"
}
trap cleanup EXIT
trap 'cleanup || true; exit 130' INT
trap 'cleanup || true; exit 143' TERM

fail() { echo "stage12-test-up: refused: $1" >&2; exit 2; }
usage() {
  echo "usage: scripts/stage12-test-up.sh {init|rerun|down|runner-failure [--approval-file PATH]}" >&2
  exit 2
}

validate_env_file_safety() {
  local path="$1" uid mode kind mode_oct
  [ -e "$path" ] || fail "missing env file; copy .env.stage12-test.example"
  if [ -L "$path" ]; then
    fail "env file must not be a symlink"
  fi
  kind="$(stat -c '%F' -- "$path")" || fail "cannot inspect env file type"
  [ "$kind" = "regular file" ] || fail "env file must be a regular file"
  uid="$(stat -c '%u' -- "$path")" || fail "cannot inspect env file owner"
  [ "$uid" = "$(id -u)" ] || fail "env file owner is not the effective user"
  mode="$(stat -c '%a' -- "$path")" || fail "cannot inspect env file mode"
  mode_oct=$((8#$mode))
  (( (mode_oct & 63) == 0 )) || fail "env file permissions must be 0600 or stricter"
  (( (mode_oct & 256) != 0 )) || fail "env file must be readable by its owner"
}

# The env file is data, never shell code. Values stay local to this parser and
# are not exported; Compose receives the file explicitly via --env-file.
load_env_file() {
  local line key value password lower
  declare -A seen=()
  declare -A values=()

  while IFS= read -r line || [ -n "$line" ]; do
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    [ -z "$line" ] && continue
    case "$line" in \#*) continue ;; esac
    case "$line" in *=*) : ;; *) fail "malformed line in env file" ;; esac
    key="${line%%=*}"
    value="${line#*=}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || fail "malformed key in env file"
    case " ${ENV_KEYS[*]} " in
      *" $key "*) : ;;
      *) fail "unexpected key in env file" ;;
    esac
    [ -z "${seen[$key]+x}" ] || fail "duplicate key in env file"
    seen[$key]=1
    values[$key]="$value"
  done < "$ENV_SEALED"

  for key in "${ENV_KEYS[@]}"; do
    [ -n "${values[$key]:-}" ] || fail "required key missing from env file"
  done

  password="${values[POSTGRES_PASSWORD]}"
  lower="${password,,}"
  [ "${#password}" -ge 16 ] || fail "POSTGRES_PASSWORD is too short"
  case "$password" in
    *[!A-Za-z0-9._~-]*) fail "POSTGRES_PASSWORD uses reserved characters" ;;
  esac
  case "$lower" in
    password|postgres|test|nms|stage12|stage12-test)
      fail "POSTGRES_PASSWORD is a default placeholder" ;;
  esac
  case "$lower" in
    *change-me*|*change_me*|*changeme*|*placeholder*|*example*|*test-only*|*test_only*|*testonly*)
      fail "POSTGRES_PASSWORD is a placeholder; generate a unique value" ;;
  esac
}

strip_docker_env() {
  local v
  local -a unsets=()
  for v in "${ENV_KEYS[@]}"; do
    unsets+=(-u "$v")
  done
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH \
      -u DOCKER_CONFIG -u DOCKER_API_VERSION -u COMPOSE_PROJECT_NAME \
      -u COMPOSE_FILE -u COMPOSE_PROFILES -u COMPOSE_ENV_FILES \
      -u STAGE12_MAIN_DATABASE_URL "${unsets[@]}" "$@"
}

cmd="${1:-}"
[ -n "$cmd" ] || usage
shift

case "$cmd" in
  init|rerun|down)
    [ "$#" -eq 0 ] || fail "unexpected argument for $cmd"
    ;;
  runner-failure)
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --approval-file)
          [ "$#" -ge 2 ] || fail "--approval-file requires a value"
          [ -z "$APPROVAL_FILE" ] || fail "duplicate --approval-file"
          APPROVAL_FILE="$2"
          shift 2
          ;;
        *)
          fail "unexpected argument for runner-failure: $1"
          ;;
      esac
    done
    ;;
  *)
    usage
    ;;
esac

command -v python3 >/dev/null 2>&1 || fail "python3 is required"
[ -f "$SAFE_INPUT" ] || fail "safe input helper is missing"
PRIVATE_DIR="$(mktemp -d "$ROOT/.stage12-inputs-XXXXXX")" ||
  fail "cannot create a private input directory"
chmod 700 "$PRIVATE_DIR" || fail "cannot secure the private input directory"
env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" copy \
  --env "$ENV" --compose "$COMPOSE" --out-dir "$PRIVATE_DIR" ||
  fail "env or compose input failed safe validation"
ENV_SEALED="$PRIVATE_DIR/env"
COMPOSE_SEALED="$PRIVATE_DIR/compose.yml"
validate_env_file_safety "$ENV_SEALED"
env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SHARED_VALIDATOR" \
  --validate-env "$ENV_SEALED" >/dev/null ||
  fail "env file failed shared validation"
env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SHARED_VALIDATOR" \
  --validate-compose "$COMPOSE_SEALED" >/dev/null ||
  fail "compose file failed shared semantic validation"
load_env_file

if [ "$cmd" = "runner-failure" ]; then
  if [ -n "$APPROVAL_FILE" ]; then
    env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SHARED_VALIDATOR" \
      --check-approval "$APPROVAL_FILE" >/dev/null ||
      fail "runner-failure approval refused"
  else
    env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SHARED_VALIDATOR" \
      --check-approval >/dev/null ||
      fail "runner-failure approval refused"
  fi
fi

case "$cmd" in
  init)
    "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" \
      --mode initial --phase pre
    strip_docker_env docker compose --env-file "$ENV_SEALED" -f "$COMPOSE_SEALED" \
      -p "$PROJECT" up -d --wait
    if ! "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" \
      --mode rerun --phase full; then
      echo "stage12-test-up: init started the Stage 12 stack but live validation failed." >&2
      echo "stage12-test-up: resources were intentionally left in place; inspect the failure," >&2
      echo "stage12-test-up: then tear down explicitly with: scripts/stage12-test-up.sh down" >&2
      exit 2
    fi
    ;;
  rerun)
    "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" \
      --mode rerun --phase full
    ;;
  down)
    "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" \
      --mode rerun --phase pre
    strip_docker_env docker compose --env-file "$ENV_SEALED" -f "$COMPOSE_SEALED" \
      -p "$PROJECT" down -v --remove-orphans
    ;;
  runner-failure)
    if [ -n "$APPROVAL_FILE" ]; then
      "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" \
        --mode runner-failure --phase full --approval-file "$APPROVAL_FILE"
    else
      "$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" \
        --mode runner-failure --phase full
    fi
    ;;
esac
