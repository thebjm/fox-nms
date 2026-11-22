#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${S12GATE2_ENV_FILE:-$ROOT/.env.s12gate2}"
COMPOSE="$ROOT/docker-compose.s12gate2.yml"
PROJECT="nms-s12gate2"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
GUARD="$ROOT/db/tests/s12gate2_guard.py"
PROBE="$ROOT/db/tests/s12gate2_probe.py"
MIGRATE="$ROOT/db/scripts/s12gate2-migrate.sh"
ENV_HELPER="$ROOT/db/tests/s12gate2_env.py"

refuse() { echo "s12gate2: $*" >&2; exit 1; }

for key in PYTHON PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONINSPECT PYTHONUSERBASE PYTHONSAFEPATH; do
  [ -z "${!key+x}" ] || refuse "inherited $key override is not allowed"
done
export PATH="$SAFE_PATH"
PYTHON="/usr/bin/python3"
[ -x "$PYTHON" ] || PYTHON="/usr/local/bin/python3"
[ -x "$PYTHON" ] || refuse "python3 is unavailable at the approved path"
unset PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONINSPECT PYTHONUSERBASE PYTHONSAFEPATH
usage() {
  cat >&2 <<'EOF'
usage:
  scripts/s12gate2-run.sh init
  scripts/s12gate2-run.sh probe --evidence-dir /absolute/path
  scripts/s12gate2-run.sh capture --evidence-dir /absolute/path
  scripts/s12gate2-run.sh down --evidence-dir /absolute/path
  scripts/s12gate2-run.sh status
EOF
  exit 2
}

compose() {
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE" -p "$PROJECT" "$@"
}

wait_healthy() {
  local status=""
  local attempt
  for attempt in $(seq 1 120); do
    if status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' nms-db-s12gate2 2>/dev/null)"; then
      [ "$status" = "healthy" ] && return 0
    fi
    sleep 1
  done
  refuse "target did not become healthy"
}

INIT_STARTED=0
INIT_COMPLETE=0
INIT_SNAPSHOT=""

cleanup_partial_init() {
  local status=$?
  trap - EXIT INT TERM
  if [ "$INIT_STARTED" = 1 ] && [ "$INIT_COMPLETE" != 1 ]; then
    echo "s12gate2: init failed; attempting scoped partial cleanup" >&2
    if [ -n "$INIT_SNAPSHOT" ] \
      && "$PYTHON" -B "$GUARD" teardown --env-file "$ENV_FILE" --phase pre --snapshot "$INIT_SNAPSHOT"; then
      if compose down -v --timeout 30; then
        "$PYTHON" -B "$GUARD" teardown --env-file "$ENV_FILE" --phase post --snapshot "$INIT_SNAPSHOT" \
          || echo "s12gate2: post-cleanup identity check failed; owner review required" >&2
      else
        echo "s12gate2: scoped compose cleanup failed; owner review required" >&2
      fi
    else
      echo "s12gate2: pre-cleanup guard failed; leaving resources for owner review" >&2
    fi
  fi
  [ -n "$INIT_SNAPSHOT" ] && rm -f -- "$INIT_SNAPSHOT"
  exit "$status"
}

validate_psql_cmd() {
  "$PYTHON" -B "$ENV_HELPER" --env-file "$ENV_FILE" --print-psql-cmd >/dev/null \
    || refuse "PSQL_CMD validation failed"
}

require_absolute_evidence_dir() {
  [ -n "$EVIDENCE_DIR" ] || refuse "--evidence-dir is required"
  case "$EVIDENCE_DIR" in
    /*) : ;;
    *) refuse "--evidence-dir must be absolute" ;;
  esac
}

[ $# -ge 1 ] || usage
MODE="$1"
shift

EVIDENCE_DIR="${S12GATE2_EVIDENCE_DIR:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --evidence-dir)
      [ $# -ge 2 ] || refuse "--evidence-dir requires a path"
      EVIDENCE_DIR="$2"
      shift 2
      ;;
    *)
      refuse "unexpected argument: $1"
      ;;
  esac
done

case "$MODE" in
  init)
    [ -z "$EVIDENCE_DIR" ] || refuse "init does not accept --evidence-dir"
    validate_psql_cmd
    "$PYTHON" -B "$GUARD" initial --env-file "$ENV_FILE" || refuse "initial guard failed"
    INIT_SNAPSHOT="$(mktemp "${TMPDIR:-/tmp}/s12gate2-init-protected-XXXXXX.json")" \
      || refuse "cannot create init cleanup snapshot"
    INIT_STARTED=1
    trap cleanup_partial_init EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    compose up -d
    wait_healthy
    "$PYTHON" -B "$GUARD" existing --env-file "$ENV_FILE" || refuse "post-start guard failed"
    "$MIGRATE" || refuse "migration runner failed"
    "$PYTHON" -B "$GUARD" existing --env-file "$ENV_FILE" || refuse "post-migration guard failed"
    INIT_COMPLETE=1
    trap - EXIT INT TERM
    rm -f -- "$INIT_SNAPSHOT"
    echo "s12gate2: init complete"
    ;;
  probe)
    require_absolute_evidence_dir
    validate_psql_cmd
    "$PYTHON" -B "$GUARD" existing --env-file "$ENV_FILE" || refuse "pre-probe guard failed"
    if "$PYTHON" -B "$PROBE" run --env-file "$ENV_FILE" --evidence-dir "$EVIDENCE_DIR"; then
      echo "s12gate2: probe completed; evidence: $EVIDENCE_DIR/s12gate2-evidence.json"
    else
      probe_status=$?
      echo "s12gate2: probe failed (rc=$probe_status); evidence: $EVIDENCE_DIR/s12gate2-evidence.json" >&2
      echo "s12gate2: if the evidence reports password_restored=false, run: ALTER ROLE app_tenant_cagg_owner PASSWORD NULL; and verify rolpassword IS NULL" >&2
      exit "$probe_status"
    fi
    ;;
  capture)
    require_absolute_evidence_dir
    "$PYTHON" -B "$GUARD" existing --env-file "$ENV_FILE" || refuse "capture guard failed"
    "$PYTHON" -B "$PROBE" capture --env-file "$ENV_FILE" --evidence-dir "$EVIDENCE_DIR"
    ;;
  down)
    require_absolute_evidence_dir
    SNAPSHOT="$(mktemp "${TMPDIR:-/tmp}/s12gate2-protected-XXXXXX.json")"
    cleanup_snapshot() { rm -f "$SNAPSHOT"; }
    trap cleanup_snapshot EXIT
    trap 'cleanup_snapshot; exit 130' INT
    trap 'cleanup_snapshot; exit 143' TERM
    "$PYTHON" -B "$GUARD" teardown --env-file "$ENV_FILE" --phase pre --snapshot "$SNAPSHOT" \
      || refuse "pre-teardown guard failed"
    "$PYTHON" -B "$PROBE" capture --env-file "$ENV_FILE" --evidence-dir "$EVIDENCE_DIR" \
      || refuse "pre-teardown evidence capture failed"
    compose down -v --timeout 30
    "$PYTHON" -B "$GUARD" teardown --env-file "$ENV_FILE" --phase post --snapshot "$SNAPSHOT" \
      || refuse "post-teardown guard failed"
    echo "s12gate2: teardown complete"
    ;;
  status)
    [ -z "$EVIDENCE_DIR" ] || refuse "status does not accept --evidence-dir"
    "$PYTHON" -B "$GUARD" existing --env-file "$ENV_FILE"
    ;;
  *)
    usage
    ;;
esac
