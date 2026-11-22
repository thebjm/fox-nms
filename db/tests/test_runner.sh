#!/usr/bin/env bash
# Runner-level tests: rerun idempotency, checksum drift, broken-file rollback.
# Requires: DATABASE_URL, PSQL_CMD (docker wrapper if no local psql).
# Default target is Stage 11. --target stage12 appends migration 12 and uses
# the isolated Stage 12 preflight/ledger. There is no bypass for either target.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TARGET="stage11"

while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ $# -ge 2 ] || { echo "--target requires stage11 or stage12" >&2; exit 2; }
      TARGET="$2"
      shift 2
      ;;
    *)
      echo "unknown argument: $1" >&2
      exit 2
      ;;
  esac
done
case "$TARGET" in stage11|stage12) : ;; *) echo "invalid target '$TARGET'" >&2; exit 2 ;; esac

export DATABASE_URL="${DATABASE_URL:?set DATABASE_URL}"
export PSQL_CMD="${PSQL_CMD:-$ROOT/db/scripts/psql-docker.sh}"

unset CALLER_DATABASE_URL
CALLER_DATABASE_URL="$DATABASE_URL"
export -n CALLER_DATABASE_URL

SECRET_ENV_UNSET=(
  -u DATABASE_URL -u CALLER_DATABASE_URL
  -u STAGE12_MAIN_DATABASE_URL -u STAGE12_RUNNER_FAILURE_DATABASE_URL
  -u POSTGRES_PASSWORD -u PGPASSWORD -u PGPASSFILE
)

PGPASSFILE_TMP=""
PSQL_CONNINFO=""
TMPD=""
TMPB=""
CLEANUP_DONE=0

# SIGKILL and abrupt host failure cannot run traps.
cleanup() {
  local status=$?
  if [ "$CLEANUP_DONE" -eq 1 ]; then
    return "$status"
  fi
  CLEANUP_DONE=1
  set +e
  [ -z "$PGPASSFILE_TMP" ] || rm -f -- "$PGPASSFILE_TMP"
  [ -z "$TMPD" ] || rm -rf -- "$TMPD"
  [ -z "$TMPB" ] || rm -rf -- "$TMPB"
  return "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

prepare_psql_connection() {
  local setup
  PGPASSFILE_TMP="$(mktemp "$ROOT/.tmp-nms-stage12-pgpass-XXXXXX")" ||
    { echo "test_runner: cannot create credential passfile" >&2; exit 2; }
  chmod 600 "$PGPASSFILE_TMP" ||
    { echo "test_runner: cannot secure credential passfile" >&2; exit 2; }
  setup="$(
    printf '%s' "$CALLER_DATABASE_URL" |
      env "${SECRET_ENV_UNSET[@]}" python3 -B \
        "$ROOT/db/tests/stage12_passfile.py" \
        --url-stdin --out "$PGPASSFILE_TMP" --conninfo
  )" || { echo "test_runner: cannot prepare credential-safe psql connection" >&2; exit 2; }
  PSQL_CONNINFO="$setup"
  [ -n "$PSQL_CONNINFO" ] ||
    { echo "test_runner: credential-safe connection setup returned no connection string" >&2; exit 2; }
  [ -s "$PGPASSFILE_TMP" ] ||
    { echo "test_runner: credential passfile is empty" >&2; exit 2; }
  [ "$(stat -c '%a' -- "$PGPASSFILE_TMP")" = "600" ] ||
    { echo "test_runner: credential passfile permissions are not 600" >&2; exit 2; }
}

MIGRATE_ARGS=(--target "$TARGET")
if [ "$TARGET" = "stage11" ]; then
  "$ROOT/db/scripts/stage11-preflight.sh" \
    --env-file "${STAGE11_ENV_FILE:-$ROOT/.env.stage11-test}" --phase full
  VERSIONS="'01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry','06_hypertables','07_events_alerts','08_discovery_topo','09_users_security','10_ops','11_rls'"
  EXPECTED_COUNT=11
  SKIP_TEXT="skipping 11"
else
  "$ROOT/db/scripts/stage12-preflight.sh" --mode rerun --phase full
  VERSIONS="'01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry','06_hypertables','07_events_alerts','08_discovery_topo','09_users_security','10_ops','11_rls','12_aggregates'"
  EXPECTED_COUNT=12
  SKIP_TEXT="skipping 12"
fi

unset DATABASE_URL
unset STAGE12_MAIN_DATABASE_URL
unset STAGE12_RUNNER_FAILURE_DATABASE_URL
unset POSTGRES_PASSWORD
unset PGPASSWORD
unset PGPASSFILE

prepare_psql_connection

PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "OK: $1"; }
bad() { FAIL=$((FAIL+1)); echo "FAIL: $1"; }

echo "== rerun idempotency (migrate.sh twice, target=$TARGET) =="
BEFORE_TS="$("$PSQL_CMD" "$PSQL_CONNINFO" -tA -c "SELECT string_agg(version_num || '|' || applied_at::text, ',' ORDER BY version_num) FROM schema_migrations")"
if DATABASE_URL="$CALLER_DATABASE_URL" "$ROOT/db/scripts/migrate.sh" "${MIGRATE_ARGS[@]}" >/tmp/rerun1.log 2>&1; then ok "rerun-1 exit 0"; else bad "rerun-1 exit nonzero"; fi
if DATABASE_URL="$CALLER_DATABASE_URL" "$ROOT/db/scripts/migrate.sh" "${MIGRATE_ARGS[@]}" >/tmp/rerun2.log 2>&1; then ok "rerun-2 exit 0"; else bad "rerun-2 exit nonzero"; fi
N="$("$PSQL_CMD" "$PSQL_CONNINFO" -tA -c "SELECT count(*) FROM schema_migrations WHERE version_num IN ($VERSIONS)")"
if [ "$N" = "$EXPECTED_COUNT" ]; then ok "$EXPECTED_COUNT versions recorded (n=$N)"; else bad "versions count=$N"; fi
AFTER_TS="$("$PSQL_CMD" "$PSQL_CONNINFO" -tA -c "SELECT string_agg(version_num || '|' || applied_at::text, ',' ORDER BY version_num) FROM schema_migrations")"
if [ "$BEFORE_TS" = "$AFTER_TS" ]; then ok "applied_at stable across reruns (skip, no re-apply)"; else bad "applied_at changed across reruns"; fi
if grep -q "SKIP" /tmp/rerun2.log && grep -q "$SKIP_TEXT" /tmp/rerun2.log; then ok "rerun skips already-applied migrations"; else bad "rerun did not log SKIP for applied migrations"; fi
if grep -q "CREATE TABLE" /tmp/rerun2.log; then bad "rerun re-executed DDL instead of skipping"; else ok "rerun executed no DDL"; fi

echo "== checksum drift fails =="
TMPD=$(mktemp -d "$ROOT/.tmp-drift-XXXXXX"); cp "$ROOT"/db/migrations/*.sql "$TMPD/"
echo "-- drift" >> "$TMPD/02_base.sql"
if MIGRATIONS_DIR="$TMPD" DATABASE_URL="$CALLER_DATABASE_URL" "$ROOT/db/scripts/migrate.sh" "${MIGRATE_ARGS[@]}" >/tmp/drift.log 2>&1; then bad "drift unexpectedly succeeded"; else
  if grep -qi "checksum drift" /tmp/drift.log; then ok "drift rejected with checksum error"; else bad "drift failed without checksum message"; fi
fi
rm -rf "$TMPD"

echo "== broken file rolls back, resume succeeds =="
TMPB=$(mktemp -d "$ROOT/.tmp-broken-XXXXXX"); cp "$ROOT"/db/migrations/*.sql "$TMPB/"
printf '\nTHIS_IS_NOT_SQL;\n' >> "$TMPB/04_credentials.sql"
if MIGRATIONS_DIR="$TMPB" DATABASE_URL="$CALLER_DATABASE_URL" "$ROOT/db/scripts/migrate.sh" "${MIGRATE_ARGS[@]}" >/tmp/broken.log 2>&1; then bad "broken file unexpectedly succeeded"; else ok "broken file rejected"; fi
# Original tree must still apply cleanly (idempotent rerun proves resume).
if DATABASE_URL="$CALLER_DATABASE_URL" "$ROOT/db/scripts/migrate.sh" "${MIGRATE_ARGS[@]}" >/tmp/resume.log 2>&1; then ok "resume after broken file succeeds"; else bad "resume failed"; fi
rm -rf "$TMPB"
unset CALLER_DATABASE_URL

echo
echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
