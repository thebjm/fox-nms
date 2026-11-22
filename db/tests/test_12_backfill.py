#!/usr/bin/env python3
"""Stage 12 live checkpoint/backfill semantics tests.

Migration 12 creates the durable checkpoint table and the aggregates but does
not execute a backfill. These tests exercise the approved operations directly
as `app_tenant_cagg_owner`: bounded 5-minute refreshes, durable checkpoints,
resume from the last completed range, completed-rerun no-op behavior, and
atomic checkpoint writes.

The module is loaded by stage12_bootstrap.py, which enforces stage12_guard
before this file is imported.
"""
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

from stage12_guard import enforce

enforce()

import psycopg
from psycopg import errors as pgerr
from psycopg import sql

DBURL = os.environ["DATABASE_URL"]
PASS, FAIL = 0, 0
UID = uuid.uuid4().hex[:8]
VIEW = "metric_if_5m_v1"
CAGG_OWNER = "app_tenant_cagg_owner"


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


with psycopg.connect(DBURL, autocommit=True) as conn:
    cur = conn.cursor()

    def q_one(query, params=()):
        cur.execute(query, params)
        return cur.fetchone()

    def checkpoint_exists(start):
        return q_one(
            "SELECT 1 FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            (VIEW, start),
        ) is not None

    def complete_range(start, end):
        if checkpoint_exists(start):
            return False
        cur.execute(f"SET ROLE {CAGG_OWNER}")
        try:
            cur.execute(
                "CALL refresh_continuous_aggregate('public.metric_if_5m_v1', %s, %s)",
                (start, end),
            )
            cur.execute(
                "INSERT INTO public.metric_aggregate_checkpoints "
                "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s) "
                "ON CONFLICT (aggregate_name, range_start) DO NOTHING",
                (VIEW, start, end),
            )
        finally:
            cur.execute("RESET ROLE")
        return True

    def signature(org, device, interface, metric):
        mat = q_one(
            "SELECT materialization_hypertable_schema, materialization_hypertable_name "
            "FROM timescaledb_information.continuous_aggregates "
            "WHERE view_schema='public' AND view_name::text = %s::text",
            (VIEW,),
        )
        table = sql.SQL("{}.{}").format(sql.Identifier(mat[0]), sql.Identifier(mat[1]))
        row = q_one(
            sql.SQL(
                "SELECT count(*), coalesce(sum(sample_count),0), "
                "coalesce(sum(sum_value),0) FROM {} "
                "WHERE org_id=%s AND device_id=%s AND interface_id=%s AND metric=%s"
            ).format(table),
            (org, device, interface, metric),
        )
        return (row[0], int(row[1]), round(row[2], 9))

    def t_bounded_resume_and_noop():
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        base = (now - timedelta(hours=9)).replace(minute=0, second=0, microsecond=0)
        org, site, device, interface = (uuid.uuid4() for _ in range(4))
        metric = f"backfill_{UID}"
        cur.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
            (org, f"org-{UID}-b", f"org-{UID}-b"),
        )
        cur.execute(
            "INSERT INTO sites (id, org_id, name, slug) VALUES (%s,%s,%s,%s)",
            (site, org, f"site-{UID}-b", f"site-{UID}-b"),
        )
        values = list(range(1, 13))
        for i, value in enumerate(values):
            cur.execute(
                "INSERT INTO metric_if "
                "(time, org_id, site_id, device_id, interface_id, ifindex_snapshot, "
                " metric, value, sys_uptime, counter_bits) "
                "VALUES (%s,%s,%s,%s,%s,1,%s,%s,1000,64)",
                (base + timedelta(minutes=5 * i + 1), org, site, device,
                 interface, metric, float(value)),
            )

        ranges = [(base + timedelta(minutes=5 * i),
                   base + timedelta(minutes=5 * (i + 1))) for i in range(12)]
        assert all(end - start == timedelta(minutes=5) for start, end in ranges)

        completed = [complete_range(start, end) for start, end in ranges[:6]]
        assert all(completed), "initial bounded batch was skipped"
        assert signature(org, device, interface, metric) == (6, 6, 21)
        assert q_one(
            "SELECT count(*) FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start >= %s AND range_start < %s",
            (VIEW, base, base + timedelta(hours=1)),
        )[0] == 6

        resume_start = q_one(
            "SELECT max(range_end) FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start >= %s AND range_start < %s",
            (VIEW, base, base + timedelta(hours=1)),
        )[0]
        assert resume_start == base + timedelta(minutes=30)
        resumed = [complete_range(start, end) for start, end in ranges
                   if start >= resume_start]
        assert all(resumed), "resume processed a completed range"
        assert q_one(
            "SELECT count(*) FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start >= %s AND range_start < %s",
            (VIEW, base, base + timedelta(hours=1)),
        )[0] == 12
        assert signature(org, device, interface, metric) == (12, 12, 78)

        before = q_one(
            "SELECT count(*), max(completed_at) FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start >= %s AND range_start < %s",
            (VIEW, base, base + timedelta(hours=1)),
        )
        rerun = [complete_range(start, end) for start, end in ranges]
        after = q_one(
            "SELECT count(*), max(completed_at) FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start >= %s AND range_start < %s",
            (VIEW, base, base + timedelta(hours=1)),
        )
        assert not any(rerun), "completed rerun refreshed a range"
        assert before == after, "completed rerun rewrote a checkpoint"
        assert signature(org, device, interface, metric) == (12, 12, 78)

        cur.execute(
            "INSERT INTO metric_if "
            "(time, org_id, site_id, device_id, interface_id, ifindex_snapshot, "
            " metric, value, sys_uptime, counter_bits) "
            "VALUES (%s,%s,%s,%s,%s,1,%s,100.0,1000,64)",
            (base + timedelta(minutes=1), org, site, device, interface, metric),
        )
        assert not any(complete_range(start, end) for start, end in ranges)
        assert signature(org, device, interface, metric) == (12, 12, 78)

        cur.execute(f"SET ROLE {CAGG_OWNER}")
        try:
            cur.execute(
                "CALL refresh_continuous_aggregate('public.metric_if_5m_v1', %s, %s)",
                (base, base + timedelta(minutes=5)),
            )
        finally:
            cur.execute("RESET ROLE")
        assert signature(org, device, interface, metric) == (12, 13, 178)

    def t_checkpoint_constraints():
        start = datetime(2021, 1, 1, tzinfo=timezone.utc)
        end = start + timedelta(minutes=5)
        cases = (
            ("metric_bad_v1", start, end),
            (VIEW, start, start),
            (VIEW, end, start),
        )
        for name, s, e in cases:
            try:
                cur.execute(
                    "INSERT INTO public.metric_aggregate_checkpoints "
                    "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s)",
                    (name, s, e),
                )
            except (pgerr.CheckViolation, pgerr.UniqueViolation):
                pass
            else:
                raise AssertionError(f"checkpoint constraint accepted {name} {s} {e}")
        cur.execute(
            "INSERT INTO public.metric_aggregate_checkpoints "
            "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s) "
            "ON CONFLICT DO NOTHING",
            (VIEW, start, end),
        )
        try:
            cur.execute(
                "INSERT INTO public.metric_aggregate_checkpoints "
                "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s)",
                (VIEW, start, end + timedelta(minutes=5)),
            )
        except pgerr.UniqueViolation:
            pass
        else:
            raise AssertionError("duplicate checkpoint range accepted")
        cur.execute(
            "DELETE FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            (VIEW, start),
        )

    def t_checkpoint_atomicity():
        start = datetime(2021, 2, 1, tzinfo=timezone.utc)
        try:
            with conn.transaction():
                cur.execute(
                    "INSERT INTO public.metric_aggregate_checkpoints "
                    "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s)",
                    (VIEW, start, start + timedelta(minutes=5)),
                )
                raise RuntimeError("rollback checkpoint probe")
        except RuntimeError:
            pass
        assert q_one(
            "SELECT count(*) FROM public.metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            (VIEW, start),
        )[0] == 0, "checkpoint write was not atomic"

    for name, fn in (
        ("bounded resume and completed no-op", t_bounded_resume_and_noop),
        ("checkpoint constraints", t_checkpoint_constraints),
        ("checkpoint atomicity", t_checkpoint_atomicity),
    ):
        check(name, fn)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
