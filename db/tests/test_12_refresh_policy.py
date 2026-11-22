#!/usr/bin/env python3
"""Stage 12 live tests for outside-transaction refresh-policy registration.

Covers registration/idempotency, duplicate avoidance, drift rejection, bounded
windows, materialized-only configuration, hourly source retention, job
ownership, serialized registration, partial-registration reporting, and the
test-only induced-failure gate. The registration script is the approved
production path.
"""
import os
import subprocess
import sys

from stage12_guard import enforce

enforce()

import psycopg

import stage12_job_matching as job_matching

DBURL = os.environ["DATABASE_URL"]
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "db", "scripts", "stage12-refresh-policies.sh")
CAGG_OWNER = "app_tenant_cagg_owner"
PASS, FAIL = 0, 0


def script_env(extra=None):
    env = {
        key: os.environ[key]
        for key in ("PATH", "HOME", "DATABASE_URL", "PSQL_CMD")
        if key in os.environ
    }
    if extra:
        env.update(extra)
    return env
VIEWS = (
    "metric_if_5m_v1", "metric_host_5m_v1", "metric_sensor_5m_v1",
    "metric_if_1h_v1", "metric_host_1h_v1", "metric_sensor_1h_v1",
)
FIVE_START = "13 days"
FIVE_END = "5 minutes"
FIVE_SCHEDULE = "1 hour"
HOUR_START = "30 days"
HOUR_END = "1 hour"
HOUR_SCHEDULE = "1 hour"
RETENTION_MARGIN = "1 hour"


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


def run_registration(*overrides, env_extra=None):
    args = {
        "--five-start-offset": FIVE_START,
        "--five-end-offset": FIVE_END,
        "--five-schedule": FIVE_SCHEDULE,
        "--hour-start-offset": HOUR_START,
        "--hour-end-offset": HOUR_END,
        "--hour-schedule": HOUR_SCHEDULE,
        "--retention-margin": RETENTION_MARGIN,
    }
    args.update(overrides)
    command = [SCRIPT]
    for key, value in args.items():
        command.extend([key, value])
    return subprocess.run(
        command,
        env=script_env(env_extra),
        capture_output=True,
        text=True,
        timeout=900,
    )


with psycopg.connect(DBURL, autocommit=True) as conn:
    cur = conn.cursor()

    def q_one(query, params=()):
        cur.execute(query, params)
        return cur.fetchone()

    def jobs():
        cur.execute(
            "SELECT ca.view_name, j.proc_name, j.schedule_interval, j.config, "
            "j.owner "
            "FROM timescaledb_information.continuous_aggregates ca "
            "JOIN timescaledb_information.jobs j ON "
            + job_matching.job_join_condition("j", "ca")
            + " WHERE j.proc_name='policy_refresh_continuous_aggregate' "
            "AND ca.view_schema='public' "
            "AND ca.view_name::text = ANY(%s::text[])",
            (list(VIEWS),),
        )
        rows = cur.fetchall()
        by_view = {row[0]: row for row in rows}
        assert len(by_view) == len(rows), "duplicate refresh jobs across catalog keys"
        return by_view

    def t_registration_and_idempotency():
        first = run_registration()
        assert first.returncode == 0, first.stderr + first.stdout
        first_jobs = jobs()
        assert set(first_jobs) == set(VIEWS), first_jobs
        second = run_registration()
        assert second.returncode == 0, second.stderr + second.stdout
        assert jobs() == first_jobs, "rerun changed pre-existing refresh jobs"
        for view, row in first_jobs.items():
            assert row[1] == "policy_refresh_continuous_aggregate", (view, row)
            assert row[4] == CAGG_OWNER, (view, row)
        assert q_one(
            "SELECT count(*) FROM pg_auth_members "
            "WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s) "
            "OR roleid=(SELECT oid FROM pg_roles WHERE rolname=%s)",
            (CAGG_OWNER, CAGG_OWNER),
        )[0] == 0, f"{CAGG_OWNER} has role memberships"

    def t_drift_rejected():
        before = jobs()
        drift = run_registration(**{"--five-start-offset": "12 days"})
        assert drift.returncode != 0, "drift was accepted"
        combined = (drift.stderr + drift.stdout).lower()
        assert "drift" in combined, combined
        after = jobs()
        assert before == after, "drift attempt changed jobs"

    def t_margin_required():
        before = jobs()
        missing = run_registration(**{"--retention-margin": ""})
        assert missing.returncode != 0, "missing retention margin was accepted"
        combined = (missing.stderr + missing.stdout).lower()
        assert "retention-margin is required" in combined, combined
        assert before == jobs(), "missing-margin attempt changed jobs"

    def t_margin_boundary_rejected():
        before = jobs()
        touching = run_registration(**{"--five-start-offset": "14 days"})
        assert touching.returncode != 0, "retention boundary was accepted"
        combined = (touching.stderr + touching.stdout).lower()
        assert "retention" in combined or "margin" in combined, combined
        assert before == jobs(), "boundary attempt changed jobs"

    def t_margin_must_be_positive():
        before = jobs()
        zero = run_registration(**{"--retention-margin": "0 seconds"})
        assert zero.returncode != 0, "zero retention margin was accepted"
        combined = (zero.stderr + zero.stdout).lower()
        assert "strictly positive" in combined, combined
        assert before == jobs(), "zero-margin attempt changed jobs"

    def t_bounded_windows():
        for view, row in jobs().items():
            schedule, config = row[2], row[3]
            assert schedule is not None and schedule.total_seconds() > 0, (view, row)
            assert config.get("start_offset") is not None, (view, row)
            assert config.get("end_offset") is not None, (view, row)
            assert config.get("start_offset") != "0 seconds", (view, row)

    def t_materialized_only():
        cur.execute(
            "SELECT view_name, materialized_only "
            "FROM timescaledb_information.continuous_aggregates "
            "WHERE view_schema='public' AND view_name::text = ANY(%s::text[])",
            (list(VIEWS),),
        )
        got = dict(cur.fetchall())
        assert set(got) == set(VIEWS), got
        for view, materialized_only in got.items():
            assert materialized_only is True, (view, materialized_only)

    def t_hourly_source_retention():
        components_sql = job_matching.retention_component_sql(
            "(j.config->>'drop_after')::interval"
        )
        cur.execute(
            f"SELECT (j.config->>'drop_after')::interval, {components_sql} "
            "FROM timescaledb_information.continuous_aggregates ca "
            "JOIN timescaledb_information.jobs j ON "
            + job_matching.job_join_condition("j", "ca")
            + " WHERE j.proc_name='policy_retention' "
            "AND ca.view_schema='public' "
            "AND ca.view_name::text='metric_if_5m_v1'"
        )
        rows = cur.fetchall()
        assert len(rows) == 1, "5-minute retention lookup is not unique"
        drop_after = rows[0][0]
        assert drop_after is not None, "5-minute retention missing"
        components = dict(
            zip(job_matching.RETENTION_COMPONENT_NAMES, rows[0][1:])
        )
        assert job_matching.retention_components_match(
            "metric_if_5m_v1", components
        ), f"5-minute retention components {components}"
        cur.execute(
            "SELECT %s::interval + %s::interval <= %s::interval",
            (HOUR_START, RETENTION_MARGIN, drop_after),
        )
        assert cur.fetchone()[0], f"hourly offset {HOUR_START} plus margin {RETENTION_MARGIN} exceeds 5m retention {drop_after}"

    def t_partial_registration_reports_and_preserves_preexisting():
        before = jobs()
        assert set(before) == set(VIEWS), before
        failed = run_registration(env_extra={
            "STAGE12_REFRESH_POLICY_TEST_MODE": "1",
            "STAGE12_REFRESH_POLICY_FAULT_VIEW": "metric_host_5m_v1",
        })
        assert failed.returncode != 0, "injected registration failure was accepted"
        combined = (failed.stderr + failed.stdout).lower()
        assert "partial registration" in combined, combined
        assert "metric_host_5m_v1" in combined, combined
        assert jobs() == before, "partial attempt removed or changed pre-existing jobs"

    def t_fault_injection_requires_test_mode():
        before = jobs()
        failed = run_registration(env_extra={
            "STAGE12_REFRESH_POLICY_FAULT_VIEW": "metric_if_5m_v1",
        })
        assert failed.returncode != 0, "unapproved fault injection was accepted"
        combined = (failed.stderr + failed.stdout).lower()
        assert "test-only" in combined or "test mode" in combined, combined
        assert jobs() == before, "refused fault attempt changed jobs"

    def t_registration_lock_contention_rejected():
        before = jobs()
        with psycopg.connect(DBURL, autocommit=True) as holder:
            locked = holder.execute(
                "SELECT pg_try_advisory_lock(hashtext('nms-stage12-refresh-policies'))"
            ).fetchone()[0]
            assert locked, "could not acquire the registration test lock"
            try:
                blocked = run_registration()
                assert blocked.returncode != 0, "registration lock contention was accepted"
                combined = (blocked.stderr + blocked.stdout).lower()
                assert "lock is held" in combined, combined
            finally:
                holder.execute(
                    "SELECT pg_advisory_unlock(hashtext('nms-stage12-refresh-policies'))"
                ).fetchone()
        assert jobs() == before, "lock-refused attempt changed jobs"

    for name, fn in (
        ("registration idempotency and owner", t_registration_and_idempotency),
        ("refresh-policy drift rejected", t_drift_rejected),
        ("retention margin required", t_margin_required),
        ("retention margin must be positive", t_margin_must_be_positive),
        ("retention margin boundary rejected", t_margin_boundary_rejected),
        ("bounded refresh windows", t_bounded_windows),
        ("materialized_only views", t_materialized_only),
        ("hourly refresh within 5m retention", t_hourly_source_retention),
        ("partial registration reported without touching pre-existing jobs",
         t_partial_registration_reports_and_preserves_preexisting),
        ("fault injection requires test mode", t_fault_injection_requires_test_mode),
        ("registration lock contention rejected", t_registration_lock_contention_rejected),
    ):
        check(name, fn)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
