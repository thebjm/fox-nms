#!/usr/bin/env bash
# Register the six Stage 12 continuous-aggregate refresh policies outside any
# migration transaction. Every window/schedule must be supplied explicitly;
# this script contains no approved defaults and never runs a refresh.
#
# Usage:
#   stage12-refresh-policies.sh \
#     --five-start-offset "..." --five-end-offset "..." --five-schedule "..." \
#     --hour-start-offset "..." --hour-end-offset "..." --hour-schedule "..." \
#     --retention-margin "..."
#
# The Stage 12 preflight and Git/Docker guards run first. Registration is
# idempotent for identical jobs and refuses drift or duplicate jobs. The six
# policy registrations are not atomic; a failed attempt reports which jobs
# pre-existed and which were created, and never removes or reconfigures a
# pre-existing job. The explicit retention margin must be strictly positive and
# keeps each lookback inside its approved source-retention boundary: raw 14
# days for five-minute policies, five-minute 90 days for hourly policies. No
# margin default exists.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SQL_FILE="$ROOT/db/scripts/stage12-refresh-policies.sql"
PREFLIGHT="$ROOT/db/scripts/stage12-preflight.sh"

FIVE_START=""
FIVE_END=""
FIVE_SCHEDULE=""
HOUR_START=""
HOUR_END=""
HOUR_SCHEDULE=""
RETENTION_MARGIN=""
FAULT_VIEW="${STAGE12_REFRESH_POLICY_FAULT_VIEW:-}"
TEST_MODE="${STAGE12_REFRESH_POLICY_TEST_MODE:-}"
PGPASSFILE_TMP=""
PSQL_CONNINFO=""

usage() {
  sed -n '2,21p' "${BASH_SOURCE[0]}"
}

refuse() { echo "stage12-refresh-policies: refused: $1" >&2; exit 2; }

cleanup_credentials() {
  [ -z "$PGPASSFILE_TMP" ] || rm -f -- "$PGPASSFILE_TMP"
}
trap cleanup_credentials EXIT

# psql must never receive the credential-bearing DATABASE_URL as an argument.
# The validated URL is converted to a password-free conninfo backed by a
# short-lived 0600 passfile in the repo root (the existing psql-docker.sh
# wrapper mounts the repo at the same absolute path).
prepare_psql_connection() {
  local setup
  PGPASSFILE_TMP="$(mktemp "$ROOT/.tmp-nms-stage12-pgpass-XXXXXX")" ||
    refuse "could not create credential passfile"
  chmod 600 "$PGPASSFILE_TMP" ||
    refuse "could not secure credential passfile"
  setup="$(
    DATABASE_URL="$DATABASE_URL" STAGE12_PGPASSFILE="$PGPASSFILE_TMP" python3 - <<'PY'
import os
import sys
import urllib.parse

from psycopg.conninfo import make_conninfo

try:
    parsed = urllib.parse.urlsplit(os.environ["DATABASE_URL"])
    if parsed.scheme not in ("postgres", "postgresql"):
        raise ValueError("unsupported URL scheme")
    host = parsed.hostname
    port = parsed.port
    user = urllib.parse.unquote(parsed.username or "")
    password = urllib.parse.unquote(parsed.password or "")
    dbname = urllib.parse.unquote(parsed.path.lstrip("/"))
    if not host or not port or not user or not password or not dbname:
        raise ValueError("incomplete URL")
    fd = os.open(
        os.environ["STAGE12_PGPASSFILE"],
        os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW,
    )
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"{host}:{port}:{dbname}:{user}:{password}\n")
    print(make_conninfo(host=host, port=port, dbname=dbname, user=user,
                        passfile=os.environ["STAGE12_PGPASSFILE"]))
except Exception:
    sys.exit("credential-safe connection setup failed")
PY
  )" || refuse "could not prepare credential-safe psql connection"
  PSQL_CONNINFO="$setup"
  [ -n "$PSQL_CONNINFO" ] ||
    refuse "credential-safe connection setup returned no connection string"
  [ -s "$PGPASSFILE_TMP" ] || refuse "credential passfile is empty"
  [ "$(stat -c '%a' -- "$PGPASSFILE_TMP")" = "600" ] ||
    refuse "credential passfile permissions are not 600"
  unset DATABASE_URL
}

require_interval() {
  local name="$1" value="$2"
  [ -n "$value" ] || refuse "$name is required"
  case "$value" in
    *$'\n'*|*$'\r'*) refuse "$name must be a single-line interval" ;;
  esac
  [[ "$value" =~ ^[0-9]+[[:space:]]+(seconds?|minutes?|hours?|days?|weeks?|months?|years?)([[:space:]]+[0-9]+[[:space:]]+(seconds?|minutes?|hours?|days?|weeks?|months?|years?))*$ ]] ||
    refuse "$name must be a positive interval such as '5 minutes' or '14 days'"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --five-start-offset)   [ $# -ge 2 ] || refuse "--five-start-offset requires a value";   FIVE_START="$2"; shift 2 ;;
    --five-end-offset)     [ $# -ge 2 ] || refuse "--five-end-offset requires a value";     FIVE_END="$2"; shift 2 ;;
    --five-schedule)       [ $# -ge 2 ] || refuse "--five-schedule requires a value";       FIVE_SCHEDULE="$2"; shift 2 ;;
    --hour-start-offset)   [ $# -ge 2 ] || refuse "--hour-start-offset requires a value";   HOUR_START="$2"; shift 2 ;;
    --hour-end-offset)     [ $# -ge 2 ] || refuse "--hour-end-offset requires a value";     HOUR_END="$2"; shift 2 ;;
    --hour-schedule)       [ $# -ge 2 ] || refuse "--hour-schedule requires a value";       HOUR_SCHEDULE="$2"; shift 2 ;;
    --retention-margin)    [ $# -ge 2 ] || refuse "--retention-margin requires a value";    RETENTION_MARGIN="$2"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) refuse "unknown argument: $1" ;;
  esac
done

require_interval "--five-start-offset" "$FIVE_START"
require_interval "--five-end-offset" "$FIVE_END"
require_interval "--five-schedule" "$FIVE_SCHEDULE"
require_interval "--hour-start-offset" "$HOUR_START"
require_interval "--hour-end-offset" "$HOUR_END"
require_interval "--hour-schedule" "$HOUR_SCHEDULE"
require_interval "--retention-margin" "$RETENTION_MARGIN"

if [ -n "$FAULT_VIEW" ]; then
  [ "$TEST_MODE" = "1" ] ||
    refuse "fault injection is test-only and requires STAGE12_REFRESH_POLICY_TEST_MODE=1"
  case "$FAULT_VIEW" in
    metric_if_5m_v1|metric_host_5m_v1|metric_sensor_5m_v1|metric_if_1h_v1|metric_host_1h_v1|metric_sensor_1h_v1) ;;
    *) refuse "fault view is not one of the six Stage 12 aggregate targets" ;;
  esac
fi

"$PREFLIGHT" --mode rerun --phase full --strict-url

: "${DATABASE_URL:?DATABASE_URL must be exported for the Stage 12 target}"
PSQL_CMD="${PSQL_CMD:-psql}"
command -v "${PSQL_CMD%% *}" >/dev/null || { echo "psql client not found: $PSQL_CMD" >&2; exit 1; }

prepare_psql_connection

"$PSQL_CMD" "$PSQL_CONNINFO" -X -v ON_ERROR_STOP=1 \
  -v five_start="$FIVE_START" \
  -v five_end="$FIVE_END" \
  -v five_schedule="$FIVE_SCHEDULE" \
  -v hour_start="$HOUR_START" \
  -v hour_end="$HOUR_END" \
  -v hour_schedule="$HOUR_SCHEDULE" \
  -v retention_margin="$RETENTION_MARGIN" \
  -v fault_view="$FAULT_VIEW" \
  -f "$SQL_FILE"
