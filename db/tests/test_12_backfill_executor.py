#!/usr/bin/env python3
"""Stage 12 live tests for the production bounded/resumable backfill executor.

The script is the approved execution path: it holds an advisory lock, runs
bounded refreshes and checkpoint writes outside an explicit transaction as
app_tenant_cagg_owner, selects an explicit tier, enforces an operation budget,
statement timeout, and retention margin, completes all 5-minute tiers before
hourly, and refuses checkpoint drift, misalignment, overlap, and coverage gaps.
A completed rerun must not refresh or rewrite ranges.
"""
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from stage12_guard import enforce

enforce()

import psycopg

DBURL = os.environ["DATABASE_URL"]
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "db", "scripts", "stage12-backfill.sh")
PASS, FAIL = 0, 0


def script_env():
    return {
        key: os.environ[key]
        for key in ("PATH", "HOME", "DATABASE_URL", "PSQL_CMD")
        if key in os.environ
    }
VIEWS = (
    "metric_if_5m_v1", "metric_host_5m_v1", "metric_sensor_5m_v1",
    "metric_if_1h_v1", "metric_host_1h_v1", "metric_sensor_1h_v1",
)
FIVE = ("metric_if_5m_v1", "metric_host_5m_v1", "metric_sensor_5m_v1")
HOUR = ("metric_if_1h_v1", "metric_host_1h_v1", "metric_sensor_1h_v1")
NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
BASE = NOW - timedelta(days=10)
END = BASE + timedelta(hours=2)
ALT = NOW - timedelta(days=8)
ALT_END = ALT + timedelta(hours=2)
NO_FIVE = NOW - timedelta(days=7)
NO_FIVE_END = NO_FIVE + timedelta(hours=2)


def check(name, fn):
    global PASS, FAIL
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        FAIL += 1
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    else:
        PASS += 1
        print(f"ok   {name}")


def stamp(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def run_backfill(*overrides):
    args = {
        "--tier": "both",
        "--from": stamp(BASE),
        "--to": stamp(END),
        "--five-batch": "1 hour",
        "--hour-batch": "1 hour",
        "--max-operations": "12",
        "--statement-timeout": "30 minutes",
        "--retention-margin": "1 hour",
    }
    args.update(overrides)
    command = [SCRIPT]
    for key, value in args.items():
        command.extend([key, value])
    return subprocess.run(
        command,
        env=script_env(),
        capture_output=True,
        text=True,
        timeout=1800,
    )


with psycopg.connect(DBURL, autocommit=True) as conn:
    cur = conn.cursor()

    def q_one(query, params=()):
        cur.execute(query, params)
        return cur.fetchone()

    def range_rows(start, end):
        cur.execute(
            "SELECT aggregate_name, range_start, range_end, completed_at "
            "FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name = ANY(%s::text[]) "
            "AND range_start >= %s AND range_end <= %s "
            "ORDER BY aggregate_name, range_start",
            (list(VIEWS), start, end),
        )
        return cur.fetchall()

    def rows():
        return range_rows(BASE, END)

    def t_bounded_and_ordered():
        result = run_backfill()
        assert result.returncode == 0, result.stderr + result.stdout
        got = rows()
        assert len(got) == 12, got
        assert {row[0] for row in got} == set(VIEWS), got
        five = [row for row in got if row[0] in FIVE]
        hour = [row for row in got if row[0] in HOUR]
        assert len(five) == 6 and len(hour) == 6, (len(five), len(hour))
        assert max(row[3] for row in five) <= min(row[3] for row in hour), \
            "hourly checkpoints completed before 5-minute coverage"

    def t_completed_rerun_noop():
        before = rows()
        result = run_backfill()
        assert result.returncode == 0, result.stderr + result.stdout
        assert rows() == before, "completed rerun rewrote checkpoints"

    def t_lock_contention_refused():
        before = rows()
        with psycopg.connect(DBURL, autocommit=True) as holder:
            locked = holder.execute(
                "SELECT pg_try_advisory_lock(hashtext('nms-stage12-backfill'))"
            ).fetchone()[0]
            assert locked, "could not acquire the test lock"
            try:
                result = run_backfill()
                assert result.returncode != 0, "lock contention was accepted"
                combined = (result.stderr + result.stdout).lower()
                assert "advisory lock is held" in combined, combined
            finally:
                holder.execute(
                    "SELECT pg_advisory_unlock(hashtext('nms-stage12-backfill'))"
                ).fetchone()
        assert rows() == before, "lock-refused run changed checkpoints"

    def t_checkpoint_drift_rejected():
        first = rows()[0]
        cur.execute(
            "UPDATE public.metric_aggregate_checkpoints SET range_end=%s "
            "WHERE aggregate_name=%s AND range_start=%s",
            (first[2] + timedelta(minutes=1), first[0], first[1]),
        )
        try:
            result = run_backfill()
            assert result.returncode != 0, "checkpoint drift was accepted"
            combined = (result.stderr + result.stdout).lower()
            assert "drift" in combined or "misaligned" in combined, combined
        finally:
            cur.execute(
                "UPDATE public.metric_aggregate_checkpoints SET range_end=%s "
                "WHERE aggregate_name=%s AND range_start=%s",
                (first[2], first[0], first[1]),
            )

    def t_current_future_rejected():
        before = rows()
        future = datetime.now(timezone.utc).replace(
            minute=0, second=0, microsecond=0
        ) + timedelta(hours=1)
        result = run_backfill(**{"--to": stamp(future)})
        assert result.returncode != 0, "future range was accepted"
        combined = (result.stderr + result.stdout).lower()
        assert "current utc hour" in combined, combined
        assert rows() == before, "future-range refusal changed checkpoints"

    def t_operation_budget_rejected():
        before = rows()
        result = run_backfill(**{"--max-operations": "11"})
        assert result.returncode != 0, "operation budget was not enforced"
        combined = (result.stderr + result.stdout).lower()
        assert "budget" in combined or "ceiling" in combined, combined
        assert rows() == before, "budget refusal changed checkpoints"

    def t_retention_margin_required():
        before = rows()
        result = run_backfill(**{"--retention-margin": ""})
        assert result.returncode != 0, "missing retention margin was accepted"
        combined = (result.stderr + result.stdout).lower()
        assert "retention-margin is required" in combined, combined
        assert rows() == before, "margin refusal changed checkpoints"

    def t_statement_timeout_must_be_positive():
        before = rows()
        result = run_backfill(**{"--statement-timeout": "0 seconds"})
        assert result.returncode != 0, "zero statement timeout was accepted"
        combined = (result.stderr + result.stdout).lower()
        assert "positive statement timeout" in combined, combined
        assert rows() == before, "timeout refusal changed checkpoints"

    def t_malformed_timestamp_rejected():
        before = rows()
        result = run_backfill(**{"--from": "not-a-timestamp"})
        assert result.returncode != 0, "malformed timestamp was accepted"
        combined = (result.stderr + result.stdout).lower()
        assert "iso-8601" in combined, combined
        assert rows() == before, "timestamp refusal changed checkpoints"

    def t_statement_timeout_requires_interval():
        before = rows()
        result = run_backfill(**{"--statement-timeout": "30"})
        assert result.returncode != 0, "unitless statement timeout was accepted"
        combined = (result.stderr + result.stdout).lower()
        assert "interval" in combined, combined
        assert rows() == before, "timeout-interval refusal changed checkpoints"

    def t_tier_five_skips_hourly():
        result = run_backfill(**{
            "--tier": "five",
            "--from": stamp(ALT),
            "--to": stamp(ALT_END),
            "--max-operations": "6",
        })
        assert result.returncode == 0, result.stderr + result.stdout
        got = range_rows(ALT, ALT_END)
        assert len(got) == 6, got
        assert {row[0] for row in got} == set(FIVE), got
        assert not any(row[0] in HOUR for row in got), got

    def t_tier_hour_requires_five_coverage():
        result = run_backfill(**{
            "--tier": "hour",
            "--from": stamp(NO_FIVE),
            "--to": stamp(NO_FIVE_END),
            "--max-operations": "6",
        })
        assert result.returncode != 0, "hourly tier ran without five-minute coverage"
        combined = (result.stderr + result.stdout).lower()
        assert "coverage incomplete" in combined, combined
        assert range_rows(NO_FIVE, NO_FIVE_END) == [], "failed coverage run wrote checkpoints"

    def t_missing_source_bucket_rejected():
        first = next(row for row in rows() if row[0] == "metric_if_5m_v1")
        cur.execute(
            "DELETE FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            (first[0], first[1]),
        )
        hour_before = range_rows(BASE, END)
        try:
            result = run_backfill(**{
                "--tier": "hour",
                "--from": stamp(BASE),
                "--to": stamp(END),
                "--max-operations": "6",
            })
            assert result.returncode != 0, "hourly coverage gap was accepted"
            combined = (result.stderr + result.stdout).lower()
            assert "coverage incomplete" in combined, combined
            assert range_rows(BASE, END) == hour_before, \
                "coverage-gap failure changed checkpoints"
        finally:
            cur.execute(
                "INSERT INTO public.metric_aggregate_checkpoints "
                "(aggregate_name, range_start, range_end, completed_at) "
                "VALUES (%s, %s, %s, %s)",
                first,
            )

    def t_misaligned_source_checkpoint_rejected():
        first = next(row for row in rows() if row[0] == "metric_if_5m_v1")
        cur.execute(
            "UPDATE public.metric_aggregate_checkpoints SET range_end=%s "
            "WHERE aggregate_name=%s AND range_start=%s",
            (first[2] + timedelta(minutes=1), first[0], first[1]),
        )
        hour_before = range_rows(BASE, END)
        try:
            result = run_backfill(**{
                "--tier": "hour",
                "--from": stamp(BASE),
                "--to": stamp(END),
                "--max-operations": "6",
            })
            assert result.returncode != 0, "misaligned source checkpoint was accepted"
            combined = (result.stderr + result.stdout).lower()
            assert "misaligned" in combined, combined
            assert range_rows(BASE, END) == hour_before, \
                "misaligned-checkpoint failure changed checkpoints"
        finally:
            cur.execute(
                "UPDATE public.metric_aggregate_checkpoints SET range_end=%s "
                "WHERE aggregate_name=%s AND range_start=%s",
                (first[2], first[0], first[1]),
            )

    def t_overlapping_source_checkpoint_rejected():
        first = next(row for row in rows() if row[0] == "metric_if_5m_v1")
        overlap_start = first[1] + timedelta(minutes=5)
        overlap_end = first[1] + timedelta(minutes=10)
        cur.execute(
            "INSERT INTO public.metric_aggregate_checkpoints "
            "(aggregate_name, range_start, range_end) VALUES (%s, %s, %s)",
            (first[0], overlap_start, overlap_end),
        )
        hour_before = range_rows(BASE, END)
        try:
            result = run_backfill(**{
                "--tier": "hour",
                "--from": stamp(BASE),
                "--to": stamp(END),
                "--max-operations": "6",
            })
            assert result.returncode != 0, "overlapping source checkpoint was accepted"
            combined = (result.stderr + result.stdout).lower()
            assert "overlap" in combined, combined
            assert range_rows(BASE, END) == hour_before, \
                "overlap failure changed checkpoints"
        finally:
            cur.execute(
                "DELETE FROM public.metric_aggregate_checkpoints "
                "WHERE aggregate_name=%s AND range_start=%s AND range_end=%s",
                (first[0], overlap_start, overlap_end),
            )

    def t_missing_five_checkpoint_resume():
        first = next(row for row in rows() if row[0] == "metric_if_5m_v1")
        before = rows()
        cur.execute(
            "DELETE FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            (first[0], first[1]),
        )
        try:
            result = run_backfill(**{
                "--tier": "five",
                "--from": stamp(BASE),
                "--to": stamp(END),
                "--max-operations": "6",
            })
            assert result.returncode == 0, result.stderr + result.stdout
            after = rows()
            assert len(after) == len(before), after
            restored = next(row for row in after if row[0] == first[0] and row[1] == first[1])
            assert restored[2] == first[2], (restored, first)
            unchanged = [row for row in before if row[:3] != first[:3]]
            assert [row for row in after if row[:3] != first[:3]] == unchanged, \
                "resume rewrote completed ranges"
        finally:
            cur.execute(
                "DELETE FROM public.metric_aggregate_checkpoints "
                "WHERE aggregate_name=%s AND range_start=%s",
                (first[0], first[1]),
            )
            cur.execute(
                "INSERT INTO public.metric_aggregate_checkpoints "
                "(aggregate_name, range_start, range_end, completed_at) "
                "VALUES (%s, %s, %s, %s)",
                first,
            )

    for name, fn in (
        ("bounded 5-minute-before-hourly execution", t_bounded_and_ordered),
        ("completed rerun is a no-op", t_completed_rerun_noop),
        ("lock contention rejected", t_lock_contention_refused),
        ("checkpoint drift/overlap rejected", t_checkpoint_drift_rejected),
        ("current/future range rejected", t_current_future_rejected),
        ("operation budget rejected", t_operation_budget_rejected),
        ("retention margin required", t_retention_margin_required),
        ("statement timeout must be positive", t_statement_timeout_must_be_positive),
        ("malformed timestamp rejected", t_malformed_timestamp_rejected),
        ("statement timeout requires an interval", t_statement_timeout_requires_interval),
        ("five tier skips hourly work", t_tier_five_skips_hourly),
        ("hour tier requires five coverage", t_tier_hour_requires_five_coverage),
        ("missing source bucket rejected", t_missing_source_bucket_rejected),
        ("misaligned source checkpoint rejected", t_misaligned_source_checkpoint_rejected),
        ("overlapping source checkpoint rejected", t_overlapping_source_checkpoint_rejected),
        ("missing five checkpoint safely resumed", t_missing_five_checkpoint_resume),
    ):
        check(name, fn)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
