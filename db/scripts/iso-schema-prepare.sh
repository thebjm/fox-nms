#!/usr/bin/env bash
# Isolated Stage 12 A/B schema preparation 01-11 only – fail-closed runner
# No Migration 12 execution. Owner approval required per target.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PATH="$SAFE_PATH"
export PATH

refuse() {
  echo "iso-schema-prepare: refused: $1" >&2
  exit 2
}

TARGET=""
APPROVAL_FILE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ $# -ge 2 ] || refuse "--target requires a value"
      TARGET="$2"; shift 2;;
    --approval-file)
      [ $# -ge 2 ] || refuse "--approval-file requires a value"
      APPROVAL_FILE="$2"; shift 2;;
    --help)
      sed -n '1,10p' "$0"; exit 0;;
    *) refuse "unknown argument: $1";;
  esac
done

[ -n "$TARGET" ] || refuse "target required: iso-a|iso-b"
[ -n "$APPROVAL_FILE" ] || refuse "approval-file required"
case "$TARGET" in iso-a|iso-b) :;; *) refuse "invalid target"; esac

case "$TARGET" in
  iso-a)
    EXPECTED_DB="nms_stage12_iso_a"
    EXPECTED_CONTAINER="nms-db-stage12-iso-a"
    EXPECTED_PORT="55436"
    COMPOSE_FILE="docker-compose.stage12-iso-a.yml"
    ;;
  iso-b)
    EXPECTED_DB="nms_stage12_iso_b"
    EXPECTED_CONTAINER="nms-db-stage12-iso-b"
    EXPECTED_PORT="55437"
    COMPOSE_FILE="docker-compose.stage12-iso-b.yml"
    ;;
esac

command -v python3 >/dev/null 2>&1 || refuse "python3 required"
if ! python3 -B "$ROOT/db/tests/stage12_iso_schema_approval.py" --file "$APPROVAL_FILE" --target "$TARGET" >/dev/null; then
  refuse "schema preparation approval validation failed"
fi

if ! "$ROOT/db/scripts/stage12-iso-preflight.sh" --target "$TARGET" >/dev/null; then
  refuse "preflight failed"
fi

[ -n "${POSTGRES_USER:-}" ] || refuse "POSTGRES_USER not set"
[ -n "${POSTGRES_PASSWORD:-}" ] || refuse "POSTGRES_PASSWORD not set"

MIGRATIONS=(
  "01_extensions_roles.sql"
  "02_base.sql"
  "03_inventory.sql"
  "04_credentials.sql"
  "05_jobs_registry.sql"
  "06_hypertables.sql"
  "07_events_alerts.sql"
  "08_discovery_topo.sql"
  "09_users_security.sql"
  "10_ops.sql"
  "11_rls.sql"
)

# Hard-coded allowlist enforcement – no caller injection
for f in "${MIGRATIONS[@]}"; do
  case "$f" in
    *12_aggregates.sql*) refuse "Migration 12 is prohibited in schema preparation" ;;
  esac
  [[ "$f" =~ ^[0-9]{2}_[a-z_]+\\.sql$ ]] || refuse "invalid migration filename: $f"
done

MIG_DIR="$ROOT/db/migrations"
LOCK_KEY="nms-schema-prepare-01-11"

declare -A SUMS
for f in "${MIGRATIONS[@]}"; do
  [ -f "$MIG_DIR/$f" ] || refuse "migration file missing: $f"
  SUMS["$f"]="$(sha256sum "$MIG_DIR/$f" | awk '{print $1}')"
done

# Secure passfile creation using repository helper
PASSFILE="$(mktemp "$ROOT/.stage12-prepare-pgpass-XXXXXX")"
chmod 600 "$PASSFILE"
cleanup_passfile() {
  rm -f -- "$PASSFILE" 2>/dev/null || true
}
trap cleanup_passfile EXIT

url="postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${EXPECTED_PORT}/${EXPECTED_DB}"
if ! printf '%s' "$url" | python3 -B "$ROOT/db/tests/stage12_passfile.py" --url-stdin --out "$PASSFILE" >/dev/null 2>&1; then
  refuse "cannot create secure passfile for schema preparation"
fi

# Use psql-docker wrapper for secure connection
PSQL_CMD="$ROOT/db/scripts/psql-docker.sh"
command -v "$PSQL_CMD" >/dev/null 2>&1 || refuse "psql-docker wrapper not found"

export PGPASSFILE="$PASSFILE"
export PGHOST="127.0.0.1"
export PGPORT="$EXPECTED_PORT"
export PGDATABASE="$EXPECTED_DB"
export PGUSER="$POSTGRES_USER"

# Ledger pre-checks
ledger_exists="$("$PSQL_CMD" -tA -c "SELECT to_regclass('public.schema_migrations') IS NOT NULL" 2>/dev/null || true)"
if [ "$ledger_exists" = "t" ]; then
  if "$PSQL_CMD" -tA -c "SELECT 1 FROM public.schema_migrations WHERE version_num = '12_aggregates' LIMIT 1" 2>/dev/null | grep -q 1; then
    refuse "ledger contains Migration 12 entry"
  fi
  stored_list="$("$PSQL_CMD" -tA -F'|' -c "SELECT version_num, checksum FROM public.schema_migrations" 2>/dev/null || true)"
  declare -A STORED
  while IFS='|' read -r ver sum; do
    [ -z "${ver:-}" ] && continue
    STORED["$ver"]="$sum"
  done <<< "$stored_list"
  for f in "${MIGRATIONS[@]}"; do
    ver="${f%.sql}"
    if [ -n "${STORED[$ver]:-}" ]; then
      if [ "${STORED[$ver]}" != "${SUMS[$f]}" ]; then
        refuse "checksum drift for $ver"
      fi
    fi
  done
else
  declare -A STORED
fi

# Build pending / skipped lists
declare -a PENDING=()
declare -a SKIPPED=()
for f in "${MIGRATIONS[@]}"; do
  ver="${f%.sql}"
  if [ -n "${STORED[$ver]:-}" ]; then
    SKIPPED+=("$ver")
  else
    PENDING+=("$ver")
  fi
done

# Generate single-session migration script with advisory lock
TMP_SQL="$(mktemp "$ROOT/.tmp-iso-prepare-XXXXXX.sql")"
chmod 600 "$TMP_SQL"
cleanup_sql() {
  rm -f -- "$TMP_SQL" 2>/dev/null || true
}
trap cleanup_sql EXIT

{
  echo "-- schema preparation 01-11 with advisory lock"
  echo "SELECT pg_advisory_lock(hashtext('$LOCK_KEY'));"
  # In-session checksum guard for all versions
  for f in "${MIGRATIONS[@]}"; do
    ver="${f%.sql}"
    sum="${SUMS[$f]}"
    esc_sum="${sum//\'/\'\'}"
    cat <<SQL
DO \$\$
DECLARE v_stored TEXT;
BEGIN
  SELECT checksum INTO v_stored FROM schema_migrations WHERE version_num = '$ver';
  IF FOUND AND v_stored IS DISTINCT FROM '$esc_sum' THEN
    RAISE EXCEPTION 'checksum drift for %, stored %, file %', '$ver', v_stored, '$esc_sum';
  END IF;
EXCEPTION WHEN undefined_table THEN
  NULL;
END \$\$;
SQL
  done
  # Apply pending migrations with per-migration transaction boundaries
  for ver in "${PENDING[@]}"; do
    f="$ver.sql"
    sum="${SUMS[$f]}"
    esc_sum="${sum//\'/\'\'}"
    cat <<SQL
-- ---- apply $ver (pending) ----
BEGIN;
\\ir $MIG_DIR/$f
INSERT INTO schema_migrations (version_num, checksum) VALUES ('$ver', '$esc_sum')
  ON CONFLICT (version_num) DO NOTHING;
COMMIT;
SQL
  done
  for ver in "${SKIPPED[@]}"; do
    echo "\\echo '-- SKIP $ver (already applied, checksum verified)'"
  done
  echo "SELECT pg_advisory_unlock(hashtext('$LOCK_KEY'));"
} > "$TMP_SQL"

# Pre-mutation security gate: unresolved RLS expression semantics and exhaustive ownership/grant verification
refuse "RLS policy expression semantics and exhaustive ownership/grant verification are not reliably implementable from source – pre-mutation blocker active"

"$PSQL_CMD" -v ON_ERROR_STOP=1 -f "$TMP_SQL"

# Post-execution checksum verification using shell-computed sums
for f in "${MIGRATIONS[@]}"; do
  ver="${f%.sql}"
  expected="${SUMS[$f]}"
  stored="$("$PSQL_CMD" -tA -c "SELECT checksum FROM public.schema_migrations WHERE version_num='$ver'")"
  if [ -z "$stored" ]; then
    refuse "checksum verification failed: version $ver not found in ledger"
  fi
  if [ "$stored" != "$expected" ]; then
    refuse "checksum drift for $ver: stored $stored != file $expected"
  fi
done
# Ensure no unknown versions and no Migration 12
unknown_count="$("$PSQL_CMD" -tA -c "SELECT count(*) FROM public.schema_migrations WHERE version_num NOT IN ('01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry','06_hypertables','07_events_alerts','08_discovery_topo','09_users_security','10_ops','11_rls')")"
if [ "$unknown_count" != "0" ]; then
  refuse "unexpected migration versions present in ledger"
fi
if "$PSQL_CMD" -tA -c "SELECT 1 FROM public.schema_migrations WHERE version_num = '12_aggregates' LIMIT 1" | grep -q 1; then
  refuse "Migration 12 ledger entry present after preparation"
fi

# Post-execution verification
VERIF_SQL="$(mktemp "$ROOT/.tmp-iso-verify-XXXXXX.sql")"
chmod 600 "$VERIF_SQL"
cleanup_verif() {
  rm -f -- "$VERIF_SQL" 2>/dev/null || true
}
trap cleanup_verif EXIT

{
  echo "-- postcondition verification"
  echo "SELECT current_database();"
  echo "DO \$\$ BEGIN"
  echo "  IF current_database() <> '$EXPECTED_DB' THEN RAISE EXCEPTION 'database identity mismatch'; END IF;"
  echo "END \$\$;"
  echo "-- ledger checks"
  echo "SELECT pg_advisory_lock(hashtext('nms-verify-01-11'));"
  echo "DO \$\$ BEGIN"
  echo "  IF (SELECT count(*) FROM schema_migrations WHERE version_num IN ('01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry','06_hypertables','07_events_alerts','08_discovery_topo','09_users_security','10_ops','11_rls')) <> 11 THEN RAISE EXCEPTION 'ledger missing 01-11 migrations'; END IF;"
  echo "  IF EXISTS (SELECT 1 FROM schema_migrations WHERE version_num = '12_aggregates') THEN RAISE EXCEPTION 'Migration 12 ledger entry present'; END IF;"
  echo "  IF EXISTS (SELECT 1 FROM schema_migrations WHERE version_num NOT IN ('01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry','06_hypertables','07_events_alerts','08_discovery_topo','09_users_security','10_ops','11_rls')) THEN RAISE EXCEPTION 'unexpected migration version present'; END IF;"
  echo "END \$\$;"
  echo "-- extensions"
  echo "DO \$\$ BEGIN"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pgcrypto') THEN RAISE EXCEPTION 'extension pgcrypto missing'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'citext') THEN RAISE EXCEPTION 'extension citext missing'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN RAISE EXCEPTION 'extension timescaledb missing'; END IF;"
  echo "END \$\$;"
  echo "-- roles existence and attributes"
  echo "DO \$\$ BEGIN"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_role' AND rolcanlogin=false AND rolbypassrls=false) THEN RAISE EXCEPTION 'app_role attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='svc_ingest' AND rolcanlogin=false AND rolbypassrls=false) THEN RAISE EXCEPTION 'svc_ingest attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cred_vault' AND rolcanlogin=false AND rolbypassrls=false) THEN RAISE EXCEPTION 'cred_vault attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nms_api' AND rolcanlogin=true) THEN RAISE EXCEPTION 'nms_api attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nms_worker' AND rolcanlogin=true) THEN RAISE EXCEPTION 'nms_worker attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_tenant_owner' AND rolcanlogin=false AND rolbypassrls=false) THEN RAISE EXCEPTION 'app_tenant_owner attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_auth_owner' AND rolcanlogin=false AND rolbypassrls=false) THEN RAISE EXCEPTION 'app_auth_owner attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_crypto_owner' AND rolcanlogin=false AND rolbypassrls=false) THEN RAISE EXCEPTION 'app_crypto_owner attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nms_auth' AND rolcanlogin=false AND rolbypassrls=false) THEN RAISE EXCEPTION 'nms_auth attributes invalid'; END IF;"
  echo "END \$\$;"
  echo "-- schemas existence and ownership"
  echo "DO \$\$ BEGIN"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='app_tenant' AND r.rolname='app_tenant_owner') THEN RAISE EXCEPTION 'schema app_tenant missing or ownership invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='app_auth' AND r.rolname='app_auth_owner') THEN RAISE EXCEPTION 'schema app_auth missing or ownership invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='app_crypto' AND r.rolname='app_crypto_owner') THEN RAISE EXCEPTION 'schema app_crypto missing or ownership invalid'; END IF;"
  echo "END \$\$;"
  echo "-- tenant-context functions signature and security"
  echo "DO \$\$ BEGIN"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid JOIN pg_language l ON p.prolang=l.oid WHERE n.nspname='app_tenant' AND p.proname='validate_context' AND p.prorettype='bool'::regtype AND l.lanname='plpgsql' AND p.prosecdef=true AND p.pronargs=0 AND p.proargtypes='{}'::oid[]) THEN RAISE EXCEPTION 'function app_tenant.validate_context signature/security invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid JOIN pg_language l ON p.prolang=l.oid WHERE n.nspname='app_tenant' AND p.proname='current_org_id' AND p.prorettype='uuid'::regtype AND l.lanname='sql' AND p.prosecdef=false AND p.pronargs=0 AND p.proargtypes='{}'::oid[]) THEN RAISE EXCEPTION 'function app_tenant.current_org_id signature invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid JOIN pg_language l ON p.prolang=l.oid WHERE n.nspname='app_tenant' AND p.proname='current_site_id' AND p.prorettype='uuid'::regtype AND l.lanname='sql' AND p.prosecdef=false AND p.pronargs=0 AND p.proargtypes='{}'::oid[]) THEN RAISE EXCEPTION 'function app_tenant.current_site_id signature invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid JOIN pg_language l ON p.prolang=l.oid WHERE n.nspname='app_tenant' AND p.proname='set_tenant' AND p.prorettype='bool'::regtype AND l.lanname='plpgsql' AND p.prosecdef=true AND p.pronargs=5 AND p.proargtypes=ARRAY[(SELECT oid FROM pg_type WHERE typname='text'),(SELECT oid FROM pg_type WHERE typname='uuid'),(SELECT oid FROM pg_type WHERE typname='uuid'),(SELECT oid FROM pg_type WHERE typname='int4'),(SELECT oid FROM pg_type WHERE typname='text')]) THEN RAISE EXCEPTION 'function app_tenant.set_tenant signature/security invalid'; END IF;"
  echo "END \$\$;"
  echo "-- source hypertables"
  echo "DO \$\$ BEGIN"
  echo "  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.hypertables WHERE hypertable_name='metric_if') THEN RAISE EXCEPTION 'hypertable metric_if missing'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.hypertables WHERE hypertable_name='metric_host') THEN RAISE EXCEPTION 'hypertable metric_host missing'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.hypertables WHERE hypertable_name='metric_sensor') THEN RAISE EXCEPTION 'hypertable metric_sensor missing'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.hypertables WHERE hypertable_name='metric_icmp') THEN RAISE EXCEPTION 'hypertable metric_icmp missing'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.hypertables WHERE hypertable_name='log_raw') THEN RAISE EXCEPTION 'hypertable log_raw missing'; END IF;"
  echo "END \$\$;"
  echo "-- RLS enablement and policy existence"
  echo "DO \$\$ DECLARE t TEXT; BEGIN"
  echo "  FOREACH t IN ARRAY ARRAY['organizations','sites','users','sessions','api_tokens','device_models','user_roles','audit_log'] LOOP"
  echo "    IF NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='public' AND c.relname=t AND c.relrowsecurity=true) THEN"
  echo "      RAISE EXCEPTION 'RLS not enabled on %', t;"
  echo "    END IF;"
  echo "    IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON p.polrelid=c.oid JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='public' AND c.relname=t) THEN"
  echo "      RAISE EXCEPTION 'no RLS policies found for %', t;"
  echo "    END IF;"
  echo "  END LOOP;"
  echo "END \$\$;"
  echo "-- policy name and role verification for core tables"
  echo "DO \$\$ BEGIN"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON p.polrelid=c.oid WHERE p.polname='organizations_select_app' AND p.polcmd='r' AND p.polpermissive=true AND p.polroles @> ARRAY['app_role'::regrole]) THEN RAISE EXCEPTION 'policy organizations_select_app attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON p.polrelid=c.oid WHERE p.polname='sites_select_app' AND p.polcmd='r' AND p.polpermissive=true AND p.polroles @> ARRAY['app_role'::regrole]) THEN RAISE EXCEPTION 'policy sites_select_app attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON p.polrelid=c.oid WHERE p.polname='users_select_app' AND p.polcmd='r' AND p.polpermissive=true AND p.polroles @> ARRAY['app_role'::regrole]) THEN RAISE EXCEPTION 'policy users_select_app attributes invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON p.polrelid=c.oid WHERE p.polname='sessions_select_app' AND p.polcmd='r' AND p.polpermissive=true AND p.polroles @> ARRAY['app_role'::regrole]) THEN RAISE EXCEPTION 'policy sessions_select_app attributes invalid'; END IF;"
  echo "END \$\$;"
  echo "-- policy expression semantics verification"
  echo "DO \$\$ BEGIN"
  echo "  RAISE EXCEPTION 'RLS USING/WITH CHECK policy expression semantics have not been verified – fail closed';"
  echo "END \$\$;"
  echo "-- RLS policy set coverage for strict tables"
  echo "DO \$\$ DECLARE t TEXT; BEGIN"
  echo "  FOREACH t IN ARRAY ARRAY['metric_if','metric_host','metric_sensor','metric_icmp','log_raw','devices','interfaces','events','alerts','discovery_runs'] LOOP"
  echo "    IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON p.polrelid=c.oid JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='public' AND c.relname=t AND p.polname=t||'_select_app') THEN RAISE EXCEPTION 'policy %_select_app missing for %', t, t; END IF;"
  echo "    IF NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON p.polrelid=c.oid JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='public' AND c.relname=t AND p.polname=t||'_insert_app') THEN RAISE EXCEPTION 'policy %_insert_app missing for %', t, t; END IF;"
  echo "  END LOOP;"
  echo "END \$\$;"
  echo "-- ownership and grant verification"
  echo "DO \$\$ BEGIN"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid JOIN pg_roles r ON c.relowner=r.oid WHERE n.nspname='app_crypto' AND c.relname='signing_keys' AND r.rolname='app_crypto_owner') THEN RAISE EXCEPTION 'table app_crypto.signing_keys ownership invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid JOIN pg_roles r ON p.proowner=r.oid WHERE n.nspname='app_tenant' AND p.proname='validate_context' AND r.rolname='app_tenant_owner') THEN RAISE EXCEPTION 'function app_tenant.validate_context ownership invalid'; END IF;"
  echo "  IF NOT has_schema_privilege('app_role','app_tenant','usage') THEN RAISE EXCEPTION 'app_role missing USAGE on app_tenant'; END IF;"
  echo "  IF NOT has_schema_privilege('svc_ingest','app_tenant','usage') THEN RAISE EXCEPTION 'svc_ingest missing USAGE on app_tenant'; END IF;"
  echo "  IF has_schema_privilege('public','app_tenant','usage') THEN RAISE EXCEPTION 'public should not have USAGE on app_tenant'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='app_tenant' AND r.rolname='app_tenant_owner') THEN RAISE EXCEPTION 'schema app_tenant ownership invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='app_auth' AND r.rolname='app_auth_owner') THEN RAISE EXCEPTION 'schema app_auth ownership invalid'; END IF;"
  echo "  IF NOT EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='app_crypto' AND r.rolname='app_crypto_owner') THEN RAISE EXCEPTION 'schema app_crypto ownership invalid'; END IF;"
  echo "  RAISE EXCEPTION 'ownership and grant verification incomplete – exhaustive source-derived checks not implemented';"
  echo "END \$\$;"
  echo "-- absence of Migration 12 objects"
  echo "DO \$\$ BEGIN"
  echo "  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_tenant_cagg_owner') THEN RAISE EXCEPTION 'Stage 12 role present'; END IF;"
  echo "  IF EXISTS (SELECT 1 FROM pg_class WHERE relname='metric_aggregate_checkpoints' AND relnamespace='public'::regnamespace) THEN RAISE EXCEPTION 'Stage 12 table present'; END IF;"
  echo "  IF EXISTS (SELECT 1 FROM pg_proc WHERE proname='metric_counter_rate') THEN RAISE EXCEPTION 'Stage 12 function present'; END IF;"
  echo "  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='public' AND c.relname IN ('metric_if_5m_v1','metric_host_5m_v1','metric_sensor_5m_v1','metric_if_1h_v1','metric_host_1h_v1','metric_sensor_1h_v1') AND c.relkind='m') THEN RAISE EXCEPTION 'Stage 12 materialized views present'; END IF;"
  echo "  IF EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid WHERE n.nspname='app_tenant' AND p.proname IN ('metric_if_5m_query','metric_if_1h_query','metric_host_5m_query','metric_host_1h_query','metric_sensor_5m_query','metric_sensor_1h_query','metric_if_counter_rate_query')) THEN RAISE EXCEPTION 'Stage 12 tenant functions present'; END IF;"
  echo "END \$\$;"
  echo "SELECT pg_advisory_unlock(hashtext('nms-verify-01-11'));"
} > "$VERIF_SQL"

"$PSQL_CMD" -v ON_ERROR_STOP=1 -f "$VERIF_SQL"

"$PSQL_CMD" -c "SELECT version_num, substr(checksum,1,12) AS checksum12 FROM public.schema_migrations WHERE version_num IN ('01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry','06_hypertables','07_events_alerts','08_discovery_topo','09_users_security','10_ops','11_rls') ORDER BY version_num;"

echo "iso-schema-prepare: completed target=$TARGET database=$EXPECTED_DB"
echo "iso-schema-prepare: A/B parity not verified by this single-target run; equivalence requires separate verification evidence from both databases and explicit comparison."
