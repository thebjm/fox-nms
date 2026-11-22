#!/usr/bin/env bash
# Static/offline Stage 12 safety checks. Never runs Docker, Compose, preflight,
# migrations, database probes, the guard, or the suite.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

FAIL=0
ok() { echo "OK: $1"; }
bad() { echo "FAIL: $1"; FAIL=1; }

check_bash() {
  local file="$1"
  if bash -n "$file" >/dev/null 2>&1; then
    ok "bash syntax: $file"
  else
    bad "bash syntax: $file"
  fi
}

check_bash db/scripts/stage12-preflight.sh
check_bash db/scripts/stage12-refresh-policies.sh
check_bash db/scripts/stage12-backfill.sh
check_bash db/scripts/stage12-static-check.sh
check_bash db/scripts/migrate.sh
check_bash db/scripts/stage11-preflight.sh
check_bash db/tests/stage11_regression_suite.sh
check_bash db/tests/test_12_runner_failure.sh
check_bash db/tests/test_runner.sh
check_bash scripts/stage12-test-up.sh
check_bash scripts/stage11-test-up.sh

stage11_contracts_ok=1
for token in \
  PGHOSTADDR \
  nms_stage12_probe \
  nms-pgdata-stage12 \
  nms-s12gate2 \
  nms-s12gate2_default \
  nms-db-s12gate2 \
  nms-pgdata-s12gate2 \
  nms_s12gate2 \
  nms-db-stage12 \
  nms-stage12-test \
  s12gate2 \
  55435 \
  55437 \
  CALLER_DATABASE_URL \
  STAGE12_MAIN_DATABASE_URL \
  STAGE12_RUNNER_FAILURE_DATABASE_URL \
  DOCKER_AUTH_CONFIG \
  timeout \
  transaction_read_only \
  SAFE_INPUT \
  validate-stage11-compose \
  PRIVATE_DIR
do
  if ! grep -qF -- "$token" db/scripts/stage11-preflight.sh; then
    bad "Stage 11 preflight lacks $token"
    stage11_contracts_ok=0
  fi
done
for token in \
  PGHOSTADDR \
  CALLER_DATABASE_URL \
  STAGE12_MAIN_DATABASE_URL \
  STAGE12_RUNNER_FAILURE_DATABASE_URL \
  DOCKER_AUTH_CONFIG \
  timeout \
  --wait-timeout \
  "unexpected argument" \
  SAFE_INPUT \
  ENV_SEALED \
  COMPOSE_SEALED \
  read-database-url \
  PRIVATE_DIR
do
  if ! grep -qF -- "$token" scripts/stage11-test-up.sh; then
    bad "Stage 11 control lacks $token"
    stage11_contracts_ok=0
  fi
done
for token in \
  O_NONBLOCK \
  stdin=subprocess.DEVNULL \
  _sanitize_diagnostic \
  _enforced_target \
  --strict-url \
  SENSITIVE_ENV_KEYS \
  SAFE_PATH \
  O_NOFOLLOW
do
  if ! grep -qF -- "$token" db/tests/stage11_guard.py; then
    bad "Stage 11 guard lacks $token"
    stage11_contracts_ok=0
  fi
done
if [ "$stage11_contracts_ok" -eq 1 ]; then
  ok "Stage 11 host/secret/timeout/denylist/strict-url contracts"
fi

stage12_inputs_ok=1
for token in PGHOSTADDR SAFE_INPUT PRIVATE_DIR safe_input.py; do
  if ! grep -qF -- "$token" db/scripts/stage12-preflight.sh; then
    bad "Stage 12 preflight lacks $token"
    stage12_inputs_ok=0
  fi
done
for token in PGHOSTADDR safe_input; do
  if ! grep -qF -- "$token" db/tests/stage12_env.py; then
    bad "Stage 12 env validator lacks $token"
    stage12_inputs_ok=0
  fi
done
for token in PGHOSTADDR SAFE_INPUT resolve-psql safe_input.py; do
  if ! grep -qF -- "$token" db/scripts/migrate.sh; then
    bad "Stage 12 runner lacks $token"
    stage12_inputs_ok=0
  fi
done
if [ "$stage12_inputs_ok" -eq 1 ]; then
  ok "Stage 12 safe-input/PGHOSTADDR/psql-resolver contracts"
fi

if PYTHONDONTWRITEBYTECODE=1 python3 -B - <<'PY'
import ast
from pathlib import Path

errors = []
for path in sorted(Path("db/tests").glob("stage12*.py")):
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        errors.append(f"Python syntax: {path}: {exc}")
if errors:
    print("\n".join(errors))
    raise SystemExit(1)
print("OK: Python AST/syntax for Stage 12 modules")
PY
then
  :
else
  bad "Python AST/syntax for Stage 12 modules"
fi

if PYTHONDONTWRITEBYTECODE=1 python3 -B - <<'PY'
import ast
from pathlib import Path

errors = []
for path in [Path("db/tests/safe_input.py"), *sorted(Path("db/tests").glob("stage11*.py"))]:
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        errors.append(f"Python syntax: {path}: {exc}")
if errors:
    print("\n".join(errors))
    raise SystemExit(1)
print("OK: Python AST/syntax for Stage 11 modules")
PY
then
  :
else
  bad "Python AST/syntax for Stage 11 modules"
fi

if PYTHONDONTWRITEBYTECODE=1 python3 -B db/tests/stage11_offline_tests.py; then
  ok "offline Stage 11 preflight/guard tests"
else
  bad "offline Stage 11 preflight/guard tests"
fi

if PYTHONDONTWRITEBYTECODE=1 python3 -B db/tests/stage12_offline_tests.py; then
  ok "offline parser/approval/compose/timeout tests"
else
  bad "offline parser/approval/compose/timeout tests"
fi

if PYTHONDONTWRITEBYTECODE=1 python3 -B - <<'PY'
import ast
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(".").resolve()
TESTS = ROOT / "db" / "tests"
sys.path.insert(0, str(TESTS))
import stage12_env as envmod

errors = []


def error(message):
    errors.append(message)


def guard_call(node):
    if isinstance(node, ast.Name) and node.id == "enforce":
        return True
    if isinstance(node, ast.Attribute) and node.attr == "enforce":
        return True
    return False


def check_test_source(path):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    guard_lines = []
    enforce_lines = []
    db_lines = []
    db_modules = {"psycopg", "psycopg2", "pg8000", "sqlalchemy"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root == "stage12_guard":
                    guard_lines.append(node.lineno)
                if root in db_modules:
                    db_lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root == "stage12_guard":
                guard_lines.append(node.lineno)
            if root in db_modules:
                db_lines.append(node.lineno)
        elif isinstance(node, ast.Call) and guard_call(node.func):
            enforce_lines.append(node.lineno)
    if not guard_lines:
        raise AssertionError(f"{path.name}: missing stage12_guard import")
    if not enforce_lines:
        raise AssertionError(f"{path.name}: missing enforce() call")
    guard_line = min(guard_lines)
    enforce_line = min(enforce_lines)
    if enforce_line < guard_line:
        raise AssertionError(f"{path.name}: enforce() precedes guard import")
    if db_lines and min(db_lines) < enforce_line:
        raise AssertionError(f"{path.name}: database import precedes guard enforcement")
    forbidden = (
        "STAGE12_MAIN_DATABASE_URL",
        "PGPASSWORD",
        "postgresql://",
        "postgres://",
        "nms_stage11_test",
        "nms_stage12_probe",
        "nms_test",
        "55433",
        "55434",
        "55435",
        "stage11_guard",
        "tenant_harness",
        "os.environ.copy",
    )
    for token in forbidden:
        if token in source:
            raise AssertionError(f"{path.name}: forbidden connection token {token}")
    return True


manifest_path = TESTS / "stage12_tests.manifest"
try:
    entries = envmod.parse_manifest(manifest_path, TESTS)
except envmod.Stage12Error as exc:
    if "no tests" in str(exc):
        entries = []
        print("OK: empty manifest is refused by the suite")
    else:
        error(f"manifest: {exc}")
        entries = []

for name in entries:
    try:
        check_test_source(envmod.resolve_manifest_test(name, TESTS))
    except Exception as exc:
        error(str(exc))
if entries:
    print(f"OK: {len(entries)} manifest test(s) enforce the guard before DB imports")

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    bad_missing = base / "test_12_bad_missing_guard.py"
    bad_missing.write_text("import psycopg\n", encoding="utf-8")
    bad_order = base / "test_12_bad_order.py"
    bad_order.write_text(
        "import psycopg\nfrom stage12_guard import enforce\nenforce()\n",
        encoding="utf-8",
    )
    bad_url = base / "test_12_bad_url.py"
    bad_url.write_text(
        "from stage12_guard import enforce\nenforce()\nURL='postgresql://x/y'\n",
        encoding="utf-8",
    )
    for path in (bad_missing, bad_order, bad_url):
        try:
            check_test_source(path)
        except AssertionError:
            continue
        error(f"static source self-test accepted {path.name}")

guard = (TESTS / "stage12_guard.py").read_text(encoding="utf-8")
bootstrap = (TESTS / "stage12_bootstrap.py").read_text(encoding="utf-8")
suite = (TESTS / "stage12_suite.py").read_text(encoding="utf-8")
fingerprint = (TESTS / "stage12_fingerprint.py").read_text(encoding="utf-8")
env_source = (TESTS / "stage12_env.py").read_text(encoding="utf-8")
preflight = (ROOT / "db/scripts/stage12-preflight.sh").read_text(encoding="utf-8")
control = (ROOT / "scripts/stage12-test-up.sh").read_text(encoding="utf-8")
refresh_sh = (ROOT / "db/scripts/stage12-refresh-policies.sh").read_text(encoding="utf-8")
refresh_sql = (ROOT / "db/scripts/stage12-refresh-policies.sql").read_text(encoding="utf-8")
backfill = (ROOT / "db/scripts/stage12-backfill.sh").read_text(encoding="utf-8")
migration12 = (ROOT / "db/migrations/12_aggregates.sql").read_text(encoding="utf-8")
job_matching_source = (ROOT / "db/tests/stage12_job_matching.py").read_text(encoding="utf-8")
compose = ROOT / "docker-compose.stage12-test.yml"

for pattern in (
    "CREATE ROLE app_tenant_cagg_owner",
    "CONNECTION LIMIT 0",
    "PASSWORD NULL",
    "NOSUPERUSER",
    "NOCREATEDB",
    "NOCREATEROLE",
    "NOREPLICATION",
    "NOBYPASSRLS",
    "NOINHERIT",
    "ALTER MATERIALIZED VIEW public.metric_if_5m_v1 OWNER TO app_tenant_cagg_owner",
    "CREATE POLICY %I ON public.%I FOR SELECT TO app_tenant_cagg_owner USING (true)",
    "GRANT SELECT, INSERT ON public.metric_aggregate_checkpoints TO app_tenant_cagg_owner",
    "owner::text = 'app_tenant_cagg_owner'",
):
    if pattern not in re.sub(r"\s+", " ", migration12):
        error(f"migration 12 lacks dedicated-owner guard {pattern}")
if "AND materialized_only;" not in re.sub(r"\s+", " ", migration12):
    error("migration 12 lacks the materialized_only catalog predicate")
if "v <> cardinality(a_views)" not in re.sub(r"\s+", " ", migration12):
    error("migration 12 does not use cardinality(a_views) for the materialized_only count")
migration12_flat = re.sub(r"\s+", " ", migration12)
for pattern in (
    "j.hypertable_name::text = v_name",
    "j.hypertable_name::text = v_mat_name",
    "ca.materialization_hypertable_schema",
    "ca.materialization_hypertable_name",
    "IF v_jobs <> 1",
    "IF v_owned_jobs <> 1",
    "EXTRACT(YEAR FROM v_drop_after)",
    "EXTRACT(MONTH FROM v_drop_after)",
    "EXTRACT(DAY FROM v_drop_after)",
    "EXTRACT(HOUR FROM v_drop_after)",
    "EXTRACT(MINUTE FROM v_drop_after)",
    "EXTRACT(SECOND FROM v_drop_after)",
):
    if pattern not in migration12_flat:
        error(f"migration 12 lacks retention catalog/component guard {pattern}")
for pattern in (
    "ALTER MATERIALIZED VIEW public.metric_if_5m_v1 OWNER TO app_tenant_owner",
    "GRANT SELECT ON %I.%I TO app_tenant_owner",
    "GRANT SELECT ON %s TO app_tenant_owner",
):
    if pattern in migration12:
        error(f"migration 12 still grants/transfers directly to app_tenant_owner: {pattern}")
if "'timescaledb.materialized_only=true' = ANY (c.reloptions)" in migration12:
    error("migration 12 still verifies materialized_only through pg_class.reloptions")

for pattern in (
    "catalog_job_keys",
    "job_matches_view",
    "retention_components_match",
    "retention_component_sql",
    "job_join_condition",
    "materialization_hypertable_name",
):
    if pattern not in job_matching_source:
        error(f"job-matching helper lacks {pattern}")

if "--retention-margin" not in refresh_sh or "retention_margin" not in refresh_sh:
    error("refresh-policy shell does not require and pass a retention margin")
for pattern in (
    "v_margin <= interval '0'",
    "v_margin >= interval '14 days'",
    "v_margin >= interval '90 days'",
    "start_offset + v_margin > interval '14 days'",
    "start_offset + v_margin > interval '90 days'",
    "_stage12_margin",
    "pg_try_advisory_lock(hashtext('nms-stage12-refresh-policies'))",
    "pg_advisory_unlock(hashtext('nms-stage12-refresh-policies'))",
    "_stage12_preexisting_views",
    "_stage12_cagg_targets",
    "j.hypertable_name::text = t.view_relname::text",
    "j.hypertable_name::text = t.mat_name::text",
    "ca.materialization_hypertable_schema",
    "ca.materialization_hypertable_name",
    "_stage12_registration_status",
    "_stage12_skip_fault",
    "test-only injected refresh-policy failure",
    "stage12_policy_locked",
    "ON_ERROR_STOP off",
    "partial registration",
    "pre-existing jobs were not modified",
    "SET ROLE app_tenant_cagg_owner;",
    "j.owner::text = 'app_tenant_cagg_owner'",
    "app_tenant_cagg_owner",
    "v_role.rolcanlogin",
    "NOT v_role.rolbypassrls",
    "NOT v_role.rolinherit",
    "v_role.rolconnlimit = 0",
):
    if pattern not in re.sub(r"\s+", " ", refresh_sql):
        error(f"refresh-policy SQL lacks guard {pattern}")
if "AND ca.materialized_only;" not in re.sub(r"\s+", " ", refresh_sql):
    error("refresh-policy SQL lacks the materialized_only catalog predicate")
if "'timescaledb.materialized_only=true' = ANY (c.reloptions)" in refresh_sql:
    error("refresh-policy SQL still verifies materialized_only through pg_class.reloptions")
if "SET ROLE app_tenant_owner;" in refresh_sql:
    error("refresh-policy SQL still uses the NOLOGIN tenant owner")
for pattern in (
    "STAGE12_REFRESH_POLICY_TEST_MODE",
    "STAGE12_REFRESH_POLICY_FAULT_VIEW",
    "fault injection is test-only",
):
    if pattern not in refresh_sh:
        error(f"refresh-policy shell lacks guard {pattern}")
for pattern in (
    "--tier",
    "--max-operations",
    "--statement-timeout",
    "--retention-margin",
    "pg_try_advisory_lock",
    "pg_advisory_unlock",
    "stage12_locked",
    "stage12_overlap",
    "statement_timeout = :'statement_timeout'",
    ":'statement_timeout'::interval > interval '0'",
    "hard_max_operations",
    "operation budget exceeded",
    "structural operation ceiling exceeded",
    "current UTC hour",
    "5-minute coverage incomplete",
    "checkpoint drift/overlap",
    "generate_ranges()",
    "expected_range_count()",
    "check_range_file()",
    "load_ranges()",
    "range generator failed",
    "expected range count failed",
    "produced malformed output",
    "to_char(g AT TIME ZONE 'UTC'",
    'YYYY-MM-DD\\"T\\"HH24:MI:SS\\"Z\\"',
    "RANGE_TMP_FILES",
    "cleanup_temps",
    "stage12_source_aligned",
    "stage12_source_no_overlap",
    "stage12_target_aligned",
    "5-minute checkpoint misaligned",
    "5-minute checkpoint overlap",
    "hourly checkpoint misaligned",
    "stage12_source_data_present",
    "5-minute materialized data missing",
    "public.$raw_table",
    "public.$source_aggregate",
    "IS NOT DISTINCT FROM wanted",
    "Z|[+-][0-9]{2}",
    "mktemp \"$ROOT/.tmp-nms-stage12-$label-ranges-XXXXXX\"",
    "SET ROLE app_tenant_cagg_owner;",
):
    if pattern not in backfill:
        error(f"backfill lacks guard {pattern}")
if "SET ROLE app_tenant_owner;" in backfill:
    error("backfill still uses the NOLOGIN tenant owner")
if "pg_advisory_lock(" in backfill:
    error("backfill still uses blocking advisory lock acquisition")
if "< <(" in backfill:
    error("backfill still generates ranges through process substitution")
if "mapfile -t FIVE_RANGES < \"$out_file\"" not in backfill:
    error("backfill does not map a checked 5-minute range file")
if "mapfile -t HOUR_RANGES < \"$out_file\"" not in backfill:
    error("backfill does not map a checked hourly range file")

if "_enforced_mode" not in guard or "enforced_mode" not in guard:
    error("guard does not remember its enforced mode")
if "validate_approval_file" not in guard:
    error("guard does not enforce the runner-failure approval file")
if re.search(r'os\.environ\["STAGE12_MAIN_DATABASE_URL"\]\s*=', guard):
    error("guard assigns STAGE12_MAIN_DATABASE_URL")
if "os.environ.pop(\"STAGE12_MAIN_DATABASE_URL\"" not in guard:
    error("guard does not explicitly remove STAGE12_MAIN_DATABASE_URL")
if "validate_approval_file" not in suite or "capture_fingerprint" not in suite:
    error("suite lacks approval or fingerprint coverage")
if "pg_dump" in fingerprint or "subprocess" in fingerprint:
    error("fingerprint module shells out")
if "read_only = True" not in fingerprint or "REPEATABLE_READ" not in fingerprint:
    error("fingerprint module does not require a read-only repeatable-read transaction")
if "conn.cursor(name=" not in fingerprint or "hashlib.sha256" not in fingerprint:
    error("fingerprint module does not stream through named cursors with SHA-256")
if "finally:" not in suite or "compare_fingerprints" not in suite:
    error("suite lacks an always-attempted post-fingerprint check")
if "os.environ.copy" in suite:
    error("suite copies the full process environment")
if "--check-approval" not in preflight or "--check-approval" not in control:
    error("approval gate missing from preflight or control script")
if "validate_approval_file" not in guard or "validate_approval_file" not in suite:
    error("shared approval validator not enforced in guard or suite")
if "exec_module" not in bootstrap or "import_module(\"stage12_guard\")" not in bootstrap:
    error("bootstrap does not import the guard before loading tests")
elif bootstrap.index("import_module(\"stage12_guard\")") > bootstrap.index("exec_module"):
    error("bootstrap loads test code before guard import")
if "--mode" not in suite or "stage12_tests.manifest" not in suite:
    error("suite entrypoint or manifest use missing")
if "docker_resource_exists" not in preflight or "docker_list_ids" not in preflight:
    error("preflight lacks fail-closed Docker inspection helpers")
if re.search(r"docker[^\n]*\|\|\s*true", preflight):
    error("preflight conceals a Docker failure with || true")
if "\n  check_approval\n" not in preflight:
    error("preflight approval gate call missing")
elif preflight.index("\n  check_approval\n") > preflight.index("command -v docker"):
    error("preflight approval gate is after Docker access")
if re.search(r"(?m)^[ \t]*(?:export[ \t]+)?COMPOSE_FILE[ \t]*=", preflight):
    error("preflight assigns the reserved name COMPOSE_FILE")
if "COMPOSE_FILE" not in preflight:
    error("preflight no longer denies an inherited COMPOSE_FILE")
if "${out,,}" not in preflight:
    error("preflight does not lowercase inspect output before absence matching")
for pattern in ('"no such container"', '"no such volume"', '"no such object"', '"not found"'):
    if pattern not in preflight:
        error(f"preflight lacks normalized absence pattern {pattern}")
if '"No such' in preflight:
    error("preflight still matches capitalized absence messages")
if "${out,,}" in preflight and '"no such volume"' in preflight:
    if preflight.index("${out,,}") > preflight.index('"no such volume"'):
        error("preflight absence matching precedes case normalization")
if '[ "$rc" -eq 1 ]' not in preflight:
    error("preflight classifies absence without the exit-status gate")
if 'refuse "cannot inspect $kind $name (Docker error)"' not in preflight:
    error("preflight no longer refuses unexpected Docker errors")
if "unexpected argument" not in control:
    error("control script does not reject unexpected arguments")
approval_call = '--check-approval'
if approval_call not in control:
    error("control script approval gate missing")
elif control.index(approval_call) > control.index('--mode runner-failure'):
    error("control script approval gate is after runner-failure preflight")
for token in (
    'SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"',
    'PATH="$SAFE_PATH"',
    "safe_input.py",
    'ENV_SEALED="$PRIVATE_DIR/env"',
    'COMPOSE_SEALED="$PRIVATE_DIR/compose.yml"',
    '--env-file "$ENV_SEALED"',
    '-f "$COMPOSE_SEALED"',
    "trap cleanup EXIT",
    'return "$status"',
):
    if token not in control:
        error(f"control script lacks sealed-input or safe-PATH contract: {token}")
if suite.index("validate_approval_file") > suite.index("capture_fingerprint"):
    error("suite approval gate is after fingerprint capture")
if suite.index("run_parent_preflight(mode, approval_path)") > suite.index("run_test(name, mode, child_env, approval_path)"):
    error("suite parent preflight is after test execution")
if suite.index("run_parent_preflight(mode, approval_path)") > suite.index("capture_fingerprint(config.main_url)"):
    error("suite parent preflight is after fingerprint capture")
if guard.index("validate_approval_file") > guard.index("start_new_session=True"):
    error("guard approval gate is after preflight execution")
if "start_new_session=True" not in suite or "os.killpg" not in suite:
    error("suite does not isolate and terminate child process groups")
if "terminate_process_group" not in suite or "SIGTERM" not in suite or "SIGKILL" not in suite:
    error("suite lacks staged process-group termination")
if "PREFLIGHT_TIMEOUT_SECONDS" not in suite or "TEST_TIMEOUT_SECONDS" not in suite:
    error("suite lacks bounded subprocess timeouts")
if "TERMINATION_GRACE_SECONDS" not in suite:
    error("suite lacks a termination grace period")
if "start_new_session=True" not in guard or "os.killpg" not in guard:
    error("guard does not isolate its preflight subprocess")
if "PREFLIGHT_TIMEOUT_SECONDS" not in guard or "SIGKILL" not in guard:
    error("guard lacks a bounded preflight timeout")
if "_scrub_process_env" not in guard or "_sanitize_diagnostic" not in guard:
    error("guard does not scrub secrets and sanitize failure diagnostics")
if "sys.stderr.write(preflight_stderr)" in guard:
    error("guard writes raw preflight stderr")
if "search_path" not in fingerprint or "public.schema_migrations" not in fingerprint:
    error("fingerprint does not pin search_path and qualify the ledger")
if "FROM public.schema_migrations" not in fingerprint:
    error("fingerprint ledger query is not schema-qualified")
if "_open_validated_regular" not in env_source or "os.fstat" not in env_source:
    error("env module does not validate file descriptors after a single no-follow open")
if "O_NOFOLLOW" not in env_source or 'hasattr(os, "O_NOFOLLOW")' not in env_source:
    error("env module does not require O_NOFOLLOW")
if "COMPOSE_TOP_LEVEL_KEYS" not in env_source or "COMPOSE_SERVICE_KEYS" not in env_source:
    error("compose validator lacks strict top-level/service allowlists")
if "COMPOSE_ENVIRONMENT_KEYS" not in env_source or "COMPOSE_HEALTHCHECK_KEYS" not in env_source:
    error("compose validator lacks environment/healthcheck allowlists")
if "COMPOSE_VOLUME_KEYS" not in env_source or "COMPOSE_LABEL_KEYS" not in env_source:
    error("compose validator lacks label/volume allowlists")
if "--check-live-db" not in env_source or "--check-live-db" not in preflight:
    error("live database check is not wired through the shared validator")
if "psql" in preflight:
    error("preflight still depends on psql")
if 'if ! "$PREFLIGHT" --env-file "$ENV_SEALED"' not in control or '--mode rerun --phase full; then' not in control:
    error("control script does not fail closed on init live-validation failure")
if "live validation failed" not in control or "scripts/stage12-test-up.sh down" not in control:
    error("control script lacks explicit init live-validation failure guidance")
for label, text in (("guard", guard), ("suite", suite), ("preflight", preflight), ("control", control)):
    for pattern in ("touch", "mkdir", "install", "tee"):
        if re.search(rf"\b{pattern}\b[^\n]*approval", text, re.IGNORECASE):
            error(f"{label} appears to create the approval file")

strict_errors_before = len(errors)
migrate = (ROOT / "db" / "scripts" / "migrate.sh").read_text(encoding="utf-8")
strict_call = '"$ROOT/db/scripts/stage12-preflight.sh" --mode rerun --phase full --strict-url'
if migrate.count("--strict-url") != 1 or strict_call not in migrate:
    error("stage12 runner does not opt into strict URL enforcement exactly once")
else:
    try:
        stage11_start = migrate.index('if [ "$TARGET" = "stage11" ]; then')
        stage11_else = migrate.index("\nelse\n", stage11_start)
        strict_at = migrate.index(strict_call)
        sums_at = migrate.index("declare -A SUMS")
        ledger_at = migrate.index("SELECT version_num, checksum FROM public.schema_migrations")
        apply_at = migrate.index('psql_bounded -X -w -v ON_ERROR_STOP=1 -f "$TMP"')
        gate_at = migrate.index("stage12_migration12_approval.py")
    except ValueError:
        error("stage12 runner lacks strict URL branch or ordering markers")
    else:
        if strict_at < stage11_else:
            error("strict URL enforcement is not in the stage12 branch")
        if "--strict-url" in migrate[stage11_start:stage11_else]:
            error("stage11 branch opts into strict URL enforcement")
        if '"$ROOT/db/scripts/stage11-preflight.sh"' not in migrate[stage11_start:stage11_else]:
            error("stage11 branch no longer retains its non-strict preflight")
        if not (strict_at < sums_at < ledger_at < apply_at):
            error("strict URL preflight does not precede checksum, ledger, and apply")
        if not (gate_at < strict_at):
            error("migration-12 approval gate does not precede the stage12 preflight")
        if '"$PSQL_CMD" "$DATABASE_URL"' in migrate:
            error("stage12 runner passes the database URL in process arguments")
        if "umask 077" not in migrate or "stage12_passfile.py" not in migrate:
            error("stage12 runner does not use a mode-0600 passfile for the connection")
        if "unset DATABASE_URL" not in migrate:
            error("stage12 runner does not drop the database URL after the passfile is prepared")

for token in ("55437", "nms-s12gate2", "nms-db-s12gate2", "nms-pgdata-s12gate2", "nms_s12gate2", "docker-compose.s12gate2.yml"):
    if token not in preflight:
        error(f"Stage 12 preflight denylist lacks protected resource {token}")
if 'public.schema_migrations" 2>/dev/null || true' in migrate:
    error("stage12 runner treats a failed ledger query as an empty ledger")
if "to_regclass('public.schema_migrations')" not in migrate:
    error("stage12 runner does not verify ledger availability before reading it")
if "STRICT_URL=0" not in preflight or preflight.count("STRICT_URL=1") != 1 or "--strict-url)" not in preflight:
    error("strict URL opt-in is not default-off and explicit")

capture = 'CALLER_DATABASE_URL="${DATABASE_URL:-}"'
unset_marker = 'for v in "${ENV_KEYS[@]}"; do'
missing = 'if [ "$STRICT_URL" -eq 1 ] && [ -z "$CALLER_DATABASE_URL" ]; then'
missing_message = 'refuse "DATABASE_URL is not exported; export the validated Stage 12 value before running the migration runner"'
parse = 'parse_url "$DATABASE_URL" "DATABASE_URL"'
comparison = 'if [ "$STRICT_URL" -eq 1 ] && [ "$CALLER_DATABASE_URL" != "$DATABASE_URL" ]; then'
comparison_message = 'refuse "caller DATABASE_URL does not match the validated Stage 12 environment configuration"'
required_preflight = (
    capture,
    unset_marker,
    missing,
    missing_message,
    parse,
    comparison,
    comparison_message,
)
if any(token not in preflight for token in required_preflight):
    error("preflight strict URL enforcement lacks required source markers")
else:
    if preflight.index(capture) > preflight.index(unset_marker):
        error("caller DATABASE_URL is not captured before environment unset")
    if not (preflight.index(capture) < preflight.index(missing) < preflight.index(unset_marker)):
        error("missing DATABASE_URL refusal is not before environment unset")
    if not (preflight.index(parse) < preflight.index(comparison)):
        error("caller DATABASE_URL is compared before the env URL is parsed")
    message_lines = [
        line
        for line in preflight.splitlines()
        if "DATABASE_URL is not exported" in line
        or "does not match the validated Stage 12 environment configuration" in line
    ]
    if len(message_lines) != 2 or any("$" in line or "postgresql://" in line for line in message_lines):
        error("strict URL refusal paths may expose or interpolate URL data")

if len(errors) == strict_errors_before:
    print("OK: strict URL enforcement source contract")

try:
    envmod.validate_compose_file(compose)
    print("OK: semantic Compose validation")
except envmod.Stage12Error as exc:
    error(f"compose: {exc}")

try:
    example = (ROOT / ".env.stage12-test.example").read_text(encoding="utf-8")
    envmod.parse_env_text(example)
    print("OK: env example has the strict key set")
except envmod.Stage12Error as exc:
    error(f"env example: {exc}")

if errors:
    print("\n".join(f"FAIL: {item}" for item in errors))
    raise SystemExit(1)
PY
then
  :
else
  bad "static source/approval/compose checks"
fi

echo "== local env file safety =="
if git check-ignore -q -- .env.stage12-test; then
  ok ".env.stage12-test is gitignored"
else
  bad ".env.stage12-test is not gitignored"
fi
if git ls-files --error-unmatch -- .env.stage12-test >/dev/null 2>&1; then
  bad ".env.stage12-test is tracked"
else
  ok ".env.stage12-test is not tracked"
fi
if [ -f .env.stage12-test ] && [ ! -L .env.stage12-test ]; then
  kind="$(stat -c '%F' -- .env.stage12-test)"
  uid="$(stat -c '%u' -- .env.stage12-test)"
  mode="$(stat -c '%a' -- .env.stage12-test)"
  mode_oct=$((8#$mode))
  [ "$kind" = "regular file" ] && ok ".env.stage12-test is a regular file" || bad ".env.stage12-test is not a regular file"
  [ "$uid" = "$(id -u)" ] && ok ".env.stage12-test owner is the effective user" || bad ".env.stage12-test owner mismatch"
  if (( (mode_oct & 63) == 0 )) && (( (mode_oct & 256) != 0 )); then
    ok ".env.stage12-test mode is 0600 or stricter"
  else
    bad ".env.stage12-test mode is not 0600 or stricter"
  fi
else
  bad ".env.stage12-test is missing, a symlink, or not a regular file"
fi

echo "== frozen migrations and lock key =="
MIGRATIONS=(
  01_extensions_roles.sql 02_base.sql 03_inventory.sql 04_credentials.sql
  05_jobs_registry.sql 06_hypertables.sql 07_events_alerts.sql
  08_discovery_topo.sql 09_users_security.sql 10_ops.sql 11_rls.sql
)
for name in "${MIGRATIONS[@]}"; do
  path="db/migrations/$name"
  work_sum="$(sha256sum "$path" | awk '{print $1}')"
  head_sum="$(git show "HEAD:$path" | sha256sum | awk '{print $1}')"
  if [ "$work_sum" = "$head_sum" ]; then
    ok "frozen migration unchanged: $name"
  else
    bad "frozen migration changed: $name"
  fi
done
unexpected_migration_diff="$(git diff --name-only HEAD -- db/migrations | grep -v '^db/migrations/12_aggregates.sql$' || true)"
if [ -z "$unexpected_migration_diff" ]; then
  ok "only migration 12 differs from HEAD"
else
  bad "unexpected migration diff: $unexpected_migration_diff"
fi
if grep -q 'LOCK_KEY="nms-migrations-01-11"' db/scripts/migrate.sh; then
  ok "historical advisory-lock key preserved"
else
  bad "historical advisory-lock key missing or changed"
fi
if grep -q 'nms-migrations-01-12' db/scripts/migrate.sh; then
  bad "unapproved advisory-lock key present"
else
  ok "no nms-migrations-01-12 lock key"
fi
if grep -q -- '--target stage11\|stage12' db/scripts/migrate.sh; then
  ok "runner exposes explicit stage11/stage12 targets"
else
  bad "runner target selection missing"
fi
if grep -q 'FILES+=("12_aggregates.sql")' db/scripts/migrate.sh; then
  ok "migration 12 is opt-in for the stage12 target"
else
  bad "migration 12 target wiring missing"
fi
if grep -q 'ALTER DEFAULT PRIVILEGES' db/migrations/12_aggregates.sql; then
  bad "migration 12 still grants broad default privileges"
else
  ok "no broad default internal privileges"
fi
if grep -q 'CREATE INDEX' db/migrations/12_aggregates.sql; then
  bad "migration 12 adds an unapproved custom index"
else
  ok "no custom aggregate indexes"
fi
if grep -q 'timescaledb.materialized_only = true' db/migrations/12_aggregates.sql; then
  ok "aggregates are explicitly materialized_only"
else
  bad "materialized_only configuration missing"
fi

echo "== git whitespace =="
if git diff --check >/dev/null 2>&1; then
  ok "git diff --check"
else
  bad "git diff --check"
fi

echo
if [ "$FAIL" -eq 0 ]; then
  echo "stage12-static-check: OK"
else
  echo "stage12-static-check: FAILED"
fi
exit "$FAIL"
