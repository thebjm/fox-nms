#!/usr/bin/env bash
# NMS migration runner — stages 01-11 by default, or 01-12 with --target stage12.
# Holds ONE PostgreSQL advisory lock for the entire run in a SINGLE psql
# session (lock survives per-file BEGIN/COMMIT because pg_advisory_lock is
# session-level, not xact-level). Fails on checksum drift. No downgrades.
# Already-applied versions with matching checksums are SKIPPED (SQL not
# re-executed); drift still fails.
#
# Stage 11 remains the default and applies ONLY to the isolated
# nms_stage11_test target. --target stage12 appends migration 12 and applies
# ONLY to the isolated nms_stage12_test target. Each target keeps the same
# historical lock key and schema_migrations ledger. There is no bypass: the
# matching preflight runs below and refuses shared/protected resources.
#
# The --target stage12 path additionally requires a separate owner approval
# artifact (db/tests/stage12_migration12_approval.py). That artifact is NOT
# the Gate 2 probe approval LOCAL-G2-RPROV01-001 and never authorizes
# production execution. The artifact is checked immediately after argument
# parsing, before the preflight and before any Docker, psql, or file access.
#
# The database password is never placed in process arguments: the runner
# writes a mode-0600 libpq passfile and passes host/port/user/database
# through the libpq environment variables.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PATH="$SAFE_PATH"
export PATH
SAFE_INPUT="$ROOT/db/tests/safe_input.py"
MIG_DIR="${MIGRATIONS_DIR:-$ROOT/db/migrations}"
TARGET="stage11"
PSQL_TIMEOUT_SECONDS=900
PSQL_KILL_AFTER_SECONDS=10
umask 077

while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ $# -ge 2 ] || { echo "--target requires stage11 or stage12" >&2; exit 2; }
      TARGET="$2"
      shift 2
      ;;
    --help)
      sed -n '2,26p' "${BASH_SOURCE[0]}"
      exit 0
      ;;
    *)
      echo "unknown argument: $1 (only --target stage11|stage12 is supported)" >&2
      exit 2
      ;;
  esac
done
case "$TARGET" in
  stage11|stage12) : ;;
  *) echo "invalid target '$TARGET' (stage11|stage12)" >&2; exit 2 ;;
esac

unset CALLER_DATABASE_URL
CALLER_DATABASE_URL="${DATABASE_URL:-}"
export -n CALLER_DATABASE_URL

SECRET_ENV_UNSET=(
  -u DATABASE_URL -u CALLER_DATABASE_URL
  -u STAGE12_MAIN_DATABASE_URL -u STAGE12_RUNNER_FAILURE_DATABASE_URL
  -u POSTGRES_PASSWORD -u PGPASSWORD -u PGPASSFILE -u PGHOSTADDR
)

# ---------------------------------------------------------------- migration-12 owner approval
# Fail-closed gate for the isolated Stage 12 migration-12 path. This runs
# before the preflight, before Docker, before psql, and before any file is
# created. The artifact is owner-supplied; the runner never creates one.
if [ "$TARGET" = "stage12" ]; then
  APPROVAL_TOOL="$ROOT/db/tests/stage12_migration12_approval.py"
  APPROVAL_FILE="${STAGE12_MIGRATION12_APPROVAL_FILE:-$ROOT/.stage12-migration12-approval}"
  command -v python3 >/dev/null 2>&1 || {
    echo "migrate: refused: python3 is required to validate the migration-12 approval artifact" >&2
    exit 2
  }
  if ! env "${SECRET_ENV_UNSET[@]}" python3 -B "$APPROVAL_TOOL" --file "$APPROVAL_FILE" >/dev/null; then
    echo "migrate: refused: a valid owner migration-12 approval artifact is required for --target stage12" >&2
    exit 2
  fi
fi

FILES=("01_extensions_roles.sql" "02_base.sql" "03_inventory.sql" "04_credentials.sql" "05_jobs_registry.sql" "06_hypertables.sql" "07_events_alerts.sql" "08_discovery_topo.sql" "09_users_security.sql" "10_ops.sql" "11_rls.sql")
if [ "$TARGET" = "stage12" ]; then
  FILES+=("12_aggregates.sql")
fi
LOCK_KEY="nms-migrations-01-11"

# ---------------------------------------------------------------- stale temp sweep
# Reclaim secret-bearing temporary files left behind by an interrupted run.
# The sweep runs after the migration-12 approval gate, so the authorization
# gate still precedes every filesystem side effect, and before the preflight,
# so residue is reclaimed even when the preflight refuses. It runs before this
# run creates its own passfile, so it can never delete the live secret of the
# current run. Any unsafe matching entry is refused, never deleted, and the
# runner fails closed.
command -v python3 >/dev/null || { echo "migrate: python3 not found" >&2; exit 1; }
env "${SECRET_ENV_UNSET[@]}" python3 -B "$ROOT/db/tests/stage12_stale_temps.py" --root "$ROOT" \
  --pattern '.stage12-pgpass-*' --pattern '.tmp-nms-migrate-*.sql' \
  || {
    echo "migrate: refused: stale temporary files are unsafe; owner review required" >&2
    exit 1
  }

if [ "$TARGET" = "stage11" ]; then
  "$ROOT/db/scripts/stage11-preflight.sh" \
    --env-file "${STAGE11_ENV_FILE:-$ROOT/.env.stage11-test}" --phase full
else
  "$ROOT/db/scripts/stage12-preflight.sh" --mode rerun --phase full --strict-url
fi

: "${DATABASE_URL:?DATABASE_URL must be set for the selected target}"
unset DATABASE_URL
unset STAGE12_MAIN_DATABASE_URL
unset STAGE12_RUNNER_FAILURE_DATABASE_URL
unset POSTGRES_PASSWORD
unset PGPASSWORD
unset PGPASSFILE
unset PGHOSTADDR
PSQL_CANDIDATE="${PSQL_CMD:-}"
if ! PSQL_CMD="$(env -i PATH="$PATH" HOME="${HOME:-/}" python3 -B "$SAFE_INPUT" resolve-psql --root "$ROOT" --candidate "$PSQL_CANDIDATE")"; then
  echo "migrate: refused: PSQL_CMD is not the approved wrapper or trusted local psql" >&2
  exit 1
fi
unset PSQL_CANDIDATE
command -v sha256sum >/dev/null || { echo "sha256sum not found" >&2; exit 1; }
command -v timeout >/dev/null || { echo "migrate: timeout not found" >&2; exit 1; }
psql_bounded() {
  timeout --signal=TERM --kill-after="${PSQL_KILL_AFTER_SECONDS}s" \
    "${PSQL_TIMEOUT_SECONDS}s" "$PSQL_CMD" "$@"
}

# ---------------------------------------------------------------- credential-safe connection
# The password never reaches a process argument list. A mode-0600 passfile is
# created from the validated URL and libpq variables are exported instead.
PASSFILE=""
TMP=""
cleanup_secrets() {
  local status=$?
  [ -z "$TMP" ] || rm -f -- "$TMP" || true
  [ -z "$PASSFILE" ] || rm -f -- "$PASSFILE" || true
  return "$status"
}
trap cleanup_secrets EXIT
trap 'cleanup_secrets || true; exit 130' INT
trap 'cleanup_secrets || true; exit 143' TERM

PASSFILE="$(mktemp "$ROOT/.stage12-pgpass-XXXXXX")" || {
  echo "migrate: cannot create the database passfile" >&2
  exit 1
}
chmod 600 "$PASSFILE"
if ! PG_EXPORTS="$(
  printf '%s' "$CALLER_DATABASE_URL" |
    env "${SECRET_ENV_UNSET[@]}" python3 -B \
      "$ROOT/db/tests/stage12_passfile.py" \
      --url-stdin --out "$PASSFILE" --shell
)"; then
  cleanup_secrets || true
  echo "migrate: cannot prepare the database passfile" >&2
  exit 1
fi
eval "$PG_EXPORTS"
unset CALLER_DATABASE_URL
unset PG_EXPORTS

# Precompute checksums in bash (safe: no SQL interpolation of file contents).
declare -A SUMS
for f in "${FILES[@]}"; do
  SUMS["$f"]="$(sha256sum "$MIG_DIR/$f" | awk '{print $1}')"
done

# Verify the ledger independently. A timeout or failed query must never be
# interpreted as an empty ledger; only a successfully confirmed absent table is
# tolerated for a fresh DB.
declare -A STORED
LEDGER_STATE="$(psql_bounded -X -w -tA -c "SELECT to_regclass('public.schema_migrations') IS NOT NULL" 2>/dev/null)" || {
  echo "migrate: refused: cannot verify the migration ledger; no migrations applied" >&2
  cleanup_secrets || true
  exit 1
}
case "$LEDGER_STATE" in
  t)
    if ! STORED_LIST="$(psql_bounded -X -w -tA -F'|' -c "SELECT version_num, checksum FROM public.schema_migrations" 2>/dev/null)"; then
      echo "migrate: refused: cannot read the migration ledger; no migrations applied" >&2
      cleanup_secrets || true
      exit 1
    fi
    ;;
  f)
    STORED_LIST=""
    ;;
  *)
    echo "migrate: refused: migration ledger check returned an unexpected result; no migrations applied" >&2
    cleanup_secrets || true
    exit 1
    ;;
esac
while IFS='|' read -r ver sum; do
  [ -z "${ver:-}" ] && continue
  STORED["$ver"]="$sum"
done <<< "$STORED_LIST"

# Bash pre-check: drift fails fast; matching checksums are marked SKIP.
declare -a PENDING=()
declare -a SKIPPED=()
for f in "${FILES[@]}"; do
  ver="${f%.sql}"
  if [ -n "${STORED[$ver]:-}" ]; then
    if [ "${STORED[$ver]}" != "${SUMS[$f]}" ]; then
      echo "checksum drift for $ver: stored ${STORED[$ver]}, file ${SUMS[$f]}" >&2
      exit 1
    fi
    SKIPPED+=("$ver")
  else
    PENDING+=("$ver")
  fi
done

TMP="$(mktemp "$ROOT/.tmp-nms-migrate-XXXXXX.sql")" || {
  cleanup_secrets || true
  echo "migrate: cannot create the migration SQL file" >&2
  exit 1
}
chmod 600 "$TMP"
trap cleanup_secrets EXIT

{
  echo "-- single-session migration run; lock held throughout"
  echo "SELECT pg_advisory_lock(hashtext('$LOCK_KEY'));"
  for f in "${FILES[@]}"; do
    ver="${f%.sql}"
    sum="${SUMS[$f]}"
    # Escape single quotes for SQL literal (checksums are hex, but be safe).
    esc_sum="${sum//\'/\'\'}"
    cat <<EOF
-- ---- $f ($ver) ----
DO \$\$
DECLARE v_stored TEXT;
BEGIN
  SELECT checksum INTO v_stored FROM schema_migrations WHERE version_num = '$ver';
  -- All drift checks run up-front inside the lock before any apply, so on a
  -- fresh DB schema_migrations may not exist yet: no stored checksum means
  -- no drift for any version. Bash pre-check already failed fast on drift
  -- for applied versions; this in-session check is defense-in-depth.
  IF FOUND AND v_stored IS DISTINCT FROM '$esc_sum' THEN
    RAISE EXCEPTION 'checksum drift for %: stored %, file %', '$ver', v_stored, '$esc_sum';
  END IF;
EXCEPTION WHEN undefined_table THEN
  NULL;
END
\$\$;
EOF
  done
  for ver in "${PENDING[@]}"; do
    f="$ver.sql"
    sum="${SUMS[$f]}"
    esc_sum="${sum//\'/\'\'}"
    cat <<EOF
-- ---- apply $ver (pending) ----
BEGIN;
\\ir $MIG_DIR/$f
INSERT INTO schema_migrations (version_num, checksum) VALUES ('$ver', '$esc_sum')
  ON CONFLICT (version_num) DO NOTHING;
COMMIT;
EOF
  done
  for ver in "${SKIPPED[@]}"; do
    echo "\\echo '-- SKIP $ver (already applied, checksum verified)'"
  done
  echo "SELECT pg_advisory_unlock(hashtext('$LOCK_KEY'));"
} > "$TMP"

echo "Applying ${#PENDING[@]} migration(s), skipping ${#SKIPPED[@]} with single-session advisory lock..."
psql_bounded -X -w -v ON_ERROR_STOP=1 -f "$TMP"
echo "Done. Applied versions:"
psql_bounded -X -w -c "SELECT version_num, substr(checksum,1,12) AS checksum12, applied_at FROM public.schema_migrations ORDER BY version_num;"
