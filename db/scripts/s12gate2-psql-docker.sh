#!/usr/bin/env bash
set -euo pipefail

IMAGE="timescale/timescaledb:2.15.3-pg16"
IMAGE_REPO="timescale/timescaledb"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PATH="$SAFE_PATH"
umask 077

refuse() {
  echo "s12gate2 psql wrapper: $*" >&2
  exit 1
}

if [ -n "${DOCKER_HOST+x}" ]; then
  refuse "DOCKER_HOST override is not allowed"
fi
if [ -n "${DOCKER_CONFIG+x}" ]; then
  refuse "DOCKER_CONFIG override is not allowed"
fi
if [ -n "${DOCKER_CONTEXT+x}" ] && [ "$DOCKER_CONTEXT" != "default" ]; then
  refuse "Docker context must be default"
fi

DOCKER="$(command -v docker)" || refuse "docker is unavailable"
case "$DOCKER" in
  /usr/bin/docker|/usr/local/bin/docker) : ;;
  *) refuse "docker must resolve to /usr/bin/docker or /usr/local/bin/docker" ;;
esac
[ -x "$DOCKER" ] || refuse "docker is not executable"
[ "$("$DOCKER" context show)" = "default" ] || refuse "Docker context must be default"

for key in PGHOST PGPORT PGUSER PGDATABASE PGPASSFILE PGSSLMODE PGCONNECT_TIMEOUT; do
  [ -n "${!key:-}" ] || refuse "$key is required"
done

[ "$PGHOST" = "127.0.0.1" ] || refuse "PGHOST must be the isolated loopback target"
[ "$PGPORT" = "55437" ] || refuse "PGPORT must be 55437"
[ "$PGUSER" = "nms_s12gate2" ] || refuse "PGUSER must be nms_s12gate2"
[ "$PGDATABASE" = "nms_s12gate2" ] || refuse "PGDATABASE must be nms_s12gate2"
[ "$PGSSLMODE" = "disable" ] || refuse "PGSSLMODE must be disable"
[ "$PGCONNECT_TIMEOUT" = "5" ] || refuse "PGCONNECT_TIMEOUT must be 5"

case "$PGPASSFILE" in
  /*) : ;;
  *) refuse "PGPASSFILE must be an absolute path" ;;
esac
[ -f "$PGPASSFILE" ] && [ ! -L "$PGPASSFILE" ] || refuse "PGPASSFILE must be a regular non-symlink file"
[ "$(stat -c '%u' -- "$PGPASSFILE")" = "$(id -u)" ] || refuse "PGPASSFILE owner mismatch"
passfile_mode="$(stat -c '%a' -- "$PGPASSFILE")"
passfile_perm=$((8#$passfile_mode))
(( (passfile_perm & 63) == 0 )) || refuse "PGPASSFILE mode is too broad"

validate_sql_file() {
  local file="$1"
  case "$file" in
    /*) : ;;
    *) refuse "psql -f path must be absolute" ;;
  esac
  [ -f "$file" ] && [ ! -L "$file" ] || refuse "psql -f path must be a regular non-symlink file"
  [ "$(stat -c '%u' -- "$file")" = "$(id -u)" ] || refuse "psql -f path owner mismatch"
  local mode
  mode="$(stat -c '%a' -- "$file")"
  local perm
  perm=$((8#$mode))
  (( (perm & 22) == 0 )) || refuse "psql -f path is group/world writable"
  if grep -Eq '^[[:space:]]*\\' -- "$file"; then
    refuse "psql meta-command files are not supported"
  fi
}

declare -a psql_args=()
declare -a mounts=()
mounts+=(--mount "type=bind,src=$PGPASSFILE,dst=$PGPASSFILE,readonly")
have_command=0
have_file=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    -X|-w|-tA)
      psql_args+=("$1")
      shift
      ;;
    -v)
      [ "$#" -ge 2 ] || refuse "-v requires a value"
      [ "$2" = "ON_ERROR_STOP=1" ] || refuse "only -v ON_ERROR_STOP=1 is supported"
      psql_args+=("-v" "$2")
      shift 2
      ;;
    -h)
      [ "$#" -ge 2 ] || refuse "-h requires a value"
      [ "$2" = "$PGHOST" ] || refuse "-h must match PGHOST"
      psql_args+=("-h" "$2")
      shift 2
      ;;
    -p)
      [ "$#" -ge 2 ] || refuse "-p requires a value"
      [ "$2" = "$PGPORT" ] || refuse "-p must match PGPORT"
      psql_args+=("-p" "$2")
      shift 2
      ;;
    -U)
      [ "$#" -ge 2 ] || refuse "-U requires a value"
      [ "$2" = "$PGUSER" ] || refuse "-U must match PGUSER"
      psql_args+=("-U" "$2")
      shift 2
      ;;
    -d)
      [ "$#" -ge 2 ] || refuse "-d requires a value"
      [ "$2" = "$PGDATABASE" ] || refuse "-d must match PGDATABASE"
      psql_args+=("-d" "$2")
      shift 2
      ;;
    -F)
      [ "$#" -ge 2 ] || refuse "-F requires a value"
      [ "$2" = "|" ] || refuse "only pipe field separators are supported"
      psql_args+=("-F" "$2")
      shift 2
      ;;
    -c)
      [ "$#" -ge 2 ] || refuse "-c requires SQL"
      [ "$have_command" = 0 ] || refuse "multiple -c arguments are not supported"
      case "$2" in
        *\\*) refuse "psql meta-commands are not allowed in -c" ;;
      esac
      psql_args+=("-c" "$2")
      have_command=1
      shift 2
      ;;
    -f)
      [ "$#" -ge 2 ] || refuse "-f requires a path"
      [ "$have_file" = 0 ] || refuse "multiple -f arguments are not supported"
      validate_sql_file "$2"
      mounts+=(--mount "type=bind,src=$2,dst=$2,readonly")
      psql_args+=("-f" "$2")
      have_file=1
      shift 2
      ;;
    *)
      refuse "unsupported psql argument: $1"
      ;;
  esac
done

[ "$have_command" = 1 ] || [ "$have_file" = 1 ] || refuse "psql requires -c or -f"
[ "${#psql_args[@]}" -gt 0 ] || refuse "empty psql command"

image_id="$("$DOCKER" image inspect --format '{{.Id}}' "$IMAGE")" || refuse "expected psql image is unavailable"
case "$image_id" in
  sha256:*) : ;;
  *) refuse "unexpected psql image id" ;;
esac
digests="$("$DOCKER" image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$IMAGE")" \
  || refuse "cannot inspect psql image digests"
found_digest=0
while IFS= read -r digest; do
  case "$digest" in
    "$IMAGE_REPO"@sha256:*) found_digest=1 ;;
  esac
done <<< "$digests"
[ "$found_digest" = 1 ] || refuse "psql image lacks an expected repository digest"

exec "$DOCKER" run --rm --pull=never --network host \
  --user "$(id -u):$(id -g)" \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=16m \
  --cap-drop=ALL \
  --security-opt no-new-privileges \
  --pids-limit 64 \
  --memory 256m \
  --cpus 1 \
  --entrypoint psql \
  -e HOME=/tmp \
  -e PGHOST="$PGHOST" \
  -e PGPORT="$PGPORT" \
  -e PGUSER="$PGUSER" \
  -e PGDATABASE="$PGDATABASE" \
  -e PGPASSFILE="$PGPASSFILE" \
  -e PGSSLMODE="$PGSSLMODE" \
  -e PGCONNECT_TIMEOUT="$PGCONNECT_TIMEOUT" \
  "${mounts[@]}" \
  "$image_id" \
  "${psql_args[@]}"
