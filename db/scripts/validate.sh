#!/usr/bin/env bash
# Static validation for migrations 01-09. No DB required for most checks.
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
for s in "schema_migrations" "device_models_global_uniq" "trg_devices_same_org" "trg_devices_updated_at" "reject_credential_audit_write" "pg_advisory_lock" "trg_poll_jobs_same_org" "trg_poll_jobs_terminal_guard" "05_jobs_registry" "06_hypertables" "trg_log_raw_tsv" "log_raw_tsv_gin" "compress_segmentby" "07_events_alerts" "trg_events_fill_dedup" "trg_events_tenant_match" "trg_alert_rules_site_org" "trg_alerts_same_org" "trg_notification_channels_same_org" "alert_acks_one_active" "notification_outbox_recover" "notification_channels_global_uniq" "notification_channels_site_uniq" "alert_transitions_alert_seq_uniq" "notification_outbox_transition_fk" "08_discovery_topo" "trg_discovered_hosts_tenant" "topology_links_nosrc_uniq" "discovery_history_run_fk" "arp_snapshots_observed_brin" "mac_snapshots_observed_brin" "discovery_runs_org_site_id_uniq" "discovered_hosts_run_addr_uniq" "topology_links_org_site_id_uniq" "09_users_security" "check_user_roles_org" "trg_user_roles_org" "reject_audit_log_write" "trg_audit_log_no_update" "roles_global_uniq" "user_roles_orgwide_uniq" "user_roles_scoped_uniq" "alert_acks_acked_by_fk"; do
  if grep -Rq "$s" "$MIG" "$ROOT/db/scripts/migrate.sh" 2>/dev/null; then echo "OK: contains $s"; else echo "FAIL: missing $s"; fail=1; fi
done
if grep -q "REVOKE ALL ON credentials" "$MIG/04_credentials.sql"; then echo "OK: secret lockdown present"; else echo "FAIL: secret lockdown"; fail=1; fi
if grep -q "metric_defs is intentionally deferred" "$MIG/05_jobs_registry.sql"; then echo "OK: metric_defs deferral documented"; else echo "FAIL: metric_defs deferral note"; fail=1; fi
if grep -q "BEFORE INSERT OR UPDATE ON log_raw" "$MIG/06_hypertables.sql" && ! grep -q "UPDATE OF message" "$MIG/06_hypertables.sql"; then echo "OK: tsv trigger unrestricted"; else echo "FAIL: tsv trigger form"; fail=1; fi
if grep -q "timescale/timescaledb:2.15.3-pg16" "$ROOT/docker-compose.db-test.yml"; then echo "OK: pinned Timescale image"; else echo "FAIL: image pin"; fail=1; fi

echo "== stage 07 gates =="
if grep -q "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED" "$MIG/07_events_alerts.sql"; then echo "OK: A1 NO ACTION deferred"; else echo "FAIL: A1 form"; fail=1; fi
if grep -q "RESTRICT DEFERRABLE" "$MIG/07_events_alerts.sql"; then echo "FAIL: RESTRICT+DEFERRABLE combo present"; fail=1; else echo "OK: no RESTRICT+DEFERRABLE combo"; fi
if grep -qiE "CREATE TABLE[^;]*dlq_entries|INSERT INTO dlq_entries|REFERENCES dlq_entries" "$MIG/07_events_alerts.sql"; then echo "FAIL: dlq_entries coupled in 07"; fail=1; else echo "OK: no dlq_entries coupling in 07"; fi
if grep -q "erratum" "$MIG/07_events_alerts.sql"; then echo "OK: G5 erratum documented"; else echo "FAIL: erratum note"; fail=1; fi
if grep -q "NEW MINIMAL DECISION" "$MIG/07_events_alerts.sql"; then echo "OK: [N] labels present"; else echo "FAIL: [N] labels"; fail=1; fi

echo "== stage 08 gates =="
if grep -q "ON DELETE SET NULL (device_id)" "$MIG/08_discovery_topo.sql"; then echo "OK: column-list SET NULL"; else echo "FAIL: column-list SET NULL form"; fail=1; fi
if grep -q "topology_links_nosrc_uniq" "$MIG/08_discovery_topo.sql" && grep -q "WHERE src_interface_id IS NULL AND dst_device_id IS NOT NULL" "$MIG/08_discovery_topo.sql"; then echo "OK: nosrc guard exact"; else echo "FAIL: nosrc guard form"; fail=1; fi
if grep -qiE "CREATE UNIQUE INDEX[^;]*running" "$MIG/08_discovery_topo.sql"; then echo "FAIL: running-status partial index present"; fail=1; else echo "OK: no running-status index"; fi
if grep -qiE "CREATE TABLE[^;]*metric_defs|INSERT INTO dlq_entries|REFERENCES dlq_entries|CREATE TABLE[^;]*users|CREATE TABLE[^;]*audit_log|create_hypertable" "$MIG/08_discovery_topo.sql"; then echo "FAIL: deferred/foreign objects in 08"; fail=1; else echo "OK: no deferred objects in 08"; fi
if grep -q "NEW MINIMAL DECISION" "$MIG/08_discovery_topo.sql"; then echo "OK: [N] labels present (08)"; else echo "FAIL: [N] labels (08)"; fail=1; fi

echo "== stage 09 gates =="
if grep -q "CHECK ((org_id IS NULL) = is_superadmin)" "$MIG/09_users_security.sql"; then echo "OK: Option-B invariant"; else echo "FAIL: Option-B invariant"; fail=1; fi
if grep -vE '^\s*--' "$MIG/09_users_security.sql" | grep -q "current_setting"; then echo "FAIL: GUC mechanism in 09"; fail=1; else echo "OK: no GUC mechanism in 09"; fi
if grep -vE '^\s*--' "$MIG/09_users_security.sql" | grep -qiE "CREATE TABLE[^;]*(pollers|worker_sites|dlq_entries)|CREATE POLICY|ENABLE ROW LEVEL SECURITY|CREATE[^;]*FUNCTION[^;]*set_tenant|CREATE TABLE[^;]*metric_defs|create_hypertable"; then echo "FAIL: deferred/foreign objects in 09"; fail=1; else echo "OK: no deferred objects in 09"; fi
if grep -q "NEW MINIMAL DECISION" "$MIG/09_users_security.sql"; then echo "OK: [N] labels present (09)"; else echo "FAIL: [N] labels (09)"; fail=1; fi
if grep -q "'config:write'" "$MIG/09_users_security.sql" && [ "$(grep -c "INSERT INTO permissions" "$MIG/09_users_security.sql")" = "1" ]; then echo "OK: single config:write seed"; else echo "FAIL: permission seeds"; fail=1; fi

exit $fail
