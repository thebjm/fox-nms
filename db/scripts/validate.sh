#!/usr/bin/env bash
# Static validation for migrations 01-06. No DB required for most checks.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MIG="$ROOT/db/migrations"
fail=0

check_absent() { # check_absent <desc> <pattern>: fail if pattern FOUND
  local desc="$1"; shift
  if grep -RInE "$@" "$MIG" >/dev/null; then
    echo "FAIL: $desc"; grep -RInE "$@" "$MIG"; fail=1
  else
    echo "OK: $desc"
  fi
}

echo "== forbidden patterns =="
check_absent "no DELETE ... LIMIT (use ctid batch)" 'DELETE[[:space:]]+FROM[[:space:]]+[a-z_]+[[:space:]]+WHERE[^\n;]*LIMIT'
check_absent "no xmax heuristic" 'xmax'
check_absent "no volatile partial predicate now()" 'CREATE[[:space:]]+(UNIQUE[[:space:]]+)?INDEX[^;]*WHERE[^;]*now\(\)'
check_absent "no GENERATED date_trunc" 'GENERATED[[:space:]]+ALWAYS[^;]*date_trunc'
check_absent "no hypertable DDL outside 06" 'create_hypertable' --exclude=06_hypertables.sql
check_absent "no DROP TABLE/DATABASE (forward-only)" 'DROP[[:space:]]+(TABLE|DATABASE)'
check_absent "no virtual: prefix value" "'virtual:"
check_absent "no metric_defs placeholder (deferred by decision)" 'CREATE TABLE[^;]*metric_defs'

echo "== required content =="
for s in "schema_migrations" "device_models_global_uniq" "trg_devices_same_org" "trg_devices_updated_at" "reject_credential_audit_write" "pg_advisory_lock" "trg_poll_jobs_same_org" "trg_poll_jobs_terminal_guard" "05_jobs_registry" "06_hypertables" "trg_log_raw_tsv" "log_raw_tsv_gin" "compress_segmentby"; do
  if grep -Rq "$s" "$MIG" "$ROOT/db/scripts/migrate.sh" 2>/dev/null; then echo "OK: contains $s"; else echo "FAIL: missing $s"; fail=1; fi
done
if grep -q "REVOKE ALL ON credentials" "$MIG/04_credentials.sql"; then echo "OK: secret lockdown present"; else echo "FAIL: secret lockdown"; fail=1; fi
if grep -q "metric_defs is intentionally deferred" "$MIG/05_jobs_registry.sql"; then echo "OK: metric_defs deferral documented"; else echo "FAIL: metric_defs deferral note"; fail=1; fi
if grep -q "BEFORE INSERT OR UPDATE ON log_raw" "$MIG/06_hypertables.sql" && ! grep -q "UPDATE OF message" "$MIG/06_hypertables.sql"; then echo "OK: tsv trigger unrestricted"; else echo "FAIL: tsv trigger form"; fail=1; fi
if grep -q "timescale/timescaledb:2.15.3-pg16" "$ROOT/docker-compose.db-test.yml"; then echo "OK: pinned Timescale image"; else echo "FAIL: image pin"; fail=1; fi

exit $fail
