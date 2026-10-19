#!/usr/bin/env bash
# NMS migration runner — stages 01-11. Forward-only, plain SQL.
# Holds ONE PostgreSQL advisory lock for the entire run in a SINGLE psql
# session (lock survives per-file BEGIN/COMMIT because pg_advisory_lock is
# session-level, not xact-level). Fails on checksum drift. No downgrades.
# Already-applied versions with matching checksums are SKIPPED (SQL not
# re-executed); drift still fails.
#
# Stage 11: migrations apply ONLY to the isolated nms_stage11_test target.
# The mandatory preflight below has no bypass and refuses the shared
# nms_test / 55433 environment (see db/scripts/stage11-preflight.sh).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MIG_DIR="${MIGRATIONS_DIR:-$ROOT/db/migrations}"
FILES=("01_extensions_roles.sql" "02_base.sql" "03_inventory.sql" "04_credentials.sql" "05_jobs_registry.sql" "06_hypertables.sql" "07_events_alerts.sql" "08_discovery_topo.sql" "09_users_security.sql" "10_ops.sql" "11_rls.sql")
LOCK_KEY="nms-migrations-01-11"

"$ROOT/db/scripts/stage11-preflight.sh" \
  --env-file "${STAGE11_ENV_FILE:-$ROOT/.env.stage11-test}" --phase full

: "${DATABASE_URL:?DATABASE_URL must be set (see .env.stage11-test.example)}"
PSQL_CMD="${PSQL_CMD:-psql}"
command -v "${PSQL_CMD%% *}" >/dev/null || { echo "psql client not found: $PSQL_CMD" >&2; exit 1; }
command -v sha256sum >/dev/null || { echo "sha256sum not found" >&2; exit 1; }

# Precompute checksums in bash (safe: no SQL interpolation of file contents).
declare -A SUMS
for f in "${FILES[@]}"; do
  SUMS["$f"]="$(sha256sum "$MIG_DIR/$f" | awk '{print $1}')"
done

# Fetch already-applied versions (tolerate fresh DB with no bookkeeping table).
declare -A STORED
STORED_LIST="$("$PSQL_CMD" "$DATABASE_URL" -tA -F'|' -c "SELECT version_num, checksum FROM schema_migrations" 2>/dev/null || true)"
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

TMP="$ROOT/.tmp-nms-migrate-$$.sql"
trap 'rm -f "$TMP"' EXIT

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
"$PSQL_CMD" "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$TMP"
echo "Done. Applied versions:"
"$PSQL_CMD" "$DATABASE_URL" -c "SELECT version_num, substr(checksum,1,12) AS checksum12, applied_at FROM schema_migrations ORDER BY version_num;"
