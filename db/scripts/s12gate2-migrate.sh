#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${S12GATE2_ENV_FILE:-$ROOT/.env.s12gate2}"
MIG_DIR="$ROOT/db/migrations"
SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ENV_HELPER="$ROOT/db/tests/s12gate2_env.py"
GUARD="$ROOT/db/tests/s12gate2_guard.py"
LOCK_KEY="nms-s12gate2-migrations-01-12"

refuse() { echo "s12gate2 migrate: $*" >&2; exit 1; }

for key in PYTHON PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONINSPECT PYTHONUSERBASE PYTHONSAFEPATH; do
  [ -z "${!key+x}" ] || refuse "inherited $key override is not allowed"
done
export PATH="$SAFE_PATH"
PYTHON="/usr/bin/python3"
[ -x "$PYTHON" ] || PYTHON="/usr/local/bin/python3"
[ -x "$PYTHON" ] || refuse "python3 is unavailable at the approved path"
unset PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONINSPECT PYTHONUSERBASE PYTHONSAFEPATH

[ -f "$ENV_FILE" ] || refuse "env file is missing: $ENV_FILE"
[ ! -L "$ENV_FILE" ] || refuse "env file must not be a symlink"

"$PYTHON" -B "$ENV_HELPER" --env-file "$ENV_FILE" --check || refuse "environment validation failed"
"$PYTHON" -B "$GUARD" existing --env-file "$ENV_FILE" || refuse "guard validation failed"
PSQL_CMD="$("$PYTHON" -B "$ENV_HELPER" --env-file "$ENV_FILE" --print-psql-cmd)" || refuse "PSQL_CMD validation failed"
command -v sha256sum >/dev/null || refuse "sha256sum is unavailable"

cleanup_stale_temps() {
  local stale
  for stale in "$ROOT"/.s12gate2-pgpass-* "$ROOT"/.tmp-s12gate2-migrate-*.sql; do
    [ -e "$stale" ] || continue
    [ ! -L "$stale" ] && [ -f "$stale" ] || refuse "unsafe stale temp path: $stale"
    [ "$(stat -c '%u' -- "$stale")" = "$(id -u)" ] || refuse "unsafe stale temp owner: $stale"
    [ "$(stat -c '%a' -- "$stale")" = "600" ] || refuse "unsafe stale temp mode: $stale"
    rm -f -- "$stale"
  done
}

cleanup_stale_temps

FILES=(
  01_extensions_roles.sql
  02_base.sql
  03_inventory.sql
  04_credentials.sql
  05_jobs_registry.sql
  06_hypertables.sql
  07_events_alerts.sql
  08_discovery_topo.sql
  09_users_security.sql
  10_ops.sql
  11_rls.sql
  12_aggregates.sql
)
for name in "${FILES[@]}"; do
  [ -f "$MIG_DIR/$name" ] || refuse "migration is missing: $name"
  [ ! -L "$MIG_DIR/$name" ] || refuse "migration must not be a symlink: $name"
done

PASSFILE="$(mktemp "$ROOT/.s12gate2-pgpass-XXXXXX")" || refuse "cannot create passfile"
TMP="$(mktemp "$ROOT/.tmp-s12gate2-migrate-XXXXXX.sql")" || { rm -f "$PASSFILE"; refuse "cannot create SQL file"; }
cleanup() { rm -f "$TMP" "$PASSFILE"; }
trap cleanup EXIT
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM

"$PYTHON" -B "$ENV_HELPER" --env-file "$ENV_FILE" --write-passfile "$PASSFILE" || refuse "cannot write passfile"
eval "$("$PYTHON" -B "$ENV_HELPER" --env-file "$ENV_FILE" --libpq-shell --passfile "$PASSFILE")" || refuse "cannot prepare libpq environment"

IDENTITY="$("$PSQL_CMD" -X -v ON_ERROR_STOP=1 -tA -c "SELECT current_database() || '|' || current_user")" \
  || refuse "cannot verify psql target identity"
[ "$IDENTITY" = "nms_s12gate2|nms_s12gate2" ] || refuse "psql target identity mismatch"

declare -A SUMS
for f in "${FILES[@]}"; do
  SUMS["$f"]="$(sha256sum "$MIG_DIR/$f" | awk '{print $1}')"
done

HAS_LEDGER="$("$PSQL_CMD" -X -v ON_ERROR_STOP=1 -tA -c "SELECT to_regclass('public.schema_migrations') IS NOT NULL")" \
  || refuse "cannot inspect migration ledger"
case "$HAS_LEDGER" in
  t|true) : ;;
  f|false) HAS_LEDGER=f ;;
  *) refuse "unexpected migration ledger state" ;;
esac

declare -A STORED
if [ "$HAS_LEDGER" = t ]; then
  STORED_LIST="$("$PSQL_CMD" -X -v ON_ERROR_STOP=1 -tA -F'|' \
    -c "SELECT version_num, checksum FROM public.schema_migrations ORDER BY version_num")" \
    || refuse "cannot read migration ledger"
  while IFS='|' read -r version checksum; do
    [ -z "${version:-}" ] && continue
    STORED["$version"]="$checksum"
  done <<< "$STORED_LIST"
fi

declare -a PENDING=()
declare -a SKIPPED=()
for f in "${FILES[@]}"; do
  version="${f%.sql}"
  if [ -n "${STORED[$version]:-}" ]; then
    [ "${STORED[$version]}" = "${SUMS[$f]}" ] \
      || refuse "checksum drift for $version"
    SKIPPED+=("$version")
  else
    PENDING+=("$version")
  fi
done

{
  echo "-- nms-s12gate2 disposable probe migration run"
  echo "SELECT pg_advisory_lock(hashtext('$LOCK_KEY'));"
  for f in "${FILES[@]}"; do
    version="${f%.sql}"
    checksum="${SUMS[$f]}"
    cat <<EOF
DO \$\$
DECLARE v_stored TEXT;
BEGIN
  SELECT checksum INTO v_stored FROM public.schema_migrations WHERE version_num = '$version';
  IF FOUND AND v_stored IS DISTINCT FROM '$checksum' THEN
    RAISE EXCEPTION 'checksum drift for %: stored %, file %', '$version', v_stored, '$checksum';
  END IF;
EXCEPTION WHEN undefined_table THEN
  NULL;
END
\$\$;
EOF
  done
  for version in "${PENDING[@]}"; do
    f="$version.sql"
    checksum="${SUMS[$f]}"
    cat <<EOF
BEGIN;
EOF
    cat "$MIG_DIR/$f"
    cat <<EOF

INSERT INTO public.schema_migrations (version_num, checksum) VALUES ('$version', '$checksum')
  ON CONFLICT (version_num) DO NOTHING;
COMMIT;
EOF
  done
  for version in "${SKIPPED[@]}"; do
    echo "-- SKIP $version (already applied, checksum verified)"
  done
  echo "SELECT pg_advisory_unlock(hashtext('$LOCK_KEY'));"
} > "$TMP"

echo "s12gate2 migrate: applying ${#PENDING[@]} migration(s), skipping ${#SKIPPED[@]}"
"$PSQL_CMD" -X -v ON_ERROR_STOP=1 -f "$TMP" || refuse "migration execution failed"

COUNT="$("$PSQL_CMD" -X -v ON_ERROR_STOP=1 -tA -c "SELECT count(*) FROM public.schema_migrations")" \
  || refuse "cannot verify migration ledger"
[ "$COUNT" = "12" ] || refuse "migration ledger does not contain exactly 12 versions"

LEDGER="$("$PSQL_CMD" -X -v ON_ERROR_STOP=1 -tA -F'|' \
  -c "SELECT version_num, checksum FROM public.schema_migrations ORDER BY version_num")" \
  || refuse "cannot verify migration checksums"
declare -A VERIFIED
while IFS='|' read -r version checksum; do
  [ -z "${version:-}" ] && continue
  VERIFIED["$version"]="$checksum"
done <<< "$LEDGER"
for f in "${FILES[@]}"; do
  version="${f%.sql}"
  [ "${VERIFIED[$version]:-}" = "${SUMS[$f]}" ] || refuse "ledger checksum mismatch for $version"
done
for version in "${!VERIFIED[@]}"; do
  case "$version" in
    01_extensions_roles|02_base|03_inventory|04_credentials|05_jobs_registry|06_hypertables|07_events_alerts|08_discovery_topo|09_users_security|10_ops|11_rls|12_aggregates) : ;;
    *) refuse "unexpected migration version in ledger: $version" ;;
  esac
done

echo "s12gate2 migrate: OK (12 versions verified)"
