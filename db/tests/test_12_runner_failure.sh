#!/usr/bin/env bash
# Approved runner-failure checks (M13-M17) against the isolated failure
# database only. Requires the Stage 12 runner-failure approval path; the main
# database is not modified by this script.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PREFLIGHT="$ROOT/db/scripts/stage12-preflight.sh"
PSQL_CMD="${PSQL_CMD:-psql}"
FAIL_URL="${STAGE12_RUNNER_FAILURE_DATABASE_URL:?set STAGE12_RUNNER_FAILURE_DATABASE_URL}"

if [ -n "${STAGE12_APPROVAL_FILE:-}" ]; then
  "$PREFLIGHT" --mode runner-failure --phase full --approval-file "$STAGE12_APPROVAL_FILE"
else
  "$PREFLIGHT" --mode runner-failure --phase full
fi

PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "OK: $1"; }
bad() { FAIL=$((FAIL+1)); echo "FAIL: $1"; }

TABLE="stage12_runner_fail_$$"

echo "== migration failure rolls back =="
if "$PSQL_CMD" "$FAIL_URL" -X -v ON_ERROR_STOP=1 \
  -c "BEGIN; CREATE TABLE public.$TABLE (id INT); SELECT 1/0; COMMIT;" >/dev/null 2>&1; then
  bad "controlled failure unexpectedly committed"
else
  ok "controlled failure exited nonzero"
fi
LEFT="$("$PSQL_CMD" "$FAIL_URL" -X -tA -c "SELECT to_regclass('public.$TABLE') IS NULL")"
if [ "$LEFT" = "t" ]; then ok "failed transaction left no partial table"; else bad "partial table survived"; fi

echo "== retry succeeds =="
if "$PSQL_CMD" "$FAIL_URL" -X -v ON_ERROR_STOP=1 \
  -c "BEGIN; CREATE TABLE public.$TABLE (id INT); DROP TABLE public.$TABLE; COMMIT;" >/dev/null 2>&1; then
  ok "retry after failure succeeded"
else
  bad "retry after failure failed"
fi

echo "== advisory lock and target invariants =="
grep -q '^LOCK_KEY="nms-migrations-01-11"$' "$ROOT/db/scripts/migrate.sh" || bad "historical lock key missing"
if grep -q '^LOCK_KEY="nms-migrations-01-11"$' "$ROOT/db/scripts/migrate.sh"; then ok "historical lock key preserved"; fi
grep -q -- '--target stage11|stage12' "$ROOT/db/scripts/migrate.sh" || bad "target help missing"
if grep -q -- '--target stage11|stage12' "$ROOT/db/scripts/migrate.sh"; then ok "explicit stage targets present"; fi
if [ "$(grep -c 'LOCK_KEY=' "$ROOT/db/scripts/migrate.sh")" -eq 1 ]; then ok "single runner lock key"; else bad "runner defines mixed lock keys"; fi

"$PSQL_CMD" "$FAIL_URL" -X -tA -c "SELECT pg_advisory_lock(hashtext('nms-migrations-01-11')); SELECT pg_sleep(4);" >/dev/null 2>&1 &
HOLDER=$!
sleep 1
GOT="$("$PSQL_CMD" "$FAIL_URL" -X -tA -c "SELECT pg_try_advisory_lock(hashtext('nms-migrations-01-11'))")"
kill "$HOLDER" 2>/dev/null || true
wait "$HOLDER" 2>/dev/null || true
if [ "$GOT" = "f" ]; then ok "lock contention rejected"; else bad "lock contention was not rejected (got '$GOT')"; fi

echo
echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
