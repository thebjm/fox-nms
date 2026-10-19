#!/usr/bin/env bash
# Runner-level tests: rerun idempotency, checksum drift, broken-file rollback.
# Requires: DATABASE_URL, PSQL_CMD (docker wrapper if no local psql).
# Stage 11: enforces the isolated-target preflight before reading migration
# state or invoking migrate.sh (which enforces it again; no bypass).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export DATABASE_URL="${DATABASE_URL:?set DATABASE_URL}"
export PSQL_CMD="${PSQL_CMD:-$ROOT/db/scripts/psql-docker.sh}"

"$ROOT/db/scripts/stage11-preflight.sh" \
  --env-file "${STAGE11_ENV_FILE:-$ROOT/.env.stage11-test}" --phase full

PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "OK: $1"; }
bad() { FAIL=$((FAIL+1)); echo "FAIL: $1"; }

echo "== rerun idempotency (migrate.sh twice) =="
BEFORE_TS="$("$PSQL_CMD" "$DATABASE_URL" -tA -c "SELECT string_agg(version_num || '|' || applied_at::text, ',' ORDER BY version_num) FROM schema_migrations")"
if "$ROOT/db/scripts/migrate.sh" >/tmp/rerun1.log 2>&1; then ok "rerun-1 exit 0"; else bad "rerun-1 exit nonzero"; fi
if "$ROOT/db/scripts/migrate.sh" >/tmp/rerun2.log 2>&1; then ok "rerun-2 exit 0"; else bad "rerun-2 exit nonzero"; fi
N=$("$PSQL_CMD" "$DATABASE_URL" -tA -c "SELECT count(*) FROM schema_migrations WHERE version_num IN ('01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry','06_hypertables','07_events_alerts','08_discovery_topo','09_users_security','10_ops','11_rls')")
if [ "$N" = "11" ]; then ok "11 versions recorded (n=$N)"; else bad "versions count=$N"; fi
AFTER_TS="$("$PSQL_CMD" "$DATABASE_URL" -tA -c "SELECT string_agg(version_num || '|' || applied_at::text, ',' ORDER BY version_num) FROM schema_migrations")"
if [ "$BEFORE_TS" = "$AFTER_TS" ]; then ok "applied_at stable across reruns (skip, no re-apply)"; else bad "applied_at changed across reruns"; fi
if grep -q "SKIP" /tmp/rerun2.log && grep -q "skipping 11" /tmp/rerun2.log; then ok "rerun skips already-applied migrations"; else bad "rerun did not log SKIP for applied migrations"; fi
if grep -q "CREATE TABLE" /tmp/rerun2.log; then bad "rerun re-executed DDL instead of skipping"; else ok "rerun executed no DDL"; fi

echo "== checksum drift fails =="
TMPD=$(mktemp -d "$ROOT/.tmp-drift-XXXXXX"); cp "$ROOT"/db/migrations/*.sql "$TMPD/"
echo "-- drift" >> "$TMPD/02_base.sql"
if MIGRATIONS_DIR="$TMPD" "$ROOT/db/scripts/migrate.sh" >/tmp/drift.log 2>&1; then bad "drift unexpectedly succeeded"; else
  if grep -qi "checksum drift" /tmp/drift.log; then ok "drift rejected with checksum error"; else bad "drift failed without checksum message"; fi
fi
rm -rf "$TMPD"

echo "== broken file rolls back, resume succeeds =="
TMPB=$(mktemp -d "$ROOT/.tmp-broken-XXXXXX"); cp "$ROOT"/db/migrations/*.sql "$TMPB/"
printf '\nTHIS_IS_NOT_SQL;\n' >> "$TMPB/04_credentials.sql"
if MIGRATIONS_DIR="$TMPB" "$ROOT/db/scripts/migrate.sh" >/tmp/broken.log 2>&1; then bad "broken file unexpectedly succeeded"; else ok "broken file rejected"; fi
# Original tree must still apply cleanly (idempotent rerun proves resume).
if "$ROOT/db/scripts/migrate.sh" >/tmp/resume.log 2>&1; then ok "resume after broken file succeeds"; else bad "resume failed"; fi
rm -rf "$TMPB"

echo
echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
