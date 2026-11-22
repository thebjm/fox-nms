#!/usr/bin/env bash
# psql via pinned Timescale image for hosts without a local psql binary.
# Gate 3B-2 hardening: UID:GID, fixed docker, passfile validation, safe args.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# Fixed docker executable – no override allowed
DOCKER_BIN="/usr/bin/docker"
if [[ ! -x "$DOCKER_BIN" ]]; then
  echo "psql-docker: docker binary not found at $DOCKER_BIN" >&2
  exit 2
fi

# Reject unsafe docker environment overrides
for var in DOCKER_HOST DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH DOCKER_CONFIG; do
  if [[ -n "${!var-}" ]]; then
    echo "psql-docker: refuse unsafe environment $var" >&2
    exit 2
  fi
done

# Require valid PGPASSFILE
: "${PGPASSFILE:?psql-docker: PGPASSFILE is required}"
if [[ "$PGPASSFILE" != /* ]]; then
  echo "psql-docker: PGPASSFILE must be absolute" >&2
  exit 2
fi
# Identity recheck immediately before execution
passfile_ok() {
  local f="$1"
  [[ -f "$f" ]] || return 1
  [[ ! -L "$f" ]] || return 1
  local owner mode links
  owner=$(stat -c '%u' "$f") || return 1
  [[ "$owner" == "$(id -u)" ]] || return 1
  mode=$(stat -c '%a' "$f") || return 1
  # mode 0600 or stricter -> octal <=600
  if (( 8#$mode > 0600 )); then
    return 1
  fi
  links=$(stat -c '%h' "$f") || return 1
  [[ "$links" == "1" ]] || return 1
  return 0
}
if ! passfile_ok "$PGPASSFILE"; then
  echo "psql-docker: PGPASSFILE validation failed" >&2
  exit 2
fi
PASSFILE_DEV_INODE=$(stat -c '%d %i' "$PGPASSFILE")

# Caller UID:GID
UID_NUM=$(id -u)
GID_NUM=$(id -g)

# Sanitize environment – never expose DATABASE_URL or PGPASSWORD
unset DATABASE_URL PGPASSWORD

# Safe argument parsing
SAFE_ARGS=()
parse_next=0
while [[ $# -gt 0 ]]; do
  arg="$1"
  shift
  if [[ $parse_next -eq 1 ]]; then
    SAFE_ARGS+=("$arg")
    parse_next=0
    continue
  fi
  case "$arg" in
    -c)
      SAFE_ARGS+=("-c")
      parse_next=1
      ;;
    -f)
      SAFE_ARGS+=("-f")
      parse_next=1
      ;;
    -v)
      SAFE_ARGS+=("-v")
      parse_next=1
      ;;
    -F)
      SAFE_ARGS+=("-F")
      parse_next=1
      ;;
    -X)
      SAFE_ARGS+=("-X")
      ;;
    -tA|-At)
      SAFE_ARGS+=("$arg")
      ;;
    -t)
      SAFE_ARGS+=("-t")
      ;;
    -A)
      SAFE_ARGS+=("-A")
      ;;
    --*)
      echo "psql-docker: refuse unsupported option $arg" >&2
      exit 2
      ;;
    -*)
      # reject complex combined flags
      echo "psql-docker: refuse unsupported flag $arg" >&2
      exit 2
      ;;
    *)
      SAFE_ARGS+=("$arg")
      ;;
  esac
done

# Validate -f paths are absolute and within repo, with identity checks
sql_file_ok() {
  local f="$1"
  [[ "$f" == /* ]] || return 1
  # Resolve symlinks and .. components
  local real
  real=$(readlink -f "$f") || return 1
  case "$real" in
    "$ROOT"/*) ;;
    *) return 1 ;;
  esac
  [[ -f "$real" ]] || return 1
  [[ ! -L "$f" ]] || return 1
  local owner mode links
  owner=$(stat -c '%u' "$real") || return 1
  [[ "$owner" == "$(id -u)" ]] || return 1
  mode=$(stat -c '%a' "$real") || return 1
  # allow up to 0644 for SQL files
  if (( 8#$mode > 0644 )); then
    return 1
  fi
  links=$(stat -c '%h' "$real") || return 1
  [[ "$links" == "1" ]] || return 1
  return 0
}

args_i=0
while [[ $args_i -lt ${#SAFE_ARGS[@]} ]]; do
  if [[ "${SAFE_ARGS[$args_i]}" == "-f" ]]; then
    fpath="${SAFE_ARGS[$((args_i+1))]}"
    [[ "$fpath" == /* ]] || { echo "psql-docker: -f path not absolute" >&2; exit 2; }
    if ! sql_file_ok "$fpath"; then
      echo "psql-docker: -f file unsafe or outside repo" >&2
      exit 2
    fi
  fi
  if [[ "${SAFE_ARGS[$args_i]}" == "-v" ]]; then
    val="${SAFE_ARGS[$((args_i+1))]}"
    [[ "$val" == ON_ERROR_STOP=* ]] || { echo "psql-docker: -v value not allowed" >&2; exit 2; }
  fi
  args_i=$((args_i+1))
done

# Re-check passfile immediately before execution with identity
if ! passfile_ok "$PGPASSFILE"; then
  echo "psql-docker: PGPASSFILE validation failed on final check" >&2
  exit 2
fi
CURRENT_DEV_INODE=$(stat -c '%d %i' "$PGPASSFILE")
if [[ "$CURRENT_DEV_INODE" != "$PASSFILE_DEV_INODE" ]]; then
  echo "psql-docker: PGPASSFILE identity changed" >&2
  exit 2
fi

IMAGE="timescale/timescaledb:2.15.3-pg16"

# Execute with hardened docker options
# Preserve exit status through cleanup
set +e
env -i PATH="$PATH" HOME="${HOME:-/}" PGPASSFILE="$PGPASSFILE" \
  "$DOCKER_BIN" run --rm \
  --pull=never \
  --network host \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  --cap-drop=ALL \
  --security-opt no-new-privileges \
  --user "${UID_NUM}:${GID_NUM}" \
  -v "${ROOT}:${ROOT}:ro" \
  -v "${PGPASSFILE}:${PGPASSFILE}:ro" \
  -e PGPASSFILE \
  "$IMAGE" \
  psql "${SAFE_ARGS[@]}"
status=$?
set -e
exit "$status"
