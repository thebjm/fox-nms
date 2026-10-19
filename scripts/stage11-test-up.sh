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
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV="${STAGE11_ENV_FILE:-$ROOT/.env.stage11-test}"
COMPOSE="$ROOT/docker-compose.stage11-test.yml"
PREFLIGHT="$ROOT/db/scripts/stage11-preflight.sh"
PROJECT="nms-stage11-test"

cmd="${1:-}"
shift || true

strip_docker_env() {
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH \
      -u COMPOSE_PROJECT_NAME "$@"
}

case "$cmd" in
  up)
    "$PREFLIGHT" --env-file "$ENV" --phase pre
    set -a
    # shellcheck disable=SC1090
    . "$ENV"
    set +a
    strip_docker_env docker compose --env-file "$ENV" -f "$COMPOSE" -p "$PROJECT" up -d --wait
    "$PREFLIGHT" --env-file "$ENV" --phase full
    ;;
  down)
    "$PREFLIGHT" --env-file "$ENV" --phase pre
    set -a
    # shellcheck disable=SC1090
    . "$ENV"
    set +a
    strip_docker_env docker compose --env-file "$ENV" -f "$COMPOSE" -p "$PROJECT" down -v --remove-orphans
    ;;
  *)
    echo "usage: scripts/stage11-test-up.sh {up|down}" >&2
    exit 2
    ;;
esac
