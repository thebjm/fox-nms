#!/usr/bin/env bash
# Stage 12 bounded, resumable backfill executor. It never runs automatically.
#
# Usage:
#   stage12-backfill.sh --tier both --from T --to T \
#     --five-batch INTERVAL --hour-batch INTERVAL \
#     --max-operations N --statement-timeout INTERVAL \
#     --retention-margin INTERVAL
#
# T must be an ISO-8601 timestamp using 'T', with Z or a numeric offset, and
# hour-aligned. The range must be an exact multiple of both batches and must
# end at or before the current UTC hour boundary. Batches must be supplied
# explicitly and be multiples of 5 minutes (five) and one hour (hour).
#
# --tier selects five, both, or hour. The 5-minute aggregates are completed
# -- before any hourly aggregate; each hourly range waits for complete 5-minute
# -- source checkpoints. --max-operations is an explicit aggregate-range work
# -- budget. A separate structural ceiling is derived from the approved retention
# -- limits and the smallest approved bucket widths. --statement-timeout bounds
# -- every SQL statement. The explicit retention margin must be positive and keeps
# -- ranges strictly inside the applicable source-retention boundary (raw 14 days,
# -- five-minute 90 days). No numeric budget, timeout, or margin default exists.
#
# The executor holds a session advisory lock, runs refresh/checkpoint statements
# as app_tenant_cagg_owner (the dedicated LOGIN aggregate owner) without
# BEGIN/COMMIT, and records a checkpoint only after a successful bounded
# refresh. The caller must be authorized to SET ROLE to that owner; the owner
# has no membership in app_tenant_owner or tenant roles. Refresh and checkpoint
# insertion are not atomic: a crash between them may safely repeat the same
# refresh range.
# Completed ranges are never refreshed again. Source mutations after a
# checkpoint are not retroactively applied.
#
# Range generation is checked for producer exit status, expected count, exact
# two-field timestamp output, and malformed output; bounded staging files are
# removed on exit. Hourly source coverage requires aligned, non-overlapping
# 5-minute checkpoints for every bucket and matching materialized rows where raw
# source rows are still present. Checkpoint rows do not carry a source-dataset
# identity or an unforgeable completion marker, so this is a structural and
# data-presence check, not proof that the historical source was unchanged.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PREFLIGHT="$ROOT/db/scripts/stage12-preflight.sh"

TIER=""
FROM_TS=""
TO_TS=""
FIVE_BATCH=""
HOUR_BATCH=""
MAX_OPERATIONS=""
STATEMENT_TIMEOUT=""
RETENTION_MARGIN=""
FIVE_RANGES=()
HOUR_RANGES=()
RANGE_TMP_FILES=()
TMP=""
PGPASSFILE_TMP=""
PSQL_CONNINFO=""

usage() {
  sed -n '2,37p' "${BASH_SOURCE[0]}"
}

refuse() { echo "stage12-backfill: refused: $1" >&2; exit 2; }

cleanup_temps() {
  local f
  if [ "${#RANGE_TMP_FILES[@]}" -gt 0 ]; then
    for f in "${RANGE_TMP_FILES[@]}"; do
      [ -z "$f" ] || rm -f -- "$f"
    done
  fi
  [ -z "$TMP" ] || rm -f -- "$TMP"
  [ -z "$PGPASSFILE_TMP" ] || rm -f -- "$PGPASSFILE_TMP"
}
trap cleanup_temps EXIT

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

require_timestamp() {
  local name="$1" value="$2"
  [ -n "$value" ] || refuse "$name is required"
  [[ "$value" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:?[0-9]{2})$ ]] ||
    refuse "$name must be an ISO-8601 timestamp (T form) with Z or numeric offset"
}

require_batch_interval() {
  local name="$1" value="$2"
  [ -n "$value" ] || refuse "$name is required"
  case "$value" in
    *$'\n'*|*$'\r'*) refuse "$name must be a single-line interval" ;;
  esac
  [[ "$value" =~ ^[0-9]+[[:space:]]+(seconds?|minutes?|hours?|days?|weeks?)([[:space:]]+[0-9]+[[:space:]]+(seconds?|minutes?|hours?|days?|weeks?))*$ ]] ||
    refuse "$name must be a positive interval using seconds/minutes/hours/days/weeks"
}

require_tier() {
  local value="$1"
  [ -n "$value" ] || refuse "--tier is required (five|both|hour)"
  case "$value" in
    five|both|hour) : ;;
    *) refuse "--tier must be five, both, or hour" ;;
  esac
}

require_positive_integer() {
  local name="$1" value="$2"
  [ -n "$value" ] || refuse "$name is required"
  [[ "$value" =~ ^[1-9][0-9]*$ ]] || refuse "$name must be a positive integer"
  [ "${#value}" -le 18 ] || refuse "$name is too large"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --tier)             [ $# -ge 2 ] || refuse "--tier requires a value";             TIER="$2"; shift 2 ;;
    --from)             [ $# -ge 2 ] || refuse "--from requires a value";             FROM_TS="$2"; shift 2 ;;
    --to)               [ $# -ge 2 ] || refuse "--to requires a value";               TO_TS="$2"; shift 2 ;;
    --five-batch)       [ $# -ge 2 ] || refuse "--five-batch requires a value";       FIVE_BATCH="$2"; shift 2 ;;
    --hour-batch)       [ $# -ge 2 ] || refuse "--hour-batch requires a value";       HOUR_BATCH="$2"; shift 2 ;;
    --max-operations)   [ $# -ge 2 ] || refuse "--max-operations requires a value";   MAX_OPERATIONS="$2"; shift 2 ;;
    --statement-timeout) [ $# -ge 2 ] || refuse "--statement-timeout requires a value"; STATEMENT_TIMEOUT="$2"; shift 2 ;;
    --retention-margin) [ $# -ge 2 ] || refuse "--retention-margin requires a value"; RETENTION_MARGIN="$2"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) refuse "unknown argument: $1" ;;
  esac
done

require_tier "$TIER"
require_timestamp "--from" "$FROM_TS"
require_timestamp "--to" "$TO_TS"
require_batch_interval "--five-batch" "$FIVE_BATCH"
require_batch_interval "--hour-batch" "$HOUR_BATCH"
require_positive_integer "--max-operations" "$MAX_OPERATIONS"
require_batch_interval "--statement-timeout" "$STATEMENT_TIMEOUT"
require_batch_interval "--retention-margin" "$RETENTION_MARGIN"

"$PREFLIGHT" --mode rerun --phase full --strict-url

: "${DATABASE_URL:?DATABASE_URL must be exported for the Stage 12 target}"
PSQL_CMD="${PSQL_CMD:-psql}"
command -v "${PSQL_CMD%% *}" >/dev/null || { echo "psql client not found: $PSQL_CMD" >&2; exit 1; }

prepare_psql_connection

inputs_ok="$("$PSQL_CMD" "$PSQL_CONNINFO" -X -v ON_ERROR_STOP=1 -tA \
  -v tier="$TIER" -v from_ts="$FROM_TS" -v to_ts="$TO_TS" \
  -v five_batch="$FIVE_BATCH" -v hour_batch="$HOUR_BATCH" \
  -v statement_timeout="$STATEMENT_TIMEOUT" \
  -v retention_margin="$RETENTION_MARGIN" \
  -c "SELECT (
        :'from_ts'::timestamptz < :'to_ts'::timestamptz
        AND extract(epoch FROM :'from_ts'::timestamptz)::bigint % 3600 = 0
        AND extract(epoch FROM :'to_ts'::timestamptz)::bigint % 3600 = 0
        AND :'to_ts'::timestamptz <= date_trunc('hour', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
        AND :'retention_margin'::interval > interval '0'
        AND :'statement_timeout'::interval > interval '0'
        AND (
          (:'tier' IN ('five','both') AND :'retention_margin'::interval < interval '14 days')
          OR (:'tier' = 'hour' AND :'retention_margin'::interval < interval '90 days')
        )
        AND CASE :'tier'
          WHEN 'five' THEN
            :'from_ts'::timestamptz >= now() - (interval '14 days' - :'retention_margin'::interval)
          WHEN 'both' THEN
            :'from_ts'::timestamptz >= now() - (interval '14 days' - :'retention_margin'::interval)
          WHEN 'hour' THEN
            :'from_ts'::timestamptz >= now() - (interval '90 days' - :'retention_margin'::interval)
        END
        AND extract(epoch FROM :'five_batch'::interval)::bigint > 0
        AND extract(epoch FROM :'five_batch'::interval)::bigint % 300 = 0
        AND extract(epoch FROM :'hour_batch'::interval)::bigint > 0
        AND extract(epoch FROM :'hour_batch'::interval)::bigint % 3600 = 0
        AND :'five_batch'::interval <= (:'to_ts'::timestamptz - :'from_ts'::timestamptz)
        AND :'hour_batch'::interval <= (:'to_ts'::timestamptz - :'from_ts'::timestamptz)
        AND mod(
          extract(epoch FROM (:'to_ts'::timestamptz - :'from_ts'::timestamptz))::bigint,
          extract(epoch FROM :'five_batch'::interval)::bigint
        ) = 0
        AND mod(
          extract(epoch FROM (:'to_ts'::timestamptz - :'from_ts'::timestamptz))::bigint,
          extract(epoch FROM :'hour_batch'::interval)::bigint
        ) = 0
      );")"
[ "$inputs_ok" = "t" ] ||
  refuse "range must be increasing, hour-aligned, end at or before the current UTC hour, stay inside tier retention minus the positive margin, use a positive statement timeout, and be an exact multiple of both batches"

hard_max_operations="$("$PSQL_CMD" "$PSQL_CONNINFO" -X -v ON_ERROR_STOP=1 -tA \
  -v tier="$TIER" -v from_ts="$FROM_TS" -v to_ts="$TO_TS" \
  -c "SELECT 3 * (
        CASE WHEN :'tier' IN ('five','both') THEN
          floor(extract(epoch FROM (:'to_ts'::timestamptz - :'from_ts'::timestamptz)) / 300)
        ELSE 0 END
        + CASE WHEN :'tier' IN ('hour','both') THEN
          floor(extract(epoch FROM (:'to_ts'::timestamptz - :'from_ts'::timestamptz)) / 3600)
        ELSE 0 END
      )::bigint;")"
[[ "$hard_max_operations" =~ ^[0-9]+$ ]] ||
  refuse "could not compute the structural operation ceiling"
[ "$hard_max_operations" -gt 0 ] ||
  refuse "structural operation ceiling is zero"

generate_ranges() {
  local batch="$1"
  "$PSQL_CMD" "$PSQL_CONNINFO" -X -v ON_ERROR_STOP=1 -tA -F'|' \
    -v from_ts="$FROM_TS" -v to_ts="$TO_TS" -v batch="$batch" \
    -c "SELECT
          to_char(g AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'),
          to_char((g + :'batch'::interval) AT TIME ZONE 'UTC',
                  'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')
        FROM generate_series(
          :'from_ts'::timestamptz,
          :'to_ts'::timestamptz - :'batch'::interval,
          :'batch'::interval
        ) AS g;"
}

expected_range_count() {
  local batch="$1"
  "$PSQL_CMD" "$PSQL_CONNINFO" -X -v ON_ERROR_STOP=1 -tA \
    -v from_ts="$FROM_TS" -v to_ts="$TO_TS" -v batch="$batch" \
    -c "SELECT count(*)
        FROM generate_series(
          :'from_ts'::timestamptz,
          :'to_ts'::timestamptz - :'batch'::interval,
          :'batch'::interval
        ) AS g;"
}

check_range_file() {
  local label="$1" file="$2" expected="$3"
  local actual start end extra
  actual="$(wc -l < "$file" | tr -d '[:space:]')"
  [ "$actual" = "$expected" ] ||
    refuse "$label range generator produced $actual ranges; expected $expected"
  while IFS='|' read -r start end extra; do
    [ -n "$start" ] && [ -n "$end" ] && [ -z "$extra" ] ||
      refuse "$label range generator produced malformed output"
    [[ "$start" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}(:?[0-9]{2})?)$ ]] &&
      [[ "$end" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}(:?[0-9]{2})?)$ ]] ||
      refuse "$label range generator produced malformed output"
  done < "$file"
}

load_ranges() {
  local label="$1" batch="$2" expected out_file
  if ! expected="$(expected_range_count "$batch")"; then
    refuse "$label expected range count failed"
  fi
  [[ "$expected" =~ ^[1-9][0-9]*$ ]] ||
    refuse "$label range generator produced an invalid expected count"

  out_file="$(mktemp "$ROOT/.tmp-nms-stage12-$label-ranges-XXXXXX")"
  RANGE_TMP_FILES+=("$out_file")
  if ! generate_ranges "$batch" > "$out_file"; then
    refuse "$label range generator failed"
  fi
  check_range_file "$label" "$out_file" "$expected"
  case "$label" in
    five) mapfile -t FIVE_RANGES < "$out_file" ;;
    hour) mapfile -t HOUR_RANGES < "$out_file" ;;
    *) refuse "unknown range label: $label" ;;
  esac
}

if [ "$TIER" = "five" ] || [ "$TIER" = "both" ]; then
  load_ranges five "$FIVE_BATCH"
fi
if [ "$TIER" = "hour" ] || [ "$TIER" = "both" ]; then
  load_ranges hour "$HOUR_BATCH"
fi

if [ "$TIER" = "five" ]; then
  [ "${#FIVE_RANGES[@]}" -gt 0 ] || refuse "no 5-minute ranges generated"
elif [ "$TIER" = "hour" ]; then
  [ "${#HOUR_RANGES[@]}" -gt 0 ] || refuse "no hourly ranges generated"
else
  [ "${#FIVE_RANGES[@]}" -gt 0 ] || refuse "no 5-minute ranges generated"
  [ "${#HOUR_RANGES[@]}" -gt 0 ] || refuse "no hourly ranges generated"
fi

requested_operations=$(( 3 * (${#FIVE_RANGES[@]} + ${#HOUR_RANGES[@]}) ))
[ "$requested_operations" -le "$MAX_OPERATIONS" ] ||
  refuse "operation budget exceeded: requested $requested_operations, max $MAX_OPERATIONS"
[ "$requested_operations" -le "$hard_max_operations" ] ||
  refuse "structural operation ceiling exceeded: requested $requested_operations, ceiling $hard_max_operations"

TMP="$(mktemp "$ROOT/.tmp-nms-stage12-backfill-XXXXXX.sql")"

emit_five() {
  local aggregate="$1" start="$2" end="$3"
  cat <<EOF
SELECT NOT EXISTS (
  SELECT 1 FROM public.metric_aggregate_checkpoints c
  WHERE c.aggregate_name = '$aggregate'
    AND c.range_start < '$end'::timestamptz
    AND c.range_end > '$start'::timestamptz
    AND (
      mod(extract(epoch FROM c.range_start)::bigint, 300) <> 0
      OR mod(extract(epoch FROM c.range_end)::bigint, 300) <> 0
    )
) AS stage12_aligned
\gset
\if :stage12_aligned
\else
DO \$\$BEGIN RAISE EXCEPTION 'backfill 5-minute checkpoint misaligned for $aggregate at $start'; END\$\$;
\endif
SELECT EXISTS (
  SELECT 1 FROM public.metric_aggregate_checkpoints
  WHERE aggregate_name = '$aggregate'
    AND range_start = '$start'::timestamptz
    AND range_end = '$end'::timestamptz
) AS stage12_done,
EXISTS (
  SELECT 1 FROM public.metric_aggregate_checkpoints
  WHERE aggregate_name = '$aggregate'
    AND range_start < '$end'::timestamptz
    AND range_end > '$start'::timestamptz
    AND NOT (
      range_start = '$start'::timestamptz
      AND range_end = '$end'::timestamptz
    )
) AS stage12_overlap
\gset
\if :stage12_overlap
DO \$\$BEGIN RAISE EXCEPTION 'backfill checkpoint drift/overlap for $aggregate at $start'; END\$\$;
\endif
\if :stage12_done
\else
CALL refresh_continuous_aggregate('public.$aggregate', '$start'::timestamptz, '$end'::timestamptz);
INSERT INTO public.metric_aggregate_checkpoints
  (aggregate_name, range_start, range_end)
VALUES ('$aggregate', '$start'::timestamptz, '$end'::timestamptz);
\endif
EOF
}

emit_hour() {
  local aggregate="$1" source_aggregate="$2" start="$3" end="$4"
  local raw_table keys conditions
  case "$source_aggregate" in
    metric_if_5m_v1)
      raw_table="metric_if"
      keys="r.interface_id, r.metric, r.counter_bits"
      conditions="AND a.interface_id IS NOT DISTINCT FROM wanted.interface_id
        AND a.metric IS NOT DISTINCT FROM wanted.metric
        AND a.counter_bits IS NOT DISTINCT FROM wanted.counter_bits"
      ;;
    metric_host_5m_v1)
      raw_table="metric_host"
      keys="r.metric"
      conditions="AND a.metric IS NOT DISTINCT FROM wanted.metric"
      ;;
    metric_sensor_5m_v1)
      raw_table="metric_sensor"
      keys="r.sensor_name, r.metric"
      conditions="AND a.sensor_name IS NOT DISTINCT FROM wanted.sensor_name
        AND a.metric IS NOT DISTINCT FROM wanted.metric"
      ;;
    *) echo "unknown source aggregate: $source_aggregate" >&2; exit 1 ;;
  esac
  cat <<EOF
SELECT NOT EXISTS (
  SELECT 1 FROM public.metric_aggregate_checkpoints c
  WHERE c.aggregate_name = '$source_aggregate'
    AND c.range_start < '$end'::timestamptz
    AND c.range_end > '$start'::timestamptz
    AND (
      mod(extract(epoch FROM c.range_start)::bigint, 300) <> 0
      OR mod(extract(epoch FROM c.range_end)::bigint, 300) <> 0
    )
) AS stage12_source_aligned
\gset
\if :stage12_source_aligned
\else
DO \$\$BEGIN RAISE EXCEPTION 'backfill 5-minute checkpoint misaligned for $aggregate at $start'; END\$\$;
\endif
SELECT NOT EXISTS (
  SELECT 1
  FROM public.metric_aggregate_checkpoints a
  JOIN public.metric_aggregate_checkpoints b
    ON b.aggregate_name = a.aggregate_name
   AND b.range_start < a.range_end
   AND b.range_end > a.range_start
   AND (
     b.range_start <> a.range_start
     OR b.range_end <> a.range_end
   )
  WHERE a.aggregate_name = '$source_aggregate'
    AND a.range_start < '$end'::timestamptz
    AND a.range_end > '$start'::timestamptz
) AS stage12_source_no_overlap
\gset
\if :stage12_source_no_overlap
\else
DO \$\$BEGIN RAISE EXCEPTION 'backfill 5-minute checkpoint overlap for $aggregate at $start'; END\$\$;
\endif
SELECT NOT EXISTS (
  SELECT 1
  FROM generate_series(
    '$start'::timestamptz,
    '$end'::timestamptz - interval '5 minutes',
    interval '5 minutes'
  ) AS s
  WHERE NOT EXISTS (
    SELECT 1 FROM public.metric_aggregate_checkpoints c
    WHERE c.aggregate_name = '$source_aggregate'
      AND c.range_start <= s
      AND c.range_end >= s + interval '5 minutes'
  )
) AS stage12_covered
\gset
\if :stage12_covered
\else
DO \$\$BEGIN RAISE EXCEPTION 'backfill 5-minute coverage incomplete for $aggregate at $start'; END\$\$;
\endif
SELECT NOT EXISTS (
  SELECT 1
  FROM (
    SELECT DISTINCT
      time_bucket(interval '5 minutes', r.time) AS bucket,
      r.org_id, r.site_id, r.device_id, $keys
    FROM public.$raw_table r
    WHERE r.time >= '$start'::timestamptz
      AND r.time < '$end'::timestamptz
  ) AS wanted
  WHERE NOT EXISTS (
    SELECT 1
    FROM public.$source_aggregate a
    WHERE a.bucket = wanted.bucket
      AND a.org_id IS NOT DISTINCT FROM wanted.org_id
      AND a.site_id IS NOT DISTINCT FROM wanted.site_id
      AND a.device_id IS NOT DISTINCT FROM wanted.device_id
      $conditions
  )
) AS stage12_source_data_present
\gset
\if :stage12_source_data_present
\else
DO \$\$BEGIN RAISE EXCEPTION 'backfill 5-minute materialized data missing for $aggregate at $start'; END\$\$;
\endif
SELECT NOT EXISTS (
  SELECT 1 FROM public.metric_aggregate_checkpoints c
  WHERE c.aggregate_name = '$aggregate'
    AND c.range_start < '$end'::timestamptz
    AND c.range_end > '$start'::timestamptz
    AND (
      mod(extract(epoch FROM c.range_start)::bigint, 3600) <> 0
      OR mod(extract(epoch FROM c.range_end)::bigint, 3600) <> 0
    )
) AS stage12_target_aligned
\gset
\if :stage12_target_aligned
\else
DO \$\$BEGIN RAISE EXCEPTION 'backfill hourly checkpoint misaligned for $aggregate at $start'; END\$\$;
\endif
SELECT EXISTS (
  SELECT 1 FROM public.metric_aggregate_checkpoints
  WHERE aggregate_name = '$aggregate'
    AND range_start = '$start'::timestamptz
    AND range_end = '$end'::timestamptz
) AS stage12_done,
EXISTS (
  SELECT 1 FROM public.metric_aggregate_checkpoints
  WHERE aggregate_name = '$aggregate'
    AND range_start < '$end'::timestamptz
    AND range_end > '$start'::timestamptz
    AND NOT (
      range_start = '$start'::timestamptz
      AND range_end = '$end'::timestamptz
    )
) AS stage12_overlap
\gset
\if :stage12_overlap
DO \$\$BEGIN RAISE EXCEPTION 'backfill checkpoint drift/overlap for $aggregate at $start'; END\$\$;
\endif
\if :stage12_done
\else
CALL refresh_continuous_aggregate('public.$aggregate', '$start'::timestamptz, '$end'::timestamptz);
INSERT INTO public.metric_aggregate_checkpoints
  (aggregate_name, range_start, range_end)
VALUES ('$aggregate', '$start'::timestamptz, '$end'::timestamptz);
\endif
EOF
}

{
  echo "-- Stage 12 backfill; one session, no explicit transaction."
  echo "SELECT pg_try_advisory_lock(hashtext('nms-stage12-backfill')) AS stage12_locked"
  echo "\\gset"
  echo "\\if :stage12_locked"
  echo "\\else"
  echo "DO \$\$BEGIN RAISE EXCEPTION 'stage12-backfill: advisory lock is held by another run'; END\$\$;"
  echo "\\endif"
  echo "SET statement_timeout = :'statement_timeout';"
  echo "SET ROLE app_tenant_cagg_owner;"
  if [ "$TIER" != "hour" ]; then
    for aggregate in metric_if_5m_v1 metric_host_5m_v1 metric_sensor_5m_v1; do
      for range in "${FIVE_RANGES[@]}"; do
        IFS='|' read -r start end <<< "$range"
        emit_five "$aggregate" "$start" "$end"
      done
    done
  fi
  if [ "$TIER" != "five" ]; then
    for pair in "metric_if_5m_v1:metric_if_1h_v1" "metric_host_5m_v1:metric_host_1h_v1" "metric_sensor_5m_v1:metric_sensor_1h_v1"; do
      source_aggregate="${pair%%:*}"
      aggregate="${pair##*:}"
      for range in "${HOUR_RANGES[@]}"; do
        IFS='|' read -r start end <<< "$range"
        emit_hour "$aggregate" "$source_aggregate" "$start" "$end"
      done
    done
  fi
  echo "RESET ROLE;"
  echo "SELECT pg_advisory_unlock(hashtext('nms-stage12-backfill'));"
} > "$TMP"

echo "Backfilling ${#FIVE_RANGES[@]} 5-minute range(s) and ${#HOUR_RANGES[@]} hourly range(s) per aggregate (tier=$TIER)..."
"$PSQL_CMD" "$PSQL_CONNINFO" -X -v ON_ERROR_STOP=1 \
  -v statement_timeout="$STATEMENT_TIMEOUT" -f "$TMP"
echo "Stage 12 backfill completed for the requested range."
