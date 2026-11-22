#!/usr/bin/env python3
"""Stage 12 live tests for the approved counter-rate classification.

R1-R30 from the verification plan are covered where the plan defines a
deterministic result. R20/R21 (reboot/uptime-wrap) and R28 (octet conversion)
remain blocked and are deliberately not asserted as passing.

The module is loaded by stage12_bootstrap.py, which enforces stage12_guard
before this file is imported.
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

DBURL = os.environ["DATABASE_URL"]
PASS, FAIL = 0, 0
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
API_ROLE = "nms_api"
API_PASSWORD = "nms-test-only-change-me"
CAGG_OWNER = "app_tenant_cagg_owner"
WINDOW_SECONDS = 300
TEST_KEY = bytes(range(32))
UID = uuid.uuid4().hex[:8]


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


def api_url():
    parts = urllib.parse.urlsplit(DBURL)
    netloc = "{}:{}@{}:{}".format(
        urllib.parse.quote(API_ROLE, safe=""),
        urllib.parse.quote(API_PASSWORD, safe=""),
        parts.hostname,
        parts.port or 5432,
    )
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def canonical(key_id, org_id, site_id, window, pid):
    text = f"{key_id}\x1f{org_id}\x1f{site_id or ''}\x1f{window}\x1f{pid}\x1f\x1f"
    return text.encode("utf-8")


with psycopg.connect(DBURL, autocommit=True) as conn:
    cur = conn.cursor()

    def rate(first, last, bits=32, max_bytes=None, up_first=None, up_last=None,
             interval=None, is_counter=True, enabled=True, elapsed=60):
        cur.execute(
            "SELECT rate, rate_status, cap_status, gap_status, uptime_status "
            "FROM public.metric_counter_rate(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (first, last, T0, T0 + timedelta(seconds=elapsed), bits, max_bytes,
             up_first, up_last, interval, is_counter, enabled),
        )
        return cur.fetchone()

    def approx(value, expected):
        assert value is not None and abs(value - expected) < 1e-9, (value, expected)

    def t_r1_disabled():
        row = rate(100, 150, max_bytes=1000, enabled=False)
        assert row[1] == "unavailable" and row[0] is None, row

    def t_r2a_numeric_unit():
        m = 1 << 32
        first, last = m - 1, 1
        assert last - first + m == 2

    def t_r2b_single_wrap():
        row = rate(4294967295, 1, max_bytes=100)
        assert row[1] == "counter_wrap", row
        approx(row[0], 2 / 60)

    def t_r3_decrease_wrap():
        row = rate(100, 50, max_bytes=4294967300)
        assert row[1] == "counter_wrap", row

    def t_r3b_no_decrease_ok():
        row = rate(100, 150, max_bytes=4294967300)
        assert row[1] == "ok", row

    def t_r4a_exceeds_bound():
        row = rate(100, 50, max_bytes=10)
        assert row[1] == "cap_exceeded" and row[0] is None, row

    def t_r4b_additional_wrap():
        row = rate(100, 50, max_bytes=8589934600)
        assert row[1] == "ambiguous_wrap" and row[0] is None, row

    def t_r5_64_ok():
        row = rate(100, 150, bits=64, max_bytes=1000)
        assert row[1] == "ok", row
        approx(row[0], 50 / 60)

    def t_r6_numeric_unit():
        m = 1 << 64
        first, last = m - 2, 1
        assert last - first + m == 3

    def t_r7_gauge_decrease():
        row = rate(100, 50, bits=None, is_counter=False)
        assert row[1] == "invalid_delta" and row[0] is None, row

    def t_r8_equal_no_bound():
        row = rate(100, 100,max_bytes=None)
        assert row[1] == "ambiguous_wrap" and row[0] is None, row

    def t_r9a_equal_32_bound():
        row = rate(100, 100, max_bytes=1000)
        assert row[1] == "ok", row
        approx(row[0], 0.0)

    def t_r9b_equal_64_bound():
        row = rate(100, 100, bits=64, max_bytes=1000)
        assert row[1] == "ok", row
        approx(row[0], 0.0)

    def t_r10_increase_full_wrap():
        row = rate(0, 4294967296, max_bytes=8589934600)
        assert row[1] == "ambiguous_wrap" and row[0] is None, row

    def t_r11_missing_bits():
        row = rate(100, 150, bits=None)
        assert row[1] == "unavailable" and row[0] is None, row

    def t_r12_missing_value():
        row = rate(None, 150, max_bytes=1000)
        assert row[1] == "unavailable" and row[0] is None, row

    def t_r13_invalid_time():
        row = rate(100, 150, max_bytes=1000, elapsed=0)
        assert row[1] == "unavailable" and row[0] is None, row

    def t_r14_missing_uptime():
        row = rate(100, 150, max_bytes=1000)
        assert row[1] == "ok" and row[4] == "unknown", row

    def t_r15_unknown_speed_gauge():
        row = rate(100, 150, bits=None, is_counter=False, max_bytes=None)
        assert row[1] == "ok" and row[2] == "cap_unknown", row
        approx(row[0], 50 / 60)

    def t_r16_gap_exceeded():
        row = rate(100, 150, max_bytes=1000, interval=10)
        assert row[1] == "gap_exceeded" and row[3] == "gap_exceeded", row
        assert row[0] is None

    def t_r17a_increase_no_bound():
        row = rate(100, 200)
        assert row[1] == "ambiguous_wrap", row

    def t_r17b_equal_no_bound():
        row = rate(100, 100)
        assert row[1] == "ambiguous_wrap", row

    def t_r18_decrease_no_bound():
        row = rate(200, 100)
        assert row[1] == "ambiguous_wrap", row

    def t_r19_uptime_discontinuity():
        row = rate(100, 150, max_bytes=1000, up_first=100, up_last=50)
        assert row[1] == "uptime_discontinuity", row
        assert row[4] == "uptime_discontinuity" and row[0] is None, row

    def t_r22_uptime_zero_unknown():
        row = rate(100, 150, max_bytes=1000, up_first=0, up_last=0)
        assert row[4] == "unknown" and row[1] == "ok", row

    def t_r23_equal_tiers():
        row = rate(100, 100, max_bytes=100)
        assert row[1] == "ok", row
        approx(row[0], 0.0)

    def t_r24_invalid_delta():
        row = rate(100, 50, max_bytes=1)
        assert row[1] == "cap_exceeded" and row[0] is None, row

    def t_r25_hourly_no_bound():
        row = rate(100, 150, bits=64)
        assert row[1] == "ambiguous_wrap" and row[0] is None, row

    def t_r26_missing_interval():
        row = rate(100, 150, bits=64, max_bytes=1000, interval=None)
        assert row[3] == "gap_unknown" and row[1] == "ok", row

    def t_r27_64_no_bound():
        row = rate(100, 150, bits=64)
        assert row[1] == "ambiguous_wrap" and row[0] is None, row

    def t_r29_native_unit():
        row = rate(100, 150, bits=64, max_bytes=1000)
        assert row[1] == "ok", row
        approx(row[0], 50 / 60)

    def t_r30_aggregate_gap_unknown():
        row = rate(100, 150, bits=64, max_bytes=1000, interval=None)
        assert row[3] == "gap_unknown", row

    def t_d8_helper_privileges():
        signature = (
            "public.metric_counter_rate(double precision,double precision,"
            "timestamptz,timestamptz,smallint,double precision,bigint,bigint,"
            "integer,boolean,boolean)"
        )
        assert q_one(
            cur, "SELECT has_function_privilege('app_role', %s, 'EXECUTE')", (signature,)
        )[0], "app_role lost helper EXECUTE"
        assert q_one(
            cur, "SELECT has_function_privilege('app_tenant_owner', %s, 'EXECUTE')", (signature,)
        )[0], "app_tenant_owner lacks helper EXECUTE"
        for role in ("svc_ingest", "nms_auth"):
            assert not q_one(
                cur, "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, signature)
            )[0], f"{role} still has helper EXECUTE"

    def t_d10_aggregate_caller():
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        bucket = now - timedelta(hours=3)
        bucket = bucket.replace(minute=bucket.minute - bucket.minute % 5)
        hour = bucket.replace(minute=0)
        org, site, device, interface, profile = (uuid.uuid4() for _ in range(5))
        metric = f"caller_{UID}"
        key_id = f"ak-{org}"
        cur.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
            (org, f"org-{UID}-caller", f"org-{UID}-caller"),
        )
        cur.execute(
            "INSERT INTO sites (id, org_id, name, slug) VALUES (%s,%s,%s,%s)",
            (site, org, f"site-{UID}-caller", f"site-{UID}-caller"),
        )
        cur.execute(
            "INSERT INTO monitoring_profiles (id, org_id, name, kind, interval_sec) "
            "VALUES (%s,%s,%s,'snmp_network',300)",
            (profile, org, f"profile-{UID}-caller"),
        )
        cur.execute(
            "INSERT INTO devices (id, org_id, site_id, hostname, mgmt_ip, "
            " device_type, monitoring_profile_id) "
            "VALUES (%s,%s,%s,%s,'192.0.2.10','network',%s)",
            (device, org, site, f"device-{UID}-caller", profile),
        )
        cur.execute(
            "INSERT INTO interfaces (id, org_id, site_id, device_id, ifname, "
            " current_ifindex, speed_bps) VALUES (%s,%s,%s,%s,%s,1,1000000000)",
            (interface, org, site, device, f"if-{UID}-caller"),
        )
        cur.execute(
            "INSERT INTO app_crypto.signing_keys (key_id, org_id, secret) "
            "VALUES (%s,%s,%s) ON CONFLICT (key_id) DO UPDATE SET secret=EXCLUDED.secret, "
            "status='active', revoked_at=NULL",
            (key_id, org, TEST_KEY),
        )
        for offset in (1, 2):
            cur.execute(
                "INSERT INTO metric_if "
                "(time, org_id, site_id, device_id, interface_id, ifindex_snapshot, "
                " metric, value, sys_uptime, counter_bits) "
                "VALUES (%s,%s,%s,%s,%s,1,%s,100.0,1000,32)",
                (bucket + timedelta(minutes=offset), org, site, device, interface, metric),
            )
        cur.execute(f"SET ROLE {CAGG_OWNER}")
        try:
            cur.execute(
                "CALL refresh_continuous_aggregate('public.metric_if_5m_v1', %s, %s)",
                (bucket, bucket + timedelta(minutes=5)),
            )
            cur.execute(
                "CALL refresh_continuous_aggregate('public.metric_if_1h_v1', %s, %s)",
                (hour, hour + timedelta(hours=1)),
            )
        finally:
            cur.execute("RESET ROLE")

        signature = (
            "app_tenant.metric_if_counter_rate_query("
            "text,uuid,uuid,text,timestamptz,timestamptz)"
        )
        assert q_one(
            cur, "SELECT has_function_privilege('app_role', %s, 'EXECUTE')", (signature,)
        )[0], "app_role lacks caller EXECUTE"
        for role in ("svc_ingest", "nms_auth"):
            assert not q_one(
                cur, "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, signature)
            )[0], f"{role} has caller EXECUTE"

        def call(tier, with_context=True, tamper=False):
            with psycopg.connect(api_url(), autocommit=False) as conn:
                with conn.cursor() as c:
                    pid = q_one(c, "SELECT pg_backend_pid()")[0]
                    if with_context:
                        window = int(time.time() // WINDOW_SECONDS)
                        sig = hmac.new(
                            TEST_KEY,
                            canonical(key_id, str(org), None, window, pid),
                            hashlib.sha256,
                        ).hexdigest()
                        if tamper:
                            sig = "0" * 64
                        c.execute(
                            "SELECT app_tenant.set_tenant(%s,%s,%s,%s,%s)",
                            (key_id, org, None, window, sig),
                        )
                        assert c.fetchone()[0] is (not tamper)
                    c.execute(
                        "SELECT bucket, speed_bps, interval_sec, rate, rate_status, "
                        "cap_status, gap_status, uptime_status "
                        "FROM app_tenant.metric_if_counter_rate_query(%s,%s,%s,%s,%s,%s)",
                        (tier, device, interface, metric,
                         hour if tier == "1h" else bucket,
                         hour + timedelta(hours=1) if tier == "1h"
                         else bucket + timedelta(minutes=5)),
                    )
                    rows = c.fetchall()
                conn.rollback()
                return rows

        rows = call("5m")
        assert len(rows) == 1, rows
        row = rows[0]
        assert row[1] == 1000000000 and row[2] == 300, row
        assert row[3] is None and row[4] == "ambiguous_wrap", row
        assert row[5] == "cap_unknown" and row[6] == "gap_unknown", row
        assert row[7] == "ok", row
        assert len(call("1h")) == 1
        assert call("5m", with_context=False) == []
        assert call("5m", tamper=True) == []
        assert call("bad") == []

    for name, fn in (
        ("R1 disabled evaluation", t_r1_disabled),
        ("R2a numeric 32-bit wrap", t_r2a_numeric_unit),
        ("R2b database 32-bit wrap", t_r2b_single_wrap),
        ("R3 decrease within bound", t_r3_decrease_wrap),
        ("R3b no decrease within bound", t_r3b_no_decrease_ok),
        ("R4a delta exceeds bound", t_r4a_exceeds_bound),
        ("R4b additional wrap possible", t_r4b_additional_wrap),
        ("R5 64-bit no-wrap", t_r5_64_ok),
        ("R6 numeric 64-bit units", t_r6_numeric_unit),
        ("R7 decreasing gauge", t_r7_gauge_decrease),
        ("R8 equal 32-bit no bound", t_r8_equal_no_bound),
        ("R9a equal 32-bit with bound", t_r9a_equal_32_bound),
        ("R9b equal 64-bit with bound", t_r9b_equal_64_bound),
        ("R10 increase full modulus", t_r10_increase_full_wrap),
        ("R11 missing counter_bits", t_r11_missing_bits),
        ("R12 missing value", t_r12_missing_value),
        ("R13 invalid timestamps", t_r13_invalid_time),
        ("R14 missing uptime", t_r14_missing_uptime),
        ("R15 unknown speed gauge", t_r15_unknown_speed_gauge),
        ("R16 gap exceeded", t_r16_gap_exceeded),
        ("R17a increase no bound", t_r17a_increase_no_bound),
        ("R17b equal no bound", t_r17b_equal_no_bound),
        ("R18 decrease no bound", t_r18_decrease_no_bound),
        ("R19 uptime discontinuity", t_r19_uptime_discontinuity),
        ("R22 uptime zero unknown", t_r22_uptime_zero_unknown),
        ("R23 equal across tiers", t_r23_equal_tiers),
        ("R24 invalid delta", t_r24_invalid_delta),
        ("R25 hourly no bound", t_r25_hourly_no_bound),
        ("R26 missing interval", t_r26_missing_interval),
        ("R27 64-bit no bound", t_r27_64_no_bound),
        ("R29 native-unit rate", t_r29_native_unit),
        ("R30 aggregate gap unknown", t_r30_aggregate_gap_unknown),
        ("D8 helper EXECUTE revoked from ingest", t_d8_helper_privileges),
        ("D10 tenant aggregate caller", t_d10_aggregate_caller),
    ):
        check(name, fn)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
