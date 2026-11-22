#!/usr/bin/env python3
"""P0-P4 implementation for the isolated nms-s12gate2 disposable probe."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import s12gate2_env as envmod
import s12gate2_guard as guard
import stage12_job_matching as job_matching

CAGG_OWNER = "app_tenant_cagg_owner"
TENANT_ROLES = ("app_role", "svc_ingest", "nms_auth")
RETENTION_VIEWS = ("metric_if_5m_v1", "metric_if_1h_v1")
AGGREGATE_VIEWS = (
    "metric_if_5m_v1",
    "metric_host_5m_v1",
    "metric_sensor_5m_v1",
    "metric_if_1h_v1",
    "metric_host_1h_v1",
    "metric_sensor_1h_v1",
)
RAW_TABLES = ("metric_if", "metric_host", "metric_sensor")
TENANT_FUNCTIONS = (
    "metric_if_5m_query",
    "metric_if_1h_query",
    "metric_host_5m_query",
    "metric_host_1h_query",
    "metric_sensor_5m_query",
    "metric_sensor_1h_query",
)
EVIDENCE_FILES = ("s12gate2-evidence.json", "s12gate2-teardown.json")
STALE_TEMP_PATTERNS = (".s12gate2-pgpass-*", ".tmp-s12gate2-migrate-*.sql")
TEST_TENANT_KEY = bytes(range(32))
TENANT_WINDOW_SECONDS = 300
STOP_CONDITIONS = (
    "approval UTC timestamp not captured",
    "approval scope or identity mismatch",
    "Docker context or inherited override mismatch",
    "protected port or resource in use",
    "target identity mismatch",
    "init ledger or migration checksum failure",
    "P0 wrapper or passfile failure",
    "P1 background job failure or timeout",
    "P2 retention interaction failure",
    "P3 future-chunk, ACL, RLS, or tenant-query failure",
    "P4 direct login does not fail with SQLSTATE 53300",
    "uncatchable P4 termination may require operator password cleanup",
    "any request to grant broad privileges or modify migrations 01-11",
)

# Identifier of the current probe attempt. It is used to correlate approval
# consumption and audit events in the local approval ledger.
_CURRENT_ATTEMPT = {"id": "unknown"}


class ProbeError(RuntimeError):
    pass


def _require(condition, message):
    if not condition:
        raise ProbeError(message)


def _now():
    return datetime.now(timezone.utc)


def _q(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


def _q1(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()


def _sanitize(text, config):
    value = str(text)
    value = value.replace(config.password, "<redacted>")
    for prefix in ("postgresql://", "postgres://"):
        while prefix in value:
            start = value.index(prefix)
            end = len(value)
            for delimiter in (" ", "\n", "\r", "\t", '"', "'"):
                found = value.find(delimiter, start)
                if found != -1:
                    end = min(end, found)
            value = value[:start] + "<redacted-url>" + value[end:]
    return value[:1000]


def _error_details(exc, config):
    return {
        "error_class": type(exc).__name__,
        "sqlstate": getattr(exc, "sqlstate", None),
        "message": _sanitize(exc, config),
    }


def _prepare_evidence_dir(path, allow_existing=False):
    path = Path(path)
    _require(path.is_absolute(), "evidence directory must be absolute")
    _require(path != Path("/"), "evidence directory must be a dedicated subdirectory")
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise ProbeError("evidence directory must already exist; it is never created or chmodded") from exc
    _require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode), "evidence path is not a directory")
    _require(info.st_uid == os.geteuid(), "evidence directory owner mismatch")
    _require(info.st_mode & 0o077 == 0, "evidence directory mode must be 0700 or stricter")
    entries = []
    with os.scandir(path) as iterator:
        for entry in iterator:
            entry_info = entry.stat(follow_symlinks=False)
            _require(not entry.is_symlink(), f"evidence directory contains a symlink: {entry.name}")
            _require(stat.S_ISREG(entry_info.st_mode), f"evidence directory contains a non-file: {entry.name}")
            _require(entry_info.st_uid == os.geteuid(), f"evidence file owner mismatch: {entry.name}")
            _require(entry_info.st_mode & 0o077 == 0, f"evidence file mode is too broad: {entry.name}")
            entries.append(entry.name)
    if allow_existing:
        unknown = sorted(set(entries) - set(EVIDENCE_FILES))
        _require(not unknown, f"evidence directory contains unexpected entries: {unknown}")
    else:
        _require(not entries, "evidence directory must be empty; remove stale entries before probe")
    return path


def _cleanup_stale_repo_temps():
    for pattern in STALE_TEMP_PATTERNS:
        for path in envmod.ROOT.glob(pattern):
            try:
                info = os.lstat(path)
            except OSError as exc:
                raise ProbeError(f"cannot inspect stale temp file: {path.name}") from exc
            _require(not stat.S_ISLNK(info.st_mode), f"unsafe stale temp symlink: {path.name}")
            _require(stat.S_ISREG(info.st_mode), f"unsafe stale temp path: {path.name}")
            _require(info.st_uid == os.geteuid(), f"unsafe stale temp owner: {path.name}")
            _require(info.st_mode & 0o077 == 0, f"unsafe stale temp mode: {path.name}")
            path.unlink()


def _write_json(path, data):
    path = Path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, json.dumps(data, indent=2, sort_keys=True, default=str).encode("utf-8"))
    finally:
        os.close(fd)


def _run_psql(psql_cmd, passfile, sql, timeout=30):
    argv = [
        psql_cmd,
        "-X",
        "-w",
        "-v",
        "ON_ERROR_STOP=1",
        "-h",
        envmod.HOST,
        "-p",
        str(envmod.PORT),
        "-U",
        envmod.DB_USER,
        "-d",
        envmod.DATABASE,
        "-tA",
        "-F",
        "|",
        "-c",
        sql,
    ]
    environment = envmod.libpq_env(passfile)
    _require("PGPASSWORD" not in environment and "DATABASE_URL" not in environment, "unsafe libpq environment")
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=environment,
    )


def gate_p0(config):
    psql_cmd = envmod.resolve_psql_cmd()
    fd, raw_path = tempfile.mkstemp(prefix=".s12gate2-pgpass-", dir=envmod.ROOT)
    os.close(fd)
    passfile = Path(raw_path)
    try:
        envmod.write_passfile(passfile, config.password)
        argv_password_exposed = config.password in " ".join(
            [psql_cmd, envmod.HOST, str(envmod.PORT), envmod.DB_USER, envmod.DATABASE]
        )
        _require(not argv_password_exposed, "password appears in psql argv")
        first = _run_psql(psql_cmd, passfile, "SELECT current_user || '|' || current_database()")
        _require(first.returncode == 0, f"psql passfile login failed: {_sanitize(first.stderr, config)}")
        _require(first.stdout.strip().splitlines()[-1] == f"{envmod.DB_USER}|{envmod.DATABASE}", "psql identity mismatch")
        second = _run_psql(psql_cmd, passfile, "SELECT 1")
        _require(second.returncode == 0, f"psql wrapper argument handling failed: {_sanitize(second.stderr, config)}")
        _require(second.stdout.strip().splitlines()[-1] == "1", "psql wrapper returned unexpected output")
        _require(config.password not in first.stdout + first.stderr + second.stdout + second.stderr, "password appeared in psql output")
        info = os.stat(passfile, follow_symlinks=False)
        _require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600, "passfile mode is not 0600")
        return {
            "psql_cmd": psql_cmd,
            "identity": f"{envmod.DB_USER}|{envmod.DATABASE}",
            "passfile_mode": "0600",
            "password_in_argv": False,
            "password_in_output": False,
            "wrapper_argument_check": True,
        }
    finally:
        envmod.remove_passfile(passfile)
        _require(not passfile.exists(), "passfile cleanup failed")


def _role_state(cur):
    row = _q1(
        cur,
        "SELECT rolcanlogin, rolconnlimit, rolbypassrls, rolinherit, rolsuper, "
        "rolcreatedb, rolcreaterole, rolreplication, rolpassword IS NULL "
        "FROM pg_roles WHERE rolname=%s",
        (CAGG_OWNER,),
    )
    _require(row is not None, "aggregate owner role is missing")
    return {
        "rolcanlogin": row[0],
        "rolconnlimit": row[1],
        "rolbypassrls": row[2],
        "rolinherit": row[3],
        "rolsuper": row[4],
        "rolcreatedb": row[5],
        "rolcreaterole": row[6],
        "rolreplication": row[7],
        "password_is_null": row[8],
    }


def _job(cur, proc_name, hypertable_name):
    row = _q1(
        cur,
        "SELECT job_id, schedule_interval, scheduled, next_start, owner, config "
        "FROM timescaledb_information.jobs "
        "WHERE proc_name=%s AND hypertable_schema='public' AND hypertable_name=%s",
        (proc_name, hypertable_name),
    )
    _require(row is not None, f"job is missing: {proc_name} {hypertable_name}")
    return {
        "job_id": row[0],
        "schedule_interval": row[1],
        "scheduled": row[2],
        "next_start": row[3],
        "owner": row[4],
        "config": row[5],
    }


def _cagg_job(cur, proc_name, view):
    rows = _q(
        cur,
        "SELECT j.job_id, j.schedule_interval, j.scheduled, j.next_start, "
        "j.owner, j.config "
        "FROM timescaledb_information.continuous_aggregates ca "
        "JOIN timescaledb_information.jobs j ON "
        + job_matching.job_join_condition("j", "ca")
        + " WHERE ca.view_schema='public' AND ca.view_name=%s "
        "AND j.proc_name=%s",
        (view, proc_name),
    )
    _require(
        len(rows) == 1,
        f"expected exactly one {proc_name} job for {view}, found {len(rows)}",
    )
    row = rows[0]
    return {
        "job_id": row[0],
        "schedule_interval": row[1],
        "scheduled": row[2],
        "next_start": row[3],
        "owner": row[4],
        "config": row[5],
    }


def _retention_job(cur, view):
    job = _cagg_job(cur, "policy_retention", view)
    _require(job["owner"] == CAGG_OWNER, f"{view} retention owner is not the aggregate owner")
    rows = _q(
        cur,
        "SELECT "
        + job_matching.retention_component_sql(
            "(j.config->>'drop_after')::interval"
        )
        + " FROM timescaledb_information.continuous_aggregates ca "
        "JOIN timescaledb_information.jobs j ON "
        + job_matching.job_join_condition("j", "ca")
        + " WHERE ca.view_schema='public' AND ca.view_name=%s "
        "AND j.proc_name='policy_retention'",
        (view,),
    )
    _require(len(rows) == 1, f"expected one retention interval for {view}")
    components = dict(zip(job_matching.RETENTION_COMPONENT_NAMES, rows[0]))
    _require(
        job_matching.retention_components_match(view, components),
        f"{view} retention interval is wrong: {components}",
    )
    job["retention_components"] = components
    return job


def _job_stats(cur, job_id):
    row = _q1(
        cur,
        "SELECT last_run_started_at, last_successful_finish, last_run_status, "
        "total_runs, total_successes, total_failures "
        "FROM timescaledb_information.job_stats WHERE job_id=%s",
        (job_id,),
    )
    _require(row is not None, f"job stats are missing for {job_id}")
    return {
        "last_run_started_at": row[0],
        "last_successful_finish": row[1],
        "last_run_status": row[2],
        "total_runs": row[3],
        "total_successes": row[4],
        "total_failures": row[5],
    }


def _restore_job(cur, job):
    if job["next_start"] is None:
        cur.execute(
            "SELECT alter_job(%s, scheduled => %s, schedule_interval => %s::interval)",
            (job["job_id"], job["scheduled"], job["schedule_interval"]),
        )
    else:
        cur.execute(
            "SELECT alter_job(%s, scheduled => %s, schedule_interval => %s::interval, next_start => %s)",
            (job["job_id"], job["scheduled"], job["schedule_interval"], job["next_start"]),
        )


def gate_p1(conn):
    cur = conn.cursor()
    role = _role_state(cur)
    _require(role["rolcanlogin"] is True, "aggregate owner must have LOGIN")
    _require(role["rolconnlimit"] == 0, "aggregate owner must have CONNECTION LIMIT 0")
    _require(role["rolbypassrls"] is False and role["rolinherit"] is False, "aggregate owner attributes are unsafe")
    _require(not any(role[key] for key in ("rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication")), "aggregate owner has elevated attributes")
    memberships = _q1(
        cur,
        "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=%s",
        (CAGG_OWNER,),
    )[0]
    _require(memberships == 0, "aggregate owner has role memberships")

    job = _retention_job(cur, "metric_if_5m_v1")
    before = _job_stats(cur, job["job_id"])
    baseline_runs = before["total_runs"]
    baseline_successes = before["total_successes"]
    baseline_failures = before["total_failures"]
    try:
        cur.execute(
            "SELECT alter_job(%s, scheduled => true, schedule_interval => interval '5 seconds', next_start => now())",
            (job["job_id"],),
        )
        deadline = time.monotonic() + 120
        after = before
        while time.monotonic() < deadline:
            after = _job_stats(cur, job["job_id"])
            if after["total_successes"] > baseline_successes:
                break
            if after["total_failures"] > baseline_failures:
                raise ProbeError("background retention job failed")
            time.sleep(1)
        else:
            raise ProbeError("background retention job did not run within 120 seconds")
        _require(after["total_successes"] > baseline_successes, "background retention job did not complete successfully")
        return {
            "job_id": job["job_id"],
            "job_owner": job["owner"],
            "role": role,
            "memberships": memberships,
            "baseline_total_runs": baseline_runs,
            "observed_total_runs": after["total_runs"],
            "baseline_total_successes": baseline_successes,
            "observed_total_successes": after["total_successes"],
            "baseline_total_failures": baseline_failures,
            "observed_total_failures": after["total_failures"],
            "last_run_status": after["last_run_status"],
            "waited_seconds": 120 - max(0, int(deadline - time.monotonic())),
        }
    finally:
        _restore_job(cur, job)


def _materialization(cur, view):
    row = _q1(
        cur,
        "SELECT materialization_hypertable_schema, materialization_hypertable_name "
        "FROM timescaledb_information.continuous_aggregates "
        "WHERE view_schema='public' AND view_name=%s",
        (view,),
    )
    _require(row is not None, f"continuous aggregate is missing: {view}")
    return row[0], row[1]


def _refresh(cur, view, start, end):
    cur.execute(f"SET ROLE {CAGG_OWNER}")
    try:
        cur.execute("CALL refresh_continuous_aggregate(%s::regclass, %s, %s)", (f"public.{view}", start, end))
    finally:
        cur.execute("RESET ROLE")


def _chunks(cur, schema, name):
    return [
        row[0]
        for row in _q(
            cur,
            "SELECT public.show_chunks(format('%I.%I', %s, %s)::regclass)",
            (schema, name),
        )
    ]


def _chunks_older_than(cur, schema, name, cutoff):
    return _q1(
        cur,
        "SELECT count(*) FROM public.show_chunks("
        "format('%I.%I', %s, %s)::regclass, older_than => %s::timestamptz)",
        (schema, name, cutoff),
    )[0]


def _create_tenant(cur, label):
    org, site, device, interface = (uuid.uuid4() for _ in range(4))
    cur.execute(
        "INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
        (org, f"g2-org-{label}", f"g2-org-{label}"),
    )
    cur.execute(
        "INSERT INTO sites (id, org_id, name, slug) VALUES (%s,%s,%s,%s)",
        (site, org, f"g2-site-{label}", f"g2-site-{label}"),
    )
    cur.execute(
        "INSERT INTO app_crypto.signing_keys (key_id, org_id, secret) VALUES (%s,%s,%s)",
        (f"ak-{org}", org, TEST_TENANT_KEY),
    )
    return org, site, device, interface


def _insert_metric_if(cur, ts, org, site, device, interface, metric, value=1.0):
    cur.execute(
        "INSERT INTO metric_if "
        "(time, org_id, site_id, device_id, interface_id, ifindex_snapshot, "
        " metric, value, sys_uptime, counter_bits) "
        "VALUES (%s,%s,%s,%s,%s,1,%s,%s,1000,64)",
        (ts, org, site, device, interface, metric, value),
    )


def _insert_metric_host(cur, ts, org, site, device, metric, value=1.0):
    cur.execute(
        "INSERT INTO metric_host "
        "(time, org_id, site_id, device_id, metric, value, sys_uptime) "
        "VALUES (%s,%s,%s,%s,%s,%s,1000)",
        (ts, org, site, device, metric, value),
    )


def _insert_metric_sensor(cur, ts, org, site, device, sensor_name, metric, value=1.0):
    cur.execute(
        "INSERT INTO metric_sensor "
        "(time, org_id, site_id, device_id, sensor_name, metric, value) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (ts, org, site, device, sensor_name, metric, value),
    )


def _function_signature(function):
    if function.startswith("metric_if"):
        return f"app_tenant.{function}(uuid,uuid,text,timestamptz,timestamptz)"
    if function.startswith("metric_host"):
        return f"app_tenant.{function}(uuid,text,timestamptz,timestamptz)"
    return f"app_tenant.{function}(uuid,text,text,timestamptz,timestamptz)"


def _tenant_query_counts(config, org, specs):
    import psycopg

    key_id = f"ak-{org}"
    window = int(time.time() // TENANT_WINDOW_SECONDS)
    conn = psycopg.connect(config.database_url, autocommit=False, connect_timeout=5, sslmode="disable")
    try:
        cur = conn.cursor()
        cur.execute("SET SESSION AUTHORIZATION nms_api")
        pid = _q1(cur, "SELECT pg_backend_pid()")[0]
        canonical = f"{key_id}\x1f{org}\x1f\x1f{window}\x1f{pid}\x1f\x1f".encode("utf-8")
        signature = hmac.new(TEST_TENANT_KEY, canonical, hashlib.sha256).hexdigest()
        cur.execute(
            "SELECT app_tenant.set_tenant(%s,%s,NULL,%s,%s)",
            (key_id, org, window, signature),
        )
        _require(cur.fetchone()[0] is True, "tenant context was rejected")
        counts = {}
        for function, args in specs:
            placeholders = ",".join(["%s"] * len(args))
            counts[function] = _q1(
                cur,
                f"SELECT count(*) FROM app_tenant.{function}({placeholders})",
                args,
            )[0]
        return counts
    finally:
        conn.rollback()
        conn.close()


def _cagg_row_count(cur, view, metric, bucket):
    return _q1(
        cur,
        f"SELECT count(*) FROM public.{view} WHERE metric=%s AND bucket=%s",
        (metric, bucket),
    )[0]


P2_CHUNK_KEYS = ("raw", "five_minute", "hourly")
P2_ROW_KEYS = (
    "very_old_five_minute",
    "old_five_minute",
    "recent_five_minute",
    "very_old_hourly",
    "old_hourly",
    "recent_hourly",
)
# Explicit evidence key names keep the reported schema auditable in source.
P2_SUMMARY_CHUNK_KEYS = (
    ("raw", "raw_chunks_before", "raw_chunks_after"),
    ("five_minute", "five_minute_chunks_before", "five_minute_chunks_after"),
    ("hourly", "hour_chunks_before", "hour_chunks_after"),
)
P2_SUMMARY_ROW_KEYS = (
    ("very_old_five_minute", "very_old_five_minute_row_after"),
    ("old_five_minute", "old_five_minute_row_after"),
    ("recent_five_minute", "recent_five_minute_row_after"),
    ("very_old_hourly", "very_old_hourly_row_after"),
    ("old_hourly", "old_hourly_row_after"),
    ("recent_hourly", "recent_hourly_row_after"),
)
P4_RECOVERY_INSTRUCTION = (
    "run ALTER ROLE app_tenant_cagg_owner PASSWORD NULL and verify rolpassword IS NULL"
)


def _p2_summary(jobs, chunk_counts, row_counts):
    """Build the P2 evidence payload from measured values only.

    Pure function: every reported number is a measurement taken during the
    gate, and no outcome label is hardcoded. Kept separate from the gate so
    the evidence shape can be regression-tested without a live database.
    """
    for job_key in ("raw", "five_minute", "hourly"):
        _require(job_key in jobs, f"P2 summary lacks the {job_key} job")
    for key in P2_CHUNK_KEYS:
        _require(key in chunk_counts, f"P2 summary lacks {key} chunk counts")
        for phase in ("before", "after"):
            _require(phase in chunk_counts[key], f"P2 summary lacks {key} {phase} chunk counts")
    for key in P2_ROW_KEYS:
        _require(key in row_counts, f"P2 summary lacks {key} row counts")
    summary = {
        "raw_job_id": jobs["raw"]["job_id"],
        "five_minute_job_id": jobs["five_minute"]["job_id"],
        "hourly_job_id": jobs["hourly"]["job_id"],
    }
    for key, before_key, after_key in P2_SUMMARY_CHUNK_KEYS:
        summary[before_key] = chunk_counts[key]["before"]
        summary[after_key] = chunk_counts[key]["after"]
    for key, evidence_key in P2_SUMMARY_ROW_KEYS:
        summary[evidence_key] = row_counts[key]
    return summary


def gate_p2(conn):
    cur = conn.cursor()
    now = _now().replace(second=0, microsecond=0)
    very_old_hour = (now - timedelta(days=400)).replace(minute=0)
    old_hour = (now - timedelta(days=100)).replace(minute=0)
    recent_hour = (now - timedelta(days=1)).replace(minute=0)
    raw_job = _job(cur, "policy_retention", "metric_if")
    five_job = _retention_job(cur, "metric_if_5m_v1")
    hour_job = _retention_job(cur, "metric_if_1h_v1")
    five_schema, five_name = _materialization(cur, "metric_if_5m_v1")
    hour_schema, hour_name = _materialization(cur, "metric_if_1h_v1")
    jobs = (raw_job, five_job, hour_job)
    for view in AGGREGATE_VIEWS:
        _retention_job(cur, view)
    try:
        for job in jobs:
            cur.execute("SELECT alter_job(%s, scheduled => false)", (job["job_id"],))
        org, site, device, interface = _create_tenant(cur, uuid.uuid4().hex[:8])
        very_old_metric = f"g2-very-old-{uuid.uuid4().hex[:8]}"
        old_metric = f"g2-old-{uuid.uuid4().hex[:8]}"
        recent_metric = f"g2-recent-{uuid.uuid4().hex[:8]}"
        points = (
            (very_old_hour, very_old_metric),
            (old_hour, old_metric),
            (recent_hour, recent_metric),
        )
        for hour, metric in points:
            _insert_metric_if(cur, hour + timedelta(minutes=1), org, site, device, interface, metric)
            _refresh(cur, "metric_if_5m_v1", hour, hour + timedelta(hours=1))
            _refresh(cur, "metric_if_1h_v1", hour, hour + timedelta(hours=1))

        raw_before = _chunks_older_than(cur, "public", "metric_if", now - timedelta(days=14))
        five_before = _chunks_older_than(cur, five_schema, five_name, now - timedelta(days=90))
        hour_before = _chunks_older_than(cur, hour_schema, hour_name, now - timedelta(days=365))
        _require(raw_before > 0, "old raw chunk was not created")
        _require(five_before > 0, "old 5-minute chunk was not created")
        _require(hour_before > 0, "old hourly chunk was not created")
        for hour, metric in points:
            five_rows = _cagg_row_count(cur, "metric_if_5m_v1", metric, hour)
            hour_rows = _cagg_row_count(cur, "metric_if_1h_v1", metric, hour)
            _require(five_rows == 1, f"5-minute row missing: {metric}")
            _require(hour_rows == 1, f"hourly row missing: {metric}")

        cur.execute("CALL run_job(%s)", (raw_job["job_id"],))
        _require(_chunks_older_than(cur, "public", "metric_if", now - timedelta(days=14)) == 0, "raw retention did not drop the old chunks")
        for hour, metric in points:
            _require(_cagg_row_count(cur, "metric_if_5m_v1", metric, hour) == 1, f"raw retention removed 5-minute data: {metric}")
            _require(_cagg_row_count(cur, "metric_if_1h_v1", metric, hour) == 1, f"raw retention removed hourly data: {metric}")

        cur.execute("CALL run_job(%s)", (five_job["job_id"],))
        _require(_chunks_older_than(cur, five_schema, five_name, now - timedelta(days=90)) == 0, "5-minute retention did not drop the old chunks")
        for hour, metric in ((very_old_hour, very_old_metric), (old_hour, old_metric)):
            _require(_cagg_row_count(cur, "metric_if_5m_v1", metric, hour) == 0, f"old 5-minute row survived retention: {metric}")
            _require(_cagg_row_count(cur, "metric_if_1h_v1", metric, hour) == 1, f"5-minute retention removed hourly data: {metric}")
        _require(_cagg_row_count(cur, "metric_if_5m_v1", recent_metric, recent_hour) == 1, "recent 5-minute row was removed")
        _require(_cagg_row_count(cur, "metric_if_1h_v1", recent_metric, recent_hour) == 1, "recent hourly row was removed")

        cur.execute("CALL run_job(%s)", (hour_job["job_id"],))
        _require(_chunks_older_than(cur, hour_schema, hour_name, now - timedelta(days=365)) == 0, "1-year retention did not drop the very old hourly chunk")
        _require(_cagg_row_count(cur, "metric_if_1h_v1", very_old_metric, very_old_hour) == 0, "very old hourly row survived 1-year retention")
        _require(_cagg_row_count(cur, "metric_if_1h_v1", old_metric, old_hour) == 1, "1-year retention removed 100-day hourly data")
        _require(_cagg_row_count(cur, "metric_if_1h_v1", recent_metric, recent_hour) == 1, "1-year retention removed recent hourly data")
        raw_after = _chunks_older_than(cur, "public", "metric_if", now - timedelta(days=14))
        five_after = _chunks_older_than(cur, five_schema, five_name, now - timedelta(days=90))
        hour_after = _chunks_older_than(cur, hour_schema, hour_name, now - timedelta(days=365))
        _require(raw_after == 0, "raw retention left chunks older than 14 days")
        _require(five_after == 0, "5-minute retention left chunks older than 90 days")
        _require(hour_after == 0, "hourly retention left chunks older than 1 year")
        row_counts = {
            "very_old_five_minute": _cagg_row_count(cur, "metric_if_5m_v1", very_old_metric, very_old_hour),
            "old_five_minute": _cagg_row_count(cur, "metric_if_5m_v1", old_metric, old_hour),
            "recent_five_minute": _cagg_row_count(cur, "metric_if_5m_v1", recent_metric, recent_hour),
            "very_old_hourly": _cagg_row_count(cur, "metric_if_1h_v1", very_old_metric, very_old_hour),
            "old_hourly": _cagg_row_count(cur, "metric_if_1h_v1", old_metric, old_hour),
            "recent_hourly": _cagg_row_count(cur, "metric_if_1h_v1", recent_metric, recent_hour),
        }
        chunk_counts = {
            "raw": {"before": raw_before, "after": raw_after},
            "five_minute": {"before": five_before, "after": five_after},
            "hourly": {"before": hour_before, "after": hour_after},
        }
        job_map = {
            "raw": raw_job,
            "five_minute": five_job,
            "hourly": hour_job,
        }
        return _p2_summary(job_map, chunk_counts, row_counts)
    finally:
        for job in jobs:
            _restore_job(cur, job)



def _has_privilege(cur, role, relation, privilege):
    return _q1(
        cur,
        "SELECT has_table_privilege(%s, %s, %s)",
        (role, relation, privilege),
    )[0]


def _public_privileges(cur, relation):
    return _q1(
        cur,
        "SELECT count(*) FROM pg_class c "
        "CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl, acldefault('r', c.relowner))) a "
        "WHERE c.oid=%s::regclass AND a.grantee=0",
        (relation,),
    )[0]


def _public_function_privileges(cur, signature):
    return _q1(
        cur,
        "SELECT count(*) FROM pg_proc p "
        "CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE p.oid=%s::regprocedure AND a.grantee=0",
        (signature,),
    )[0]


def gate_p3(conn, config):
    cur = conn.cursor()
    now = _now().replace(second=0, microsecond=0)
    base = now - timedelta(days=1)
    metric = f"g2-chunk-{uuid.uuid4().hex[:8]}"
    host_metric = f"g2-host-{uuid.uuid4().hex[:8]}"
    sensor_name = f"g2-sensor-{uuid.uuid4().hex[:8]}"
    sensor_metric = f"g2-sensor-metric-{uuid.uuid4().hex[:8]}"
    tenant_a = _create_tenant(cur, f"a-{uuid.uuid4().hex[:8]}")
    tenant_b = _create_tenant(cur, f"b-{uuid.uuid4().hex[:8]}")
    for org, site, device, interface in (tenant_a, tenant_b):
        for days in (1, 3, 5):
            ts = base - timedelta(days=days)
            _insert_metric_if(cur, ts, org, site, device, interface, metric)
            _insert_metric_host(cur, ts, org, site, device, host_metric)
            _insert_metric_sensor(cur, ts, org, site, device, sensor_name, sensor_metric)

    range_start = base - timedelta(days=6)
    range_end = base + timedelta(hours=1)
    for view in ("metric_if_5m_v1", "metric_host_5m_v1", "metric_sensor_5m_v1"):
        _refresh(cur, view, range_start, range_end)
    for view in ("metric_if_1h_v1", "metric_host_1h_v1", "metric_sensor_1h_v1"):
        _refresh(cur, view, range_start, range_end)

    raw_chunks = 0
    raw_metrics = {"metric_if": metric, "metric_host": host_metric, "metric_sensor": sensor_metric}
    for table in RAW_TABLES:
        relation = f"public.{table}"
        _require(_has_privilege(cur, CAGG_OWNER, relation, "SELECT"), f"aggregate owner cannot read {table}")
        for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            _require(not _has_privilege(cur, CAGG_OWNER, relation, privilege), f"aggregate owner can {privilege} {table}")
        for role in TENANT_ROLES:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                _require(not _has_privilege(cur, role, relation, privilege), f"{role} can {privilege} {table}")
        _require(_public_privileges(cur, relation) == 0, f"{table} has a PUBLIC grant")
        chunks = _chunks(cur, "public", table)
        _require(chunks, f"raw chunks are missing for {table}")
        raw_chunks += len(chunks)
        for chunk in chunks:
            _require(_has_privilege(cur, CAGG_OWNER, chunk, "SELECT"), f"aggregate owner cannot read raw chunk {chunk}")
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                _require(not _has_privilege(cur, CAGG_OWNER, chunk, privilege), f"aggregate owner can {privilege} raw chunk {chunk}")
            for role in TENANT_ROLES:
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                    _require(not _has_privilege(cur, role, chunk, privilege), f"{role} can {privilege} raw chunk {chunk}")
            _require(_public_privileges(cur, chunk) == 0, f"raw chunk {chunk} has a PUBLIC grant")

    aggregate_chunks = 0
    for view in AGGREGATE_VIEWS:
        schema, name = _materialization(cur, view)
        chunks = _chunks(cur, schema, name)
        _require(chunks, f"future aggregate chunks are missing for {view}")
        aggregate_chunks += len(chunks)
        for chunk in chunks:
            owner = _q1(
                cur,
                "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid=%s::regclass",
                (chunk,),
            )[0]
            _require(owner == CAGG_OWNER, f"future chunk {chunk} has wrong owner")
            _require(_has_privilege(cur, CAGG_OWNER, chunk, "SELECT"), f"aggregate owner cannot read future chunk {chunk}")
            for role in TENANT_ROLES + ("app_tenant_owner",):
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                    _require(not _has_privilege(cur, role, chunk, privilege), f"{role} can {privilege} future chunk {chunk}")
            _require(_public_privileges(cur, chunk) == 0, f"future chunk {chunk} has a PUBLIC grant")

    for view in AGGREGATE_VIEWS:
        relation = f"public.{view}"
        _require(_public_privileges(cur, relation) == 0, f"{view} has a PUBLIC grant")
        _require(_has_privilege(cur, "app_tenant_owner", relation, "SELECT"), f"app_tenant_owner cannot read {view}")
        for role in TENANT_ROLES:
            _require(not _has_privilege(cur, role, relation, "SELECT"), f"{role} can read {view} directly")

    checkpoint = "public.metric_aggregate_checkpoints"
    for privilege in ("SELECT", "INSERT"):
        _require(_has_privilege(cur, CAGG_OWNER, checkpoint, privilege), f"aggregate owner lacks checkpoint {privilege}")
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        _require(not _has_privilege(cur, CAGG_OWNER, checkpoint, privilege), f"aggregate owner can {privilege} checkpoints")
    for role in TENANT_ROLES + ("app_tenant_owner",):
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            _require(not _has_privilege(cur, role, checkpoint, privilege), f"{role} can {privilege} checkpoints")
    _require(_public_privileges(cur, checkpoint) == 0, "checkpoint table has a PUBLIC grant")

    _require(
        not _q1(cur, "SELECT has_schema_privilege(%s, 'public', 'CREATE')", (CAGG_OWNER,))[0],
        "aggregate owner can create public objects",
    )
    _require(
        _q1(cur, "SELECT has_schema_privilege(%s, '_timescaledb_internal', 'USAGE')", (CAGG_OWNER,))[0],
        "aggregate owner lacks internal schema usage",
    )
    _require(
        not _q1(cur, "SELECT has_schema_privilege(%s, '_timescaledb_internal', 'CREATE')", (CAGG_OWNER,))[0],
        "aggregate owner can create internal objects",
    )

    visible = {}
    for table in RAW_TABLES:
        cur.execute(f"SET ROLE {CAGG_OWNER}")
        try:
            visible[table] = _q1(
                cur,
                f"SELECT count(DISTINCT org_id) FROM public.{table} WHERE metric=%s",
                (raw_metrics[table],),
            )[0]
        finally:
            cur.execute("RESET ROLE")
        _require(visible[table] == 2, f"aggregate owner cannot see both tenants in {table} under RLS")

    import psycopg

    for view in AGGREGATE_VIEWS:
        for role in TENANT_ROLES:
            cur.execute(f"SET ROLE {role}")
            try:
                try:
                    cur.execute(f"SELECT count(*) FROM public.{view}")
                except psycopg.Error as exc:
                    _require(
                        getattr(exc, "sqlstate", None) == "42501",
                        f"{role} failed with unexpected SQLSTATE reading {view}",
                    )
                else:
                    raise ProbeError(f"{role} read the aggregate view {view} directly")
            finally:
                cur.execute("RESET ROLE")

    for function in TENANT_FUNCTIONS:
        signature = _function_signature(function)
        _require(
            _q1(cur, "SELECT has_function_privilege('app_role', %s::regprocedure, 'EXECUTE')", (signature,))[0],
            f"app_role cannot execute {function}",
        )
        for role in ("svc_ingest", "nms_auth"):
            _require(
                not _q1(cur, "SELECT has_function_privilege(%s, %s::regprocedure, 'EXECUTE')", (role, signature))[0],
                f"{role} can execute {function}",
            )
        _require(_public_function_privileges(cur, signature) == 0, f"{function} has a PUBLIC grant")

    org_a, _site_a, device_a, interface_a = tenant_a
    org_b, _site_b, device_b, interface_b = tenant_b
    query_specs_a = (
        ("metric_if_5m_query", (device_a, interface_a, metric, range_start, range_end)),
        ("metric_if_1h_query", (device_a, interface_a, metric, range_start, range_end)),
        ("metric_host_5m_query", (device_a, host_metric, range_start, range_end)),
        ("metric_host_1h_query", (device_a, host_metric, range_start, range_end)),
        ("metric_sensor_5m_query", (device_a, sensor_name, sensor_metric, range_start, range_end)),
        ("metric_sensor_1h_query", (device_a, sensor_name, sensor_metric, range_start, range_end)),
    )
    query_specs_b = (
        ("metric_if_5m_query", (device_b, interface_b, metric, range_start, range_end)),
        ("metric_if_1h_query", (device_b, interface_b, metric, range_start, range_end)),
        ("metric_host_5m_query", (device_b, host_metric, range_start, range_end)),
        ("metric_host_1h_query", (device_b, host_metric, range_start, range_end)),
        ("metric_sensor_5m_query", (device_b, sensor_name, sensor_metric, range_start, range_end)),
        ("metric_sensor_1h_query", (device_b, sensor_name, sensor_metric, range_start, range_end)),
    )
    counts_a = _tenant_query_counts(config, org_a, query_specs_a)
    counts_b = _tenant_query_counts(config, org_b, query_specs_b)
    for function, count in counts_a.items():
        _require(count >= 1, f"tenant A query {function} returned no rows")
    for function, count in counts_b.items():
        _require(count >= 1, f"tenant B query {function} returned no rows")

    # --- materialization ownership and direct-access denial -----------------
    for view in AGGREGATE_VIEWS:
        schema, name = _materialization(cur, view)
        materialization = f"{schema}.{name}"
        _require(
            _has_privilege(cur, CAGG_OWNER, materialization, "SELECT"),
            f"aggregate owner cannot read the materialization of {view}",
        )
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            _require(
                not _has_privilege(cur, "app_tenant_owner", materialization, privilege),
                f"app_tenant_owner has direct {privilege} on the materialization of {view}",
            )

    # --- the aggregate-owner raw RLS policies must keep their exact shape --
    for table in RAW_TABLES:
        policy = f"{table}_select_cagg_owner"
        policies = _q1(
            cur,
            "SELECT count(*) FROM pg_policies "
            "WHERE schemaname='public' AND tablename=%s AND policyname=%s "
            "AND cmd='SELECT' AND permissive='PERMISSIVE' AND qual='true' "
            "AND %s::name = ANY(roles)",
            (table, policy, CAGG_OWNER),
        )[0]
        _require(policies == 1, f"aggregate-owner RLS policy is missing on {table}")

    # --- the aggregate owner must not reach the signing keys ----------------
    crypto_schema = _q1(
        cur, "SELECT count(*) FROM pg_namespace WHERE nspname='app_crypto'"
    )[0]
    if crypto_schema:
        _require(
            not _q1(
                cur,
                "SELECT has_schema_privilege(%s, 'app_crypto', 'USAGE')",
                (CAGG_OWNER,),
            )[0],
            "aggregate owner can use the app_crypto schema",
        )
        signing_keys = _q1(
            cur,
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='app_crypto' AND c.relname='signing_keys'",
        )[0]
        if signing_keys:
            _require(
                not _q1(
                    cur,
                    "SELECT has_table_privilege(%s, 'app_crypto.signing_keys', 'SELECT')",
                    (CAGG_OWNER,),
                )[0],
                "aggregate owner can read app_crypto.signing_keys",
            )

    # --- no PUBLIC or tenant default privileges on the internal schema -----
    default_acl_grants = _q1(
        cur,
        "SELECT count(*) FROM pg_default_acl d "
        "JOIN pg_namespace n ON n.oid = d.defaclnamespace "
        "CROSS JOIN LATERAL aclexplode(d.defaclacl) acl "
        "WHERE n.nspname = '_timescaledb_internal' AND ("
        "acl.grantee = 0 OR acl.grantee IN ("
        "SELECT oid FROM pg_roles WHERE rolname IN ('app_role','svc_ingest','nms_auth')))",
    )[0]
    _require(
        default_acl_grants == 0,
        "default privileges expose internal tables to tenant roles",
    )

    # --- the six tenant query functions stay SECURITY DEFINER with a pinned
    #     search_path, so a caller cannot redirect object resolution ------
    for function in TENANT_FUNCTIONS:
        signature = _function_signature(function)
        row = _q1(
            cur,
            "SELECT p.prosecdef, EXISTS ("
            "SELECT 1 FROM unnest(p.proconfig) cfg "
            "WHERE cfg = 'search_path=pg_catalog, pg_temp') "
            "FROM pg_proc p WHERE p.oid = %s::regprocedure",
            (signature,),
        )
        _require(row is not None, f"tenant function is missing: {function}")
        _require(row[0] is True, f"tenant function is not SECURITY DEFINER: {function}")
        _require(row[1] is True, f"tenant function does not pin its search_path: {function}")

    # --- the counter-rate helper stays out of the tenant roles' reach ------
    counter_rate = (
        "public.metric_counter_rate(double precision,double precision,"
        "timestamptz,timestamptz,smallint,double precision,bigint,bigint,"
        "integer,boolean,boolean)"
    )
    for role in ("svc_ingest", "nms_auth"):
        _require(
            not _q1(
                cur,
                "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
                (role, counter_rate),
            )[0],
            f"{role} can execute the counter-rate helper",
        )
    _require(
        _public_function_privileges(cur, counter_rate) == 0,
        "counter-rate helper has a PUBLIC grant",
    )
    _require(
        _q1(
            cur,
            "SELECT has_function_privilege('app_role', %s, 'EXECUTE')",
            (counter_rate,),
        )[0],
        "app_role cannot execute the counter-rate helper",
    )

    return {
        "raw_chunks_checked": raw_chunks,
        "aggregate_chunks_checked": aggregate_chunks,
        "raw_tables_checked": list(RAW_TABLES),
        "aggregate_views_checked": list(AGGREGATE_VIEWS),
        "checkpoint_privileges": {"owner_select_insert": True, "owner_update_delete_truncate": False},
        "aggregate_owner_visible_tenants": visible,
        "tenant_role_direct_read_denied": True,
        "tenant_functions_checked": list(TENANT_FUNCTIONS),
        "tenant_query_counts": {"a": counts_a, "b": counts_b},
        "materialization_access_checked": list(AGGREGATE_VIEWS),
        "aggregate_owner_rls_policies_checked": [
            f"{table}_select_cagg_owner" for table in RAW_TABLES
        ],
        "signing_keys_unreachable": True,
        "internal_default_acl_grants": default_acl_grants,
        "tenant_functions_security_definer": list(TENANT_FUNCTIONS),
        "counter_rate_helper_tenant_execute_denied": True,
        "public_grants": 0,
    }


class P4Interrupted(ProbeError):
    pass


def _aggregate_password_is_null(cur):
    row = _q1(cur, "SELECT rolpassword IS NULL FROM pg_authid WHERE rolname=%s", (CAGG_OWNER,))
    return row is not None and row[0] is True


def _restore_aggregate_password(config, conn):
    methods = []
    last_error = None
    try:
        cur = conn.cursor()
        cur.execute("ALTER ROLE app_tenant_cagg_owner PASSWORD NULL")
        if _aggregate_password_is_null(cur):
            return "existing_connection"
        last_error = "existing connection did not observe PASSWORD NULL"
    except Exception as exc:  # noqa: BLE001 - cleanup must try the fresh path
        last_error = type(exc).__name__
    try:
        fresh = _connect(config)
        try:
            fresh_cur = fresh.cursor()
            fresh_cur.execute("ALTER ROLE app_tenant_cagg_owner PASSWORD NULL")
            if not _aggregate_password_is_null(fresh_cur):
                last_error = "fresh connection did not observe PASSWORD NULL"
            else:
                methods.append("fresh_connection")
        finally:
            fresh.close()
    except Exception as exc:  # noqa: BLE001 - report recovery, never hide failure
        last_error = type(exc).__name__
    if methods:
        return methods[-1]
    raise ProbeError(
        "aggregate-owner password cleanup could not be verified; "
        "run ALTER ROLE app_tenant_cagg_owner PASSWORD NULL and verify rolpassword IS NULL "
        f"(last_error={last_error or 'unknown'})"
    )


def _install_p4_signal_handlers():
    previous = {}

    def handler(signum, _frame):
        raise P4Interrupted(f"P4 interrupted by signal {signum}; attempting password cleanup")

    for signum in (signal.SIGTERM, signal.SIGINT):
        previous[signum] = signal.signal(signum, handler)
    return previous


def _restore_signal_handlers(previous):
    for signum, handler in previous.items():
        signal.signal(signum, handler)


def gate_p4(conn, config):
    cur = conn.cursor()
    role = _role_state(cur)
    _require(role["rolconnlimit"] == 0, "aggregate owner connection limit is not 0")
    ephemeral = secrets.token_urlsafe(32)
    import psycopg

    result = {
        "role_connection_limit_error": True,
        "connection_limit": role["rolconnlimit"],
        "password_restored": False,
    }
    previous_handlers = _install_p4_signal_handlers()
    try:
        _require(role["password_is_null"] is True, "aggregate owner password is not NULL before P4")
        try:
            cur.execute("ALTER ROLE app_tenant_cagg_owner PASSWORD %s", (ephemeral,))
        except psycopg.Error as exc:
            raise ProbeError("cannot set the ephemeral aggregate-owner password") from exc

        sqlstate = None
        try:
            failed = psycopg.connect(
                host=envmod.HOST,
                port=envmod.PORT,
                dbname=envmod.DATABASE,
                user=CAGG_OWNER,
                password=ephemeral,
                connect_timeout=5,
                autocommit=True,
                sslmode="disable",
            )
        except psycopg.Error as exc:
            sqlstate = getattr(exc, "sqlstate", None)
            _require(sqlstate == "53300", f"direct login failed with SQLSTATE {sqlstate or 'unknown'}, expected 53300")
            diag = getattr(exc, "diag", None)
            message = str(getattr(diag, "message_primary", "") or "")
            lowered = message.lower()
            _require(
                CAGG_OWNER in message and ("connection limit" in lowered or "too many connections" in lowered),
                "direct login failed without the role connection-limit error",
            )
        else:
            failed.close()
            raise ProbeError("aggregate owner direct login unexpectedly succeeded")
        result["sqlstate"] = sqlstate
    finally:
        try:
            result["password_restored_by"] = _restore_aggregate_password(config, conn)
            result["password_restored"] = True
        except ProbeError:
            result["operator_recovery_instruction"] = P4_RECOVERY_INSTRUCTION
            print(f"s12gate2 probe: operator recovery required: {P4_RECOVERY_INSTRUCTION}", file=sys.stderr)
            try:
                envmod.record_approval_event(
                    {"event": "p4_recovery_required", "instruction": P4_RECOVERY_INSTRUCTION},
                    attempt_id=_CURRENT_ATTEMPT["id"],
                )
            except envmod.S12Gate2Error:
                pass
            raise
        finally:
            _restore_signal_handlers(previous_handlers)
    return result


def _connect(config):
    import psycopg

    return psycopg.connect(config.database_url, connect_timeout=5, autocommit=True, sslmode="disable")


def _base_evidence(config):
    return {
        "schema_version": 1,
        "probe": envmod.PROJECT,
        "approval_ref": envmod.APPROVAL_REF,
        "baseline": envmod.BASELINE,
        "provenance": "local non-independent baseline; R-PROV-01 probe-only acceptance",
        "production_authorized": False,
        "stop_conditions": list(STOP_CONDITIONS),
    }


def _verify_ledger(rows, expected):
    """Verify the exact 01-12 migration ledger against expected checksums.

    Pure function: it takes the ledger rows and the expected checksum map and
    returns the observed version/checksum map. It performs no database access,
    so it can be regression-tested without a live database.
    """
    actual = {str(version): str(checksum) for version, checksum in rows}
    _require(len(rows) == len(expected), "migration ledger row count is not the exact 12 migrations")
    _require(set(actual) == set(expected), "migration ledger versions are not exactly 01-12")
    for version, checksum in expected.items():
        _require(
            hmac.compare_digest(actual[version], checksum),
            f"migration checksum mismatch for {version}",
        )
    return actual


def _check_init_ledger(conn):
    cur = conn.cursor()
    database, user = _q1(cur, "SELECT current_database(), current_user")
    _require(database == envmod.DATABASE, "connected database is not the exact gate2 database")
    _require(user == envmod.DB_USER, "connected user is not the exact gate2 owner")
    expected = envmod.expected_migration_checksums()
    rows = _q(cur, "SELECT version_num, checksum FROM public.schema_migrations ORDER BY version_num")
    actual = _verify_ledger(rows, expected)
    return {
        "database": database,
        "user": user,
        "migration_count": len(rows),
        "migration_versions": sorted(actual),
        "checksums": actual,
        "ledger_source": "database",
    }


def run_probe(config, evidence_dir):
    _cleanup_stale_repo_temps()
    evidence_dir = _prepare_evidence_dir(evidence_dir)
    evidence = _base_evidence(config)
    evidence.update({"started_at": _now(), "gates": {}, "overall_status": "fail"})
    conn = None
    attempt_id = secrets.token_hex(8)
    _CURRENT_ATTEMPT["id"] = attempt_id
    evidence["attempt_id"] = attempt_id
    evidence["approval_consumed"] = False
    try:
        guard.existing(str(config.env_file))
        approval_timestamp = envmod.validate_approval_record()
        # Freshness is required to START a probe attempt. The single-use
        # consumption below is what blocks any later attempt, and it is
        # independent of the timestamp.
        envmod.validate_approval_freshness(approval_timestamp)
        evidence["approval_timestamp"] = approval_timestamp.isoformat()
        # The single-use approval is consumed as the attempt starts, so a
        # failed attempt still consumes it. The ledger is never reset here.
        envmod.consume_approval(
            approval_timestamp=approval_timestamp,
            attempt_id=attempt_id,
        )
        evidence["approval_consumed"] = True
        conn = _connect(config)
        evidence["init_ledger"] = _check_init_ledger(conn)
        evidence["init_ledger"]["status"] = "pass"
        for name, function in (("P0", gate_p0), ("P1", gate_p1), ("P2", gate_p2), ("P3", gate_p3), ("P4", gate_p4)):
            try:
                if name == "P0":
                    details = function(config)
                elif name in ("P3", "P4"):
                    details = function(conn, config)
                else:
                    details = function(conn)
            except Exception as exc:
                evidence["gates"][name] = {"status": "fail", "details": _error_details(exc, config)}
                print(f"{name}: FAIL")
                break
            evidence["gates"][name] = {"status": "pass", "details": details}
            print(f"{name}: PASS")
        else:
            evidence["overall_status"] = "pass"
    except Exception as exc:
        evidence["error"] = _error_details(exc, config)
    finally:
        if conn is not None:
            conn.close()
        evidence["finished_at"] = _now()
        _write_json(evidence_dir / "s12gate2-evidence.json", evidence)
    return 0 if evidence["overall_status"] == "pass" else 1


def _catalog(conn):
    cur = conn.cursor()
    roles = _q(
        cur,
        "SELECT rolname, rolcanlogin, rolconnlimit, rolbypassrls, rolinherit, "
        "rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolpassword IS NULL "
        "FROM pg_roles WHERE rolname=%s",
        (CAGG_OWNER,),
    )
    jobs = _q(
        cur,
        "SELECT job_id, proc_name, hypertable_schema, hypertable_name, owner, "
        "scheduled, config->>'drop_after' "
        "FROM timescaledb_information.jobs ORDER BY job_id",
    )
    caggs = _q(
        cur,
        "SELECT view_schema, view_name, materialization_hypertable_schema, "
        "materialization_hypertable_name, materialized_only "
        "FROM timescaledb_information.continuous_aggregates ORDER BY view_name",
    )
    migrations = _q1(cur, "SELECT count(*) FROM public.schema_migrations")[0]
    return {
        "current_database": _q1(cur, "SELECT current_database()")[0],
        "current_user": _q1(cur, "SELECT current_user")[0],
        "aggregate_owner": roles,
        "jobs": jobs,
        "continuous_aggregates": caggs,
        "migration_count": migrations,
    }


def capture(config, evidence_dir):
    _cleanup_stale_repo_temps()
    evidence_dir = _prepare_evidence_dir(evidence_dir, allow_existing=True)
    evidence = _base_evidence(config)
    evidence.update({"captured_at": _now(), "capture_status": "incomplete", "database_available": False})
    conn = None
    try:
        guard.existing(str(config.env_file))
        # Content and scope only: an expired approval must not block a safe
        # teardown capture. The target-identity guard, the 01-12 ledger gate
        # and the evidence-directory rules are unchanged.
        approval_timestamp = envmod.validate_approval_record()
        evidence["approval_timestamp"] = approval_timestamp.isoformat()
        conn = _connect(config)
        evidence["catalog"] = _catalog(conn)
        # A capture is only complete when the migration ledger still matches
        # the reviewed migration files exactly.
        expected = envmod.expected_migration_checksums()
        rows = _q(
            conn.cursor(),
            "SELECT version_num, checksum FROM public.schema_migrations ORDER BY version_num",
        )
        actual = _verify_ledger(rows, expected)
        evidence["init_ledger"] = {
            "migration_count": len(rows),
            "migration_versions": sorted(actual),
            "ledger_source": "database",
            "status": "pass",
        }
        evidence["database_available"] = True
        evidence["capture_status"] = "complete"
    except Exception as exc:
        evidence["error"] = _error_details(exc, config)
    finally:
        if conn is not None:
            conn.close()
        _write_json(evidence_dir / "s12gate2-teardown.json", evidence)
    return 0 if evidence["capture_status"] == "complete" else 1


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("run", "capture"))
    parser.add_argument("--env-file", default=str(envmod.DEFAULT_ENV_FILE))
    parser.add_argument("--evidence-dir", required=True)
    args = parser.parse_args(argv)
    try:
        config = envmod.load_config(args.env_file)
    except envmod.S12Gate2Error as exc:
        print(f"s12gate2 probe: {exc}", file=sys.stderr)
        return 1
    try:
        if args.mode == "run":
            return run_probe(config, args.evidence_dir)
        return capture(config, args.evidence_dir)
    except (ProbeError, envmod.S12Gate2Error, guard.GuardError) as exc:
        print(f"s12gate2 probe: {_sanitize(exc, config)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
