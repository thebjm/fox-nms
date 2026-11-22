#!/usr/bin/env python3
"""Stage 12 live tests: aggregates, ACLs, retention, and tenant query functions.

The module is loaded by stage12_bootstrap.py, which enforces stage12_guard
before this file is imported. All database access uses DATABASE_URL supplied by
the guard; no connection string or credential is defined here.
"""
import hashlib
import hmac
import os
import sys
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone

from stage12_guard import enforce

enforce()

import psycopg
from psycopg import errors as pgerr

import stage12_job_matching as job_matching

DBURL = os.environ["DATABASE_URL"]
PASS, FAIL = 0, 0
UID = uuid.uuid4().hex[:8]
TEST_KEY = bytes(range(32))
API_ROLE = "nms_api"
API_PASSWORD = "nms-test-only-change-me"
CAGG_OWNER = "app_tenant_cagg_owner"
WINDOW_SECONDS = 300
VIEWS = (
    "metric_if_5m_v1", "metric_host_5m_v1", "metric_sensor_5m_v1",
    "metric_if_1h_v1", "metric_host_1h_v1", "metric_sensor_1h_v1",
)
TENANT_FUNCTIONS = (
    "metric_if_5m_query", "metric_if_1h_query",
    "metric_host_5m_query", "metric_host_1h_query",
    "metric_sensor_5m_query", "metric_sensor_1h_query",
)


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


def q_one(cur, query, params=()):
    cur.execute(query, params)
    return cur.fetchone()


def canonical(key_id, org_id, site_id, window, pid):
    text = f"{key_id}\x1f{org_id}\x1f{site_id or ''}\x1f{window}\x1f{pid}\x1f\x1f"
    return text.encode("utf-8")


def api_url():
    parts = urllib.parse.urlsplit(DBURL)
    netloc = "{}:{}@{}:{}".format(
        urllib.parse.quote(API_ROLE, safe=""),
        urllib.parse.quote(API_PASSWORD, safe=""),
        parts.hostname,
        parts.port or 5432,
    )
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def cagg_owner_url():
    parts = urllib.parse.urlsplit(DBURL)
    netloc = "{}@{}:{}".format(
        urllib.parse.quote(CAGG_OWNER, safe=""),
        parts.hostname,
        parts.port or 5432,
    )
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def materialization(cur, view):
    return q_one(
        cur,
        "SELECT materialization_hypertable_schema, materialization_hypertable_name "
        "FROM timescaledb_information.continuous_aggregates "
        "WHERE view_schema='public' AND view_name::text = %s::text",
        (view,),
    )


with psycopg.connect(DBURL, autocommit=True) as admin:
    cur = admin.cursor()

    def refresh(view, start, end):
        cur.execute(f"SET ROLE {CAGG_OWNER}")
        try:
            cur.execute(
                "CALL refresh_continuous_aggregate(%s::regclass, %s, %s)",
                (f"public.{view}", start, end),
            )
        finally:
            cur.execute("RESET ROLE")

    def t_views_exist():
        cur.execute(
            "SELECT view_name FROM timescaledb_information.continuous_aggregates "
            "WHERE view_schema='public' AND view_name::text = ANY(%s::text[])",
            (list(VIEWS),),
        )
        got = {row[0] for row in cur.fetchall()}
        assert got == set(VIEWS), f"aggregate set mismatch: {got}"

    def t_expected_columns():
        expected = {
            "metric_if_5m_v1": {
                "bucket", "org_id", "site_id", "device_id", "interface_id",
                "metric", "counter_bits", "sample_count", "sum_value",
                "min_value", "max_value", "first_value", "first_time",
                "last_value", "last_time", "first_sys_uptime", "last_sys_uptime",
            },
            "metric_host_5m_v1": {
                "bucket", "org_id", "site_id", "device_id", "metric",
                "sample_count", "sum_value", "min_value", "max_value",
                "first_value", "first_time", "last_value", "last_time",
                "first_sys_uptime", "last_sys_uptime",
            },
            "metric_sensor_5m_v1": {
                "bucket", "org_id", "site_id", "device_id", "sensor_name",
                "metric", "sample_count", "sum_value", "min_value",
                "max_value", "first_value", "first_time", "last_value",
                "last_time",
            },
        }
        expected["metric_if_1h_v1"] = expected["metric_if_5m_v1"]
        expected["metric_host_1h_v1"] = expected["metric_host_5m_v1"]
        expected["metric_sensor_1h_v1"] = expected["metric_sensor_5m_v1"]
        for view, cols in expected.items():
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=%s",
                (view,),
            )
            got = {row[0] for row in cur.fetchall()}
            assert got == cols, f"{view} columns mismatch: {got ^ cols}"

    def t_rls_restored():
        cur.execute(
            "SELECT relname, relrowsecurity FROM pg_class "
            "WHERE relnamespace='public'::regnamespace "
            "AND relname IN ('metric_if','metric_host','metric_sensor')"
        )
        got = dict(cur.fetchall())
        assert got == {"metric_if": True, "metric_host": True, "metric_sensor": True}, got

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

    def t_no_default_internal_grants():
        cur.execute(
            "SELECT count(*) FROM pg_default_acl d "
            "JOIN pg_namespace n ON n.oid=d.defaclnamespace "
            "CROSS JOIN LATERAL aclexplode(d.defaclacl) acl "
            "WHERE n.nspname='_timescaledb_internal' "
            "AND (acl.grantee=0 OR acl.grantee IN "
            "  (SELECT oid FROM pg_roles WHERE rolname IN ('app_role','svc_ingest','nms_auth')))"
        )
        assert cur.fetchone()[0] == 0, "tenant roles have default internal privileges"

    def t_no_tenant_grants():
        for view in VIEWS:
            for role in ("app_role", "svc_ingest", "nms_auth"):
                assert not q_one(
                    cur,
                    "SELECT has_table_privilege(%s, %s, 'SELECT')",
                    (role, f"public.{view}"),
                )[0], f"{role} has direct SELECT on {view}"
            mat_schema, mat_name = materialization(cur, view)
            for role in ("app_role", "svc_ingest", "nms_auth"):
                assert not q_one(
                    cur,
                    "SELECT has_table_privilege(%s, %s, 'SELECT')",
                    (role, f"{mat_schema}.{mat_name}"),
                )[0], f"{role} has direct SELECT on {view} materialization"
            assert not q_one(
                cur,
                "SELECT has_table_privilege('app_tenant_owner', %s, 'SELECT')",
                (f"{mat_schema}.{mat_name}",),
            )[0], f"app_tenant_owner has direct SELECT on {view} materialization"
            cur.execute(
                "SELECT public.show_chunks(%s::regclass)",
                (f"{mat_schema}.{mat_name}",),
            )
            for (chunk,) in cur.fetchall():
                for role in ("app_role", "svc_ingest", "nms_auth"):
                    assert not q_one(
                        cur,
                        "SELECT has_table_privilege(%s, %s, 'SELECT')",
                        (role, chunk),
                    )[0], f"{role} has direct SELECT on {view} chunk {chunk}"
                assert not q_one(
                    cur,
                    "SELECT has_table_privilege('app_tenant_owner', %s, 'SELECT')",
                    (chunk,),
                )[0], f"app_tenant_owner has direct SELECT on {view} chunk {chunk}"

    def t_cagg_owner_role():
        row = q_one(
            cur,
            "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
            "rolreplication, rolbypassrls, rolinherit, rolconnlimit "
            "FROM pg_roles WHERE rolname=%s",
            (CAGG_OWNER,),
        )
        assert row == (True, False, False, False, False, False, False, 0), row
        assert q_one(
            cur,
            "SELECT rolpassword IS NULL FROM pg_authid WHERE rolname=%s",
            (CAGG_OWNER,),
        )[0], "aggregate owner has a password"
        assert q_one(
            cur,
            "SELECT count(*) FROM pg_auth_members "
            "WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s) "
            "OR roleid=(SELECT oid FROM pg_roles WHERE rolname=%s)",
            (CAGG_OWNER, CAGG_OWNER),
        )[0] == 0, "aggregate owner has role memberships"
        assert not q_one(
            cur,
            "SELECT rolcanlogin FROM pg_roles WHERE rolname='app_tenant_owner'",
        )[0], "app_tenant_owner unexpectedly has LOGIN"
        assert not q_one(
            cur,
            "SELECT has_schema_privilege('app_tenant_owner', 'public', 'CREATE')",
        )[0], "app_tenant_owner can create public objects"
        assert not q_one(
            cur,
            "SELECT has_schema_privilege(%s, 'app_crypto', 'USAGE')",
            (CAGG_OWNER,),
        )[0], "aggregate owner has app_crypto USAGE"
        assert not q_one(
            cur,
            "SELECT has_table_privilege(%s, 'app_crypto.signing_keys', 'SELECT')",
            (CAGG_OWNER,),
        )[0], "aggregate owner can read signing keys"
        for schema, privilege, expected in (
            ("public", "USAGE", True),
            ("public", "CREATE", False),
            ("_timescaledb_internal", "USAGE", True),
            ("_timescaledb_internal", "CREATE", False),
        ):
            assert q_one(
                cur,
                "SELECT has_schema_privilege(%s, %s, %s)",
                (CAGG_OWNER, schema, privilege),
            )[0] is expected, f"aggregate owner schema {schema} {privilege} wrong"
        for raw in ("metric_if", "metric_host", "metric_sensor"):
            assert q_one(
                cur,
                "SELECT has_table_privilege(%s, %s, 'SELECT')",
                (CAGG_OWNER, f"public.{raw}"),
            )[0], f"aggregate owner cannot read {raw}"
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not q_one(
                    cur,
                    "SELECT has_table_privilege(%s, %s, %s)",
                    (CAGG_OWNER, f"public.{raw}", privilege),
                )[0], f"aggregate owner can {privilege} {raw}"
        assert q_one(
            cur,
            "SELECT count(*) FROM pg_policies WHERE schemaname='public' "
            "AND tablename::text = ANY(%s::text[]) "
            "AND policyname = (tablename::text || '_select_cagg_owner')::name "
            "AND %s::name = ANY(roles) AND cmd='SELECT' "
            "AND permissive='PERMISSIVE' AND qual='true'",
            (["metric_if", "metric_host", "metric_sensor"], CAGG_OWNER),
        )[0] == 3, "aggregate-owner raw RLS policies missing"
        for view in VIEWS:
            assert q_one(
                cur,
                "SELECT pg_get_userbyid(relowner) FROM pg_class "
                "WHERE oid=%s::regclass",
                (f"public.{view}",),
            )[0] == CAGG_OWNER, f"{view} owner wrong"
            mat_schema, mat_name = materialization(cur, view)
            assert q_one(
                cur,
                "SELECT pg_get_userbyid(relowner) FROM pg_class "
                "WHERE oid=%s::regclass",
                (f"{mat_schema}.{mat_name}",),
            )[0] == CAGG_OWNER, f"{view} materialization owner wrong"

    def t_owner_access():
        cur.execute("SET ROLE app_tenant_owner")
        try:
            for view in VIEWS:
                assert q_one(cur, f"SELECT count(*) FROM public.{view}")[0] >= 0
        finally:
            cur.execute("RESET ROLE")

    def t_tenant_functions():
        for fn in TENANT_FUNCTIONS:
            row = q_one(
                cur,
                "SELECT p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), p.proacl "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='app_tenant' AND p.proname=%s",
                (fn,),
            )
            assert row is not None, f"{fn} missing"
            assert row[0] is True, f"{fn} is not SECURITY DEFINER"
            assert "search_path=pg_catalog, pg_temp" in (row[1] or []), f"{fn} search_path"
            assert row[2] == "app_tenant_owner", f"{fn} owner {row[2]}"
            assert q_one(
                cur, "SELECT has_function_privilege('app_role', %s, 'EXECUTE')",
                (f"app_tenant.{fn}(uuid,uuid,text,timestamptz,timestamptz)"
                 if fn.startswith("metric_if") else
                 f"app_tenant.{fn}(uuid,text,timestamptz,timestamptz)"
                 if fn.startswith("metric_host") else
                 f"app_tenant.{fn}(uuid,text,text,timestamptz,timestamptz)",),
            )[0], f"{fn} app_role EXECUTE missing"
            assert not q_one(
                cur, "SELECT has_function_privilege('svc_ingest', %s, 'EXECUTE')",
                (f"app_tenant.{fn}(uuid,uuid,text,timestamptz,timestamptz)"
                 if fn.startswith("metric_if") else
                 f"app_tenant.{fn}(uuid,text,timestamptz,timestamptz)"
                 if fn.startswith("metric_host") else
                 f"app_tenant.{fn}(uuid,text,text,timestamptz,timestamptz)",),
            )[0], f"{fn} svc_ingest EXECUTE present"

    def t_retention_jobs():
        components_sql = job_matching.retention_component_sql(
            "(j.config->>'drop_after')::interval"
        )
        cur.execute(
            f"SELECT ca.view_name, j.job_id, j.owner::text, {components_sql} "
            "FROM timescaledb_information.continuous_aggregates ca "
            "JOIN timescaledb_information.jobs j ON "
            + job_matching.job_join_condition("j", "ca")
            + " WHERE ca.view_schema='public' "
            "AND ca.view_name::text = ANY(%s::text[]) "
            "AND j.proc_name = 'policy_retention'",
            (list(VIEWS),),
        )
        by_view = {}
        for row in cur.fetchall():
            by_view.setdefault(row[0], []).append(row)
        assert set(by_view) == set(VIEWS), f"retention set {set(by_view)}"
        for view, jobs in by_view.items():
            assert len(jobs) == 1, f"{view} retention policies {len(jobs)}"
            row = jobs[0]
            assert row[2] == CAGG_OWNER, f"{view} retention owner {row[2]}"
            assert job_matching.retention_components_match(
                view, dict(zip(job_matching.RETENTION_COMPONENT_NAMES, row[3:]))
            ), f"{view} retention intervals {row[3:]}"

    def t_checkpoint_table():
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='metric_aggregate_checkpoints'"
        )
        got = {row[0] for row in cur.fetchall()}
        assert got == {"aggregate_name", "range_start", "range_end", "completed_at"}, got
        for privilege in ("SELECT", "INSERT"):
            assert q_one(
                cur,
                "SELECT has_table_privilege(%s, "
                "'public.metric_aggregate_checkpoints', %s)",
                (CAGG_OWNER, privilege),
            )[0], f"{CAGG_OWNER} lacks checkpoint {privilege}"
        for role in ("app_tenant_owner", "app_role", "svc_ingest", "nms_auth"):
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not q_one(
                    cur,
                    "SELECT has_table_privilege(%s, "
                    "'public.metric_aggregate_checkpoints', %s)",
                    (role, privilege),
                )[0], f"{role} has checkpoint {privilege}"
        for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
            assert not q_one(
                cur,
                "SELECT has_table_privilege(%s, "
                "'public.metric_aggregate_checkpoints', %s)",
                (CAGG_OWNER, privilege),
            )[0], f"{CAGG_OWNER} has checkpoint {privilege}"
        start = datetime(2020, 1, 1, tzinfo=timezone.utc)
        end = start + timedelta(minutes=5)
        cur.execute(
            "INSERT INTO metric_aggregate_checkpoints "
            "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s) "
            "ON CONFLICT (aggregate_name, range_start) DO NOTHING",
            ("metric_if_5m_v1", start, end),
        )
        first = q_one(
            cur,
            "SELECT completed_at FROM metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            ("metric_if_5m_v1", start),
        )[0]
        time.sleep(0.01)
        cur.execute(
            "INSERT INTO metric_aggregate_checkpoints "
            "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s) "
            "ON CONFLICT (aggregate_name, range_start) DO NOTHING",
            ("metric_if_5m_v1", start, end),
        )
        second = q_one(
            cur,
            "SELECT completed_at FROM metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            ("metric_if_5m_v1", start),
        )[0]
        assert first == second, "completed checkpoint was rewritten"

        try:
            with admin.transaction():
                cur.execute(
                    "INSERT INTO metric_aggregate_checkpoints "
                    "(aggregate_name, range_start, range_end) VALUES (%s,%s,%s)",
                    ("metric_if_5m_v1", start + timedelta(days=1), end + timedelta(days=1)),
                )
                raise RuntimeError("rollback checkpoint probe")
        except RuntimeError:
            pass
        assert q_one(
            cur,
            "SELECT count(*) FROM metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            ("metric_if_5m_v1", start + timedelta(days=1)),
        )[0] == 0, "checkpoint insert was not atomic"
        cur.execute(
            "DELETE FROM metric_aggregate_checkpoints "
            "WHERE aggregate_name=%s AND range_start=%s",
            ("metric_if_5m_v1", start),
        )

    def t_moments_and_hierarchy():
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        bucket = now - timedelta(hours=4)
        bucket = bucket.replace(minute=0, second=0, microsecond=0)
        hour = bucket
        org, site, device, interface = (uuid.uuid4() for _ in range(4))
        metric = f"moment_{UID}"
        cur.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
            (org, f"org-{UID}", f"org-{UID}"),
        )
        cur.execute(
            "INSERT INTO sites (id, org_id, name, slug) VALUES (%s,%s,%s,%s)",
            (site, org, f"site-{UID}", f"site-{UID}"),
        )
        values = (10.0, 20.0, 30.0, 40.0)
        times = (bucket + timedelta(minutes=1), bucket + timedelta(minutes=2),
                 bucket + timedelta(minutes=3), bucket + timedelta(minutes=6))
        for value, ts in zip(values, times):
            cur.execute(
                "INSERT INTO metric_if "
                "(time, org_id, site_id, device_id, interface_id, ifindex_snapshot, "
                " metric, value, sys_uptime, counter_bits) "
                "VALUES (%s,%s,%s,%s,%s,1,%s,%s,%s,64)",
                (ts, org, site, device, interface, metric, value, int(value) * 100),
            )
        refresh("metric_if_5m_v1", bucket, bucket + timedelta(minutes=15))
        row = q_one(
            cur,
            "SELECT sample_count, sum_value, min_value, max_value, first_value, "
            "first_time, last_value, last_time, first_sys_uptime, last_sys_uptime "
            "FROM public.metric_if_5m_v1 "
            "WHERE org_id=%s AND device_id=%s AND interface_id=%s AND metric=%s "
            "AND bucket=%s",
            (org, device, interface, metric, bucket),
        )
        assert row is not None, "5m aggregate row missing"
        assert row[0] == 3, row
        assert abs(row[1] - 60.0) < 1e-9 and row[2] == 10.0 and row[3] == 30.0, row
        assert row[4] == 10.0 and row[5] == times[0], row
        assert row[6] == 30.0 and row[7] == times[2], row
        assert row[8] == 1000 and row[9] == 3000, row

        refresh("metric_if_1h_v1", hour, hour + timedelta(hours=1))
        row = q_one(
            cur,
            "SELECT sample_count, sum_value, min_value, max_value, first_value, "
            "first_time, last_value, last_time, first_sys_uptime, last_sys_uptime "
            "FROM public.metric_if_1h_v1 "
            "WHERE org_id=%s AND device_id=%s AND interface_id=%s AND metric=%s "
            "AND bucket=%s",
            (org, device, interface, metric, hour),
        )
        assert row is not None, "1h aggregate row missing"
        assert row[0] == 4 and abs(row[1] - 100.0) < 1e-9, row
        assert row[2] == 10.0 and row[3] == 40.0, row
        assert row[4] == 10.0 and row[5] == times[0], row
        assert row[6] == 40.0 and row[7] == times[3], row
        assert row[8] == 1000 and row[9] == 4000, row

        host_metric = f"moment_host_{UID}"
        sensor_name = f"sensor-{UID}"
        sensor_metric = f"moment_sensor_{UID}"
        for value, ts in zip(values, times):
            cur.execute(
                "INSERT INTO metric_host "
                "(time, org_id, site_id, device_id, metric, value, sys_uptime) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (ts, org, site, device, host_metric, value, int(value) * 100),
            )
            cur.execute(
                "INSERT INTO metric_sensor "
                "(time, org_id, site_id, device_id, sensor_name, metric, value) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (ts, org, site, device, sensor_name, sensor_metric, value),
            )
        for view in ("metric_host_5m_v1", "metric_sensor_5m_v1"):
            refresh(view, bucket, bucket + timedelta(minutes=15))
        row = q_one(
            cur,
            "SELECT sample_count, sum_value, min_value, max_value, first_value, "
            "first_time, last_value, last_time, first_sys_uptime, last_sys_uptime "
            "FROM public.metric_host_5m_v1 "
            "WHERE org_id=%s AND device_id=%s AND metric=%s AND bucket=%s",
            (org, device, host_metric, bucket),
        )
        assert row is not None, "host 5m aggregate row missing"
        assert row[0] == 3 and abs(row[1] - 60.0) < 1e-9, row
        assert row[2] == 10.0 and row[3] == 30.0, row
        assert row[4] == 10.0 and row[5] == times[0], row
        assert row[6] == 30.0 and row[7] == times[2], row
        assert row[8] == 1000 and row[9] == 3000, row

        row = q_one(
            cur,
            "SELECT sample_count, sum_value, min_value, max_value, first_value, "
            "first_time, last_value, last_time "
            "FROM public.metric_sensor_5m_v1 "
            "WHERE org_id=%s AND device_id=%s AND sensor_name=%s AND metric=%s "
            "AND bucket=%s",
            (org, device, sensor_name, sensor_metric, bucket),
        )
        assert row is not None, "sensor 5m aggregate row missing"
        assert row[0] == 3 and abs(row[1] - 60.0) < 1e-9, row
        assert row[2] == 10.0 and row[3] == 30.0, row
        assert row[4] == 10.0 and row[5] == times[0], row
        assert row[6] == 30.0 and row[7] == times[2], row

        for view in ("metric_host_1h_v1", "metric_sensor_1h_v1"):
            refresh(view, hour, hour + timedelta(hours=1))
        row = q_one(
            cur,
            "SELECT sample_count, sum_value, min_value, max_value, first_value, "
            "first_time, last_value, last_time, first_sys_uptime, last_sys_uptime "
            "FROM public.metric_host_1h_v1 "
            "WHERE org_id=%s AND device_id=%s AND metric=%s AND bucket=%s",
            (org, device, host_metric, hour),
        )
        assert row is not None, "host 1h aggregate row missing"
        assert row[0] == 4 and abs(row[1] - 100.0) < 1e-9, row
        assert row[2] == 10.0 and row[3] == 40.0, row
        assert row[4] == 10.0 and row[5] == times[0], row
        assert row[6] == 40.0 and row[7] == times[3], row
        assert row[8] == 1000 and row[9] == 4000, row

        row = q_one(
            cur,
            "SELECT sample_count, sum_value, min_value, max_value, first_value, "
            "first_time, last_value, last_time "
            "FROM public.metric_sensor_1h_v1 "
            "WHERE org_id=%s AND device_id=%s AND sensor_name=%s AND metric=%s "
            "AND bucket=%s",
            (org, device, sensor_name, sensor_metric, hour),
        )
        assert row is not None, "sensor 1h aggregate row missing"
        assert row[0] == 4 and abs(row[1] - 100.0) < 1e-9, row
        assert row[2] == 10.0 and row[3] == 40.0, row
        assert row[4] == 10.0 and row[5] == times[0], row
        assert row[6] == 40.0 and row[7] == times[3], row

    def t_future_chunk_acls():
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        org, site, device, interface = (uuid.uuid4() for _ in range(4))
        metric = f"chunk_{UID}"
        cur.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
            (org, f"org-{UID}-c", f"org-{UID}-c"),
        )
        cur.execute(
            "INSERT INTO sites (id, org_id, name, slug) VALUES (%s,%s,%s,%s)",
            (site, org, f"site-{UID}-c", f"site-{UID}-c"),
        )
        base = now - timedelta(days=3)
        for day in (0, 2, 4):
            ts = base - timedelta(days=day)
            cur.execute(
                "INSERT INTO metric_if "
                "(time, org_id, site_id, device_id, interface_id, ifindex_snapshot, "
                " metric, value, sys_uptime, counter_bits) "
                "VALUES (%s,%s,%s,%s,%s,1,%s,1.0,1000,32)",
                (ts, org, site, device, interface, metric),
            )
        cur.execute("SELECT public.show_chunks('public.metric_if'::regclass)")
        raw_chunks = [row[0] for row in cur.fetchall()]
        assert raw_chunks, "raw inserts produced no raw chunks"
        for chunk in raw_chunks:
            assert q_one(
                cur, "SELECT has_table_privilege(%s, %s, 'SELECT')",
                (CAGG_OWNER, chunk)
            )[0], f"{CAGG_OWNER} cannot read raw chunk {chunk}"
            for role in ("app_role", "svc_ingest", "nms_auth"):
                assert not q_one(
                    cur, "SELECT has_table_privilege(%s, %s, 'SELECT')", (role, chunk)
                )[0], f"{role} can read raw chunk {chunk}"
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not q_one(
                    cur, "SELECT has_table_privilege(%s, %s, %s)",
                    (CAGG_OWNER, chunk, privilege)
                )[0], f"{CAGG_OWNER} can {privilege} raw chunk {chunk}"
        refresh("metric_if_5m_v1", base - timedelta(days=5), base + timedelta(days=1))
        mat_schema, mat_name = materialization(cur, "metric_if_5m_v1")
        cur.execute(
            "SELECT public.show_chunks(%s::regclass)",
            (f"{mat_schema}.{mat_name}",),
        )
        chunks = [row[0] for row in cur.fetchall()]
        assert chunks, "refresh produced no aggregate chunks"
        for chunk in chunks:
            for role in ("app_role", "svc_ingest", "nms_auth"):
                assert not q_one(
                    cur, "SELECT has_table_privilege(%s, %s, 'SELECT')", (role, chunk)
                )[0], f"{role} can read future chunk {chunk}"
            assert not q_one(
                cur, "SELECT has_table_privilege('app_tenant_owner', %s, 'SELECT')",
                (chunk,)
            )[0], f"app_tenant_owner can read future chunk {chunk}"
            assert q_one(
                cur, "SELECT has_table_privilege(%s, %s, 'SELECT')", (CAGG_OWNER, chunk)
            )[0], f"{CAGG_OWNER} cannot read future chunk {chunk}"
            assert q_one(
                cur, "SELECT pg_get_userbyid(relowner) FROM pg_class "
                "WHERE oid=%s::regclass", (chunk,)
            )[0] == CAGG_OWNER, f"future chunk {chunk} has wrong owner"
        refresh("metric_if_5m_v1", base - timedelta(days=5), base + timedelta(days=1))
        cur.execute(f"SET ROLE {CAGG_OWNER}")
        try:
            assert q_one(
                cur, "SELECT count(*) FROM public.metric_if_5m_v1"
            )[0] >= 0
        finally:
            cur.execute("RESET ROLE")

    def t_tenant_isolation():
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        bucket = now - timedelta(hours=5)
        bucket = bucket.replace(minute=bucket.minute - bucket.minute % 5)
        org_a, org_b, site_a, site_b = (uuid.uuid4() for _ in range(4))
        device_a, device_b, if_a, if_b = (uuid.uuid4() for _ in range(4))
        metric = f"tenant_{UID}"
        host_metric = f"tenant_host_{UID}"
        sensor_name = f"tenant_sensor_{UID}"
        sensor_metric = f"tenant_sensor_metric_{UID}"
        key_id = f"ak-{org_a}"
        for org, site, name in ((org_a, site_a, "a"), (org_b, site_b, "b")):
            cur.execute(
                "INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
                (org, f"org-{UID}-{name}", f"org-{UID}-{name}"),
            )
            cur.execute(
                "INSERT INTO sites (id, org_id, name, slug) VALUES (%s,%s,%s,%s)",
                (site, org, f"site-{UID}-{name}", f"site-{UID}-{name}"),
            )
        cur.execute(
            "INSERT INTO app_crypto.signing_keys (key_id, org_id, secret) "
            "VALUES (%s,%s,%s) ON CONFLICT (key_id) DO UPDATE SET secret=EXCLUDED.secret, "
            "status='active', revoked_at=NULL",
            (key_id, org_a, TEST_KEY),
        )
        for org, site, device, interface in (
            (org_a, site_a, device_a, if_a), (org_b, site_b, device_a, if_a)
        ):
            cur.execute(
                "INSERT INTO metric_if "
                "(time, org_id, site_id, device_id, interface_id, ifindex_snapshot, "
                " metric, value, sys_uptime, counter_bits) "
                "VALUES (%s,%s,%s,%s,%s,1,%s,1.0,1000,32)",
                (bucket + timedelta(minutes=1), org, site, device, interface, metric),
            )
            cur.execute(
                "INSERT INTO metric_host "
                "(time, org_id, site_id, device_id, metric, value, sys_uptime) "
                "VALUES (%s,%s,%s,%s,%s,1.0,1000)",
                (bucket + timedelta(minutes=1), org, site, device, host_metric),
            )
            cur.execute(
                "INSERT INTO metric_sensor "
                "(time, org_id, site_id, device_id, sensor_name, metric, value) "
                "VALUES (%s,%s,%s,%s,%s,%s,1.0)",
                (bucket + timedelta(minutes=1), org, site, device, sensor_name,
                 sensor_metric),
            )
        cur.execute(f"SET ROLE {CAGG_OWNER}")
        try:
            for raw, column, value in (
                ("metric_if", "metric", metric),
                ("metric_host", "metric", host_metric),
                ("metric_sensor", "metric", sensor_metric),
            ):
                assert q_one(
                    cur,
                    f"SELECT count(DISTINCT org_id) FROM public.{raw} "
                    f"WHERE {column}=%s",
                    (value,),
                )[0] == 2, f"{CAGG_OWNER} cannot see both tenants in {raw}"
        finally:
            cur.execute("RESET ROLE")
        hour = bucket.replace(minute=0)
        for view in ("metric_if_5m_v1", "metric_host_5m_v1", "metric_sensor_5m_v1"):
            refresh(view, bucket, bucket + timedelta(minutes=5))
        for view in ("metric_if_1h_v1", "metric_host_1h_v1", "metric_sensor_1h_v1"):
            refresh(view, hour, hour + timedelta(hours=1))
        specs = (
            ("metric_if_5m_query",
             (device_a, if_a, metric, bucket, bucket + timedelta(minutes=5))),
            ("metric_if_1h_query",
             (device_a, if_a, metric, hour, hour + timedelta(hours=1))),
            ("metric_host_5m_query",
             (device_a, host_metric, bucket, bucket + timedelta(minutes=5))),
            ("metric_host_1h_query",
             (device_a, host_metric, hour, hour + timedelta(hours=1))),
            ("metric_sensor_5m_query",
             (device_a, sensor_name, sensor_metric, bucket,
              bucket + timedelta(minutes=5))),
            ("metric_sensor_1h_query",
             (device_a, sensor_name, sensor_metric, hour,
              hour + timedelta(hours=1))),
        )

        def query(fn, args, role_url, with_context, tamper=False):
            with psycopg.connect(role_url, autocommit=False) as conn:
                with conn.cursor() as c:
                    pid = q_one(c, "SELECT pg_backend_pid()")[0]
                    if with_context:
                        window = int(time.time() // WINDOW_SECONDS)
                        sig = hmac.new(
                            TEST_KEY,
                            canonical(key_id, str(org_a), None, window, pid),
                            hashlib.sha256,
                        ).hexdigest()
                        if tamper:
                            sig = "0" * 64
                        c.execute(
                            "SELECT app_tenant.set_tenant(%s,%s,%s,%s,%s)",
                            (key_id, org_a, None, window, sig),
                        )
                        assert c.fetchone()[0] is (not tamper)
                    placeholders = ",".join(["%s"] * len(args))
                    c.execute(
                        f"SELECT count(*) FROM app_tenant.{fn}({placeholders})",
                        args,
                    )
                    result = c.fetchone()[0]
                conn.rollback()
                return result

        for fn, args in specs:
            assert query(fn, args, api_url(), True) == 1, f"{fn} did not see own row"
            assert query(fn, args, api_url(), False) == 0, f"{fn} no-context leak"
            assert query(fn, args, api_url(), True, tamper=True) == 0, \
                f"{fn} tampered-context leak"

        cur.execute("SET ROLE app_role")
        try:
            try:
                cur.execute("SELECT count(*) FROM public.metric_if_5m_v1")
            except pgerr.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("app_role read the aggregate directly")
        finally:
            cur.execute("RESET ROLE")

    def t_direct_login_blocked():
        try:
            conn = psycopg.connect(cagg_owner_url(), connect_timeout=5)
        except psycopg.OperationalError:
            return
        conn.close()
        raise AssertionError("app_tenant_cagg_owner accepted a direct login")

    for name, fn in (
        ("six aggregate views", t_views_exist),
        ("approved aggregate columns", t_expected_columns),
        ("RLS restored on raw hypertables", t_rls_restored),
        ("aggregates are materialized_only", t_materialized_only),
        ("no default internal tenant grants", t_no_default_internal_grants),
        ("no direct tenant aggregate grants", t_no_tenant_grants),
        ("dedicated aggregate-owner role", t_cagg_owner_role),
        ("app_tenant_owner can read aggregate views", t_owner_access),
        ("direct aggregate-owner login blocked", t_direct_login_blocked),
        ("tenant functions hardened", t_tenant_functions),
        ("retention jobs", t_retention_jobs),
        ("checkpoint table atomicity", t_checkpoint_table),
        ("aggregate moments and hierarchy", t_moments_and_hierarchy),
        ("future chunk ACLs", t_future_chunk_acls),
        ("tenant isolation", t_tenant_isolation),
    ):
        check(name, fn)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
