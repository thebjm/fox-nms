#!/usr/bin/env bash
# Stage 12 isolated A/B schema-preparation preflight – read-only, fail-closed
# Targets iso-a / iso-b only. No database mutation. No secrets printed.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PATH="$SAFE_PATH"
export PATH

refuse() {
  echo "stage12-iso-preflight: refused: $1" >&2
  exit 2
}

TARGET=""
while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ $# -ge 2 ] || refuse "--target requires a value"
      TARGET="$2"
      shift 2
      ;;
    --help)
      sed -n '1,10p' "$0"
      exit 0
      ;;
    *)
      refuse "unknown argument: $1"
      ;;
  esac
done

[ -n "$TARGET" ] || refuse "target is required: iso-a|iso-b"
case "$TARGET" in
  iso-a|iso-b) : ;;
  *) refuse "invalid target '$TARGET'" ;;
esac

case "$TARGET" in
  iso-a)
    EXPECTED_PROJECT="nms-stage12-iso-a"
    EXPECTED_SERVICE="db-stage12-iso-a"
    EXPECTED_CONTAINER="nms-db-stage12-iso-a"
    EXPECTED_DB="nms_stage12_iso_a"
    EXPECTED_PORT="55436"
    EXPECTED_VOLUME="nms-pgdata-stage12-iso-a"
    COMPOSE_FILE="docker-compose.stage12-iso-a.yml"
    ;;
  iso-b)
    EXPECTED_PROJECT="nms-stage12-iso-b"
    EXPECTED_SERVICE="db-stage12-iso-b"
    EXPECTED_CONTAINER="nms-db-stage12-iso-b"
    EXPECTED_DB="nms_stage12_iso_b"
    EXPECTED_PORT="55437"
    EXPECTED_VOLUME="nms-pgdata-stage12-iso-b"
    COMPOSE_FILE="docker-compose.stage12-iso-b.yml"
    ;;
esac

command -v docker >/dev/null 2>&1 || refuse "docker CLI not found"
ctx="$(docker context show 2>/dev/null)" || refuse "cannot determine Docker context"
[ "$ctx" = "default" ] || refuse "Docker context '$ctx' is not 'default'"
docker info >/dev/null 2>&1 || refuse "Docker daemon unavailable"
docker compose version >/dev/null 2>&1 || refuse "docker compose unavailable"

# Container existence and identity
if ! docker container inspect "$EXPECTED_CONTAINER" >/dev/null 2>&1; then
  refuse "target container $EXPECTED_CONTAINER missing"
fi

name="$(docker inspect -f '{{.Name}}' "$EXPECTED_CONTAINER")"
[ "$name" = "/$EXPECTED_CONTAINER" ] || refuse "container name mismatch"

project_label="$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "$EXPECTED_CONTAINER")"
[ "$project_label" = "$EXPECTED_PROJECT" ] || refuse "container project label mismatch"

service_label="$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.service" }}' "$EXPECTED_CONTAINER")"
[ "$service_label" = "$EXPECTED_SERVICE" ] || refuse "container service label mismatch"

image="$(docker inspect -f '{{.Config.Image}}' "$EXPECTED_CONTAINER")"
[ "$image" = "timescale/timescaledb:2.15.3-pg16" ] || refuse "container image mismatch"

mount_name="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$EXPECTED_CONTAINER")"
[ "$mount_name" = "$EXPECTED_VOLUME" ] || refuse "container volume mismatch"

mount_dest="$(docker inspect -f '{{range .Mounts}}{{if eq .Name "'"$EXPECTED_VOLUME"'" }}{{.Destination}}{{end}}{{end}}' "$EXPECTED_CONTAINER")"
[ "$mount_dest" = "/var/lib/postgresql/data" ] || refuse "container volume mount destination mismatch"

running="$(docker inspect -f '{{.State.Running}}' "$EXPECTED_CONTAINER")"
[ "$running" = "true" ] || refuse "target container is not running"

health="$(docker inspect -f '{{.State.Health.Status}}' "$EXPECTED_CONTAINER" 2>/dev/null || true)"
if [ -n "$health" ]; then
  [ "$health" = "healthy" ] || refuse "target container health not healthy: $health"
fi

# Volume identity
if ! docker volume inspect "$EXPECTED_VOLUME" >/dev/null 2>&1; then
  refuse "target volume $EXPECTED_VOLUME missing"
fi

# Published port mapping check – must be 127.0.0.1:EXPECTED_PORT → container 5432
port_line="$(docker inspect -f '{{range $p, $conf := .NetworkSettings.Ports}}{{$p}} {{if $conf}}{{range $conf}}{{$.Name}} {{$p}} {{.HostIp}} {{.HostPort}}{{end}}{{end}}{{end}}' "$EXPECTED_CONTAINER" 2>/dev/null || true)"
# Extract host IP and host port for 0.0.0.0:5432 or 127.0.0.1:5432 mapping
host_ip="$(docker inspect -f '{{range $p, $conf := .NetworkSettings.Ports}}{{if eq $p "5432/tcp"}}{{range $conf}}{{.HostIp}}{{end}}{{end}}{{end}}' "$EXPECTED_CONTAINER")"
host_port="$(docker inspect -f '{{range $p, $conf := .NetworkSettings.Ports}}{{if eq $p "5432/tcp"}}{{range $conf}}{{.HostPort}}{{end}}{{end}}{{end}}' "$EXPECTED_CONTAINER")"
[ -n "$host_ip" ] || refuse "container port 5432/tcp not published"
[ -n "$host_port" ] || refuse "container port 5432/tcp host port missing"
[ "$host_ip" = "127.0.0.1" ] || refuse "container port published on unexpected host IP $host_ip"
[ "$host_port" = "$EXPECTED_PORT" ] || refuse "container port published on unexpected host port $host_port"

# Host listener sanity check
if command -v ss >/dev/null 2>&1; then
  if ! ss -H -ltn "sport = :$EXPECTED_PORT" | grep -q ":$EXPECTED_PORT"; then
    refuse "expected host port $EXPECTED_PORT not listening"
  fi
else
  refuse "cannot verify host port $EXPECTED_PORT listener"
fi

# Protected resources
PROTECTED_PORTS=(55433 55434 55435)
for p in "${PROTECTED_PORTS[@]}"; do
  if command -v ss >/dev/null 2>&1 && ss -H -ltn "sport = :$p" | grep -q ":$p"; then
    refuse "protected host port $p has a listener"
  fi
done

# Compose file existence and basic content verification
COMPOSE_PATH="$ROOT/$COMPOSE_FILE"
if [ ! -f "$COMPOSE_PATH" ]; then
  refuse "compose file $COMPOSE_FILE missing"
fi
grep -q "com.docker.compose.project" <<<"$COMPOSE_FILE" || true
# Verify compose file contains expected project, service, image, port and volume
grep -q "$EXPECTED_PROJECT" "$COMPOSE_PATH" || refuse "compose file missing expected project"
grep -q "$EXPECTED_SERVICE" "$COMPOSE_PATH" || refuse "compose file missing expected service"
grep -q "timescale/timescaledb:2.15.3-pg16" "$COMPOSE_PATH" || refuse "compose file missing expected image"
grep -q "$EXPECTED_PORT" "$COMPOSE_PATH" || refuse "compose file missing expected host port"
grep -q "$EXPECTED_VOLUME" "$COMPOSE_PATH" || refuse "compose file missing expected volume"

# Credential presence check without exposing values
[ -n "${POSTGRES_USER:-}" ] || refuse "POSTGRES_USER not set"
[ -n "${POSTGRES_PASSWORD:-}" ] || refuse "POSTGRES_PASSWORD not set"

# Secure libpq passfile for container-local psql identity verification
PASSFILE="$(mktemp "$ROOT/.stage12-preflight-pgpass-XXXXXX")"
chmod 600 "$PASSFILE"
# Ensure the passfile is removed even on early exit
cleanup_passfile() {
  rm -f -- "$PASSFILE" 2>/dev/null || true
}
trap cleanup_passfile EXIT

# Build a DATABASE_URL for the container-internal connection and write a mode-0600 passfile
# Host is localhost inside the container, port 5432, database EXPECTED_DB
# Use the established stage12_passfile helper to create a secure passfile without exposing the password
url="postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:5432/${EXPECTED_DB}"
# Create passfile via helper reading URL from stdin
if ! printf '%s' "$url" | python3 -B "$ROOT/db/tests/stage12_passfile.py" --url-stdin --out "$PASSFILE" >/dev/null 2>&1; then
  refuse "cannot create secure passfile for database identity check"
fi

# Copy passfile into the container for the psql session
container_passfile="/tmp/.pgpass-preflight"
docker cp "$PASSFILE" "$EXPECTED_CONTAINER:$container_passfile" >/dev/null 2>&1 || refuse "cannot copy passfile into container"
# Ensure the copied file is mode 0600 inside the container
docker exec "$EXPECTED_CONTAINER" bash -c "chmod 600 '$container_passfile'" >/dev/null 2>&1 || refuse "cannot set passfile permissions in container"

# Live database identity verification – read-only, using passfile
db_name="$EXPECTED_DB"
db_check="$(docker exec "$EXPECTED_CONTAINER" bash -c "PGPASSFILE='$container_passfile' PGHOST=localhost PGPORT=5432 PGUSER='$POSTGRES_USER' PGDATABASE='$db_name' psql -Atc \"SELECT current_database();\"" 2>/dev/null)" || refuse "cannot connect to target database $db_name for identity check"
[ "$db_check" = "$db_name" ] || refuse "database identity mismatch: expected $db_name got $db_check"

# Remove container passfile after check
docker exec "$EXPECTED_CONTAINER" bash -c "rm -f '$container_passfile'" >/dev/null 2>&1 || true

echo "stage12-iso-preflight: OK target=$TARGET project=$EXPECTED_PROJECT container=$EXPECTED_CONTAINER port=$EXPECTED_PORT"
