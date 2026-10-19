#!/usr/bin/env python3
"""Automated tests for migration 07_events_alerts. Safe practices only:
- DATABASE_URL from env, never committed.
- All value interpolation via psycopg %s params (no f-string SQL).
- Disposable test DB only.
- Implements the locked decisions: G5 executable semantics (3rd failure fails,
  "4th fail" wording is an erratum), Gate-2 bare alert_events join, Gate-3
  terminal status='failed' with dlq_entries deferred to stage 10, corrected A1
  (ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED).
"""
import os
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg import errors as pgerr
from psycopg import sql

DBURL = os.environ.get("DATABASE_URL")
if not DBURL:
    print("DATABASE_URL must be set", file=sys.stderr)
    sys.exit(2)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stage11_guard import enforce as _stage11_enforce  # noqa: E402
from tenant_harness import API_ROLE, admin_cursor, provision_org, tenant_cursor  # noqa: E402

_stage11_enforce()

PASS, FAIL = 0, 0


def check(name, fn):
    global PASS, FAIL
    try:
        fn()
    except AssertionError as e:
        FAIL += 1
        print(f"FAIL: {name}: {e}")
    except Exception as e:  # noqa: BLE001 - report as failure with type
        FAIL += 1
        print(f"FAIL: {name}: {type(e).__name__}: {e}")
    else:
        PASS += 1
        print(f"OK: {name}")


def q_one(cur, query, params=()):
    cur.execute(query, params)
    return cur.fetchone()


UID = uuid.uuid4().hex[:8]
TABLES_07 = ("events", "alert_rules", "alerts", "alert_events", "alert_transitions",
             "alert_acks", "notification_channels", "notification_outbox",
             "maintenance_windows")

FAIL_SQL = (
    "UPDATE notification_outbox SET "
    "status=CASE WHEN attempts+1>=3 THEN 'failed' ELSE 'queued' END, "
    "attempts=attempts+1, last_error=%s, "
    "next_retry_at=CASE WHEN attempts+1>=3 THEN NULL ELSE "
    "now()+make_interval(mins => LEAST(1440, power(2, attempts+1)::int)) END "
    "WHERE id=%s"
)
RECOVER_SQL = "SELECT notification_outbox_recover()"
SWEEP_SQL = ("UPDATE alert_acks SET revoked_at=now() "
             "WHERE revoked_at IS NULL AND expires_at <= now()")
EFFECTIVE_SQL = ("SELECT count(*) FROM alert_acks WHERE alert_id=%s "
                 "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())")

with psycopg.connect(DBURL, autocommit=True) as admin:
    # A. critical objects ------------------------------------------------
    def t_tables():
        cur = admin.cursor()
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN "
            "('events','alert_rules','alerts','alert_events','alert_transitions',"
            "'alert_acks','notification_channels','notification_outbox','maintenance_windows')"
        )
        got = {r[0] for r in cur.fetchall()}
        assert len(got) == 9, f"missing tables: {got}"

    def t_version():
        row = q_one(admin.cursor(), "SELECT count(*) FROM schema_migrations WHERE version_num = '07_events_alerts'")
        assert row[0] == 1, "07_events_alerts not recorded"

    def t_triggers_fn():
        cur = admin.cursor()
        for tg in ("trg_events_fill_dedup", "trg_events_tenant_match", "trg_alert_rules_site_org",
                   "trg_alerts_same_org", "trg_notification_channels_same_org"):
            n = q_one(cur, "SELECT count(*) FROM pg_trigger WHERE tgname=%s AND NOT tgisinternal", (tg,))[0]
            assert n == 1, f"{tg} missing"
        n = q_one(cur, "SELECT count(*) FROM pg_proc WHERE proname='notification_outbox_recover'")[0]
        assert n == 1, "notification_outbox_recover() missing"

    def t_a1_deferrable():
        row = q_one(admin.cursor(), "SELECT condeferrable, condeferred, confdeltype FROM pg_constraint "
                                    "WHERE conname='notification_outbox_transition_fk'")
        assert row is not None, "A1 FK missing"
        assert row[0] is True and row[1] is True and row[2] == 'a', f"must be NO ACTION deferred, got {row}"

    def t_channel_uniques():
        cur = admin.cursor()
        g = q_one(cur, "SELECT pg_get_expr(i.indpred, i.indrelid) FROM pg_index i JOIN pg_class c "
                       "ON c.oid=i.indexrelid WHERE c.relname='notification_channels_global_uniq'")[0]
        s = q_one(cur, "SELECT pg_get_expr(i.indpred, i.indrelid) FROM pg_index i JOIN pg_class c "
                       "ON c.oid=i.indexrelid WHERE c.relname='notification_channels_site_uniq'")[0]
        assert g == '(site_id IS NULL)', g
        assert s == '(site_id IS NOT NULL)', s

    check("07 tables exist", t_tables)
    check("07 version recorded", t_version)
    check("triggers + recover fn exist", t_triggers_fn)
    check("A1 FK is NO ACTION deferrable/deferred", t_a1_deferrable)
    check("channel partial uniques + predicates", t_channel_uniques)

    # Seed orgs/sites/devices -------------------------------------------
    org_id = uuid.uuid4()
    org2_id = uuid.uuid4()
    with admin.cursor() as cur:
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org_id), f"e07-org-{UID}", f"e07-org-{UID}"))
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org2_id), f"e07-org2-{UID}", f"e07-org2-{UID}"))
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org_id), f"e07-site-{UID}", f"e07-site-{UID}"))
        site_id = cur.fetchone()[0]
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org2_id), f"e07-site2-{UID}", f"e07-site2-{UID}"))
        site2_id = cur.fetchone()[0]
        cur.execute("INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                    "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
                    (str(org_id), str(site_id), f"e07-dev-{UID}", "10.96.0.1"))
        dev_id = cur.fetchone()[0]
        cur.execute("INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                    "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
                    (str(org2_id), str(site2_id), f"e07-dev2-{UID}", "10.96.0.2"))
        dev2_id = cur.fetchone()[0]
        # Credential + channel fixtures (secrets written as owner, never read back).
        cur.execute("INSERT INTO credentials (org_id, site_id, name, cred_type, dek_wrapped, secret_ciphertext) "
                    "VALUES (%s,%s,%s,'snmpv2c', decode(%s,'hex'), decode(%s,'hex')) RETURNING id",
                    (str(org_id), str(site_id), f"e07-cred-{UID}", "00" * 32, "33" * 32))
        cred_id = cur.fetchone()[0]
        cur.execute("INSERT INTO credentials (org_id, site_id, name, cred_type, dek_wrapped, secret_ciphertext) "
                    "VALUES (%s,%s,%s,'snmpv2c', decode(%s,'hex'), decode(%s,'hex')) RETURNING id",
                    (str(org2_id), str(site2_id), f"e07-cred2-{UID}", "00" * 32, "44" * 32))
        cred2_id = cur.fetchone()[0]

    def new_event(suffix, org=None, site=None, dev="default", minute="2026-01-01 10:00:30+00", key=None):
        org = org or org_id
        site = site or site_id
        dev = dev_id if dev == "default" else dev
        key = key or f"e07k-{UID}"
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO events (org_id, site_id, device_id, source, severity, dedup_key, "
                         "first_seen_at, last_seen_at, dedup_minute, message) "
                         "VALUES (%s,%s,%s,'poller','major',%s,%s,%s,%s,%s) RETURNING id",
                         (str(org), str(site), str(dev) if dev else None, f"{key}-{suffix}",
                          minute, minute, minute, f"msg-{UID}-{suffix}"))[0]

    def new_rule(suffix, org=None, site="default"):
        org = org or org_id
        site = site_id if site == "default" else site
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO alert_rules (org_id, site_id, name, severity, condition) "
                         "VALUES (%s,%s,%s,'major',%s) RETURNING id",
                         (str(org), str(site) if site else None, f"rule-{UID}-{suffix}",
                          '{"op": "gt", "metric": "cpu.util", "threshold": 90}'))[0]

    rule_id = new_rule("main")

    def new_alert(suffix, org=None, site=None, dev="default", rule="default", event=None):
        org = org or org_id
        site = site or site_id
        dev = dev_id if dev == "default" else dev
        rule = rule_id if rule == "default" else rule
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO alerts (org_id, site_id, device_id, rule_id, current_event, status, severity) "
                         "VALUES (%s,%s,%s,%s,%s,'firing','major') RETURNING id",
                         (str(org), str(site), str(dev) if dev else None,
                          str(rule) if rule else None, str(event) if event else None))[0]

    def new_transition(alert, seq, fr=None, to="firing"):
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO alert_transitions (org_id, site_id, alert_id, seq, from_status, to_status) "
                         "SELECT org_id, site_id, id, %s, %s, %s FROM alerts WHERE id=%s RETURNING id",
                         (seq, fr, to, str(alert)))[0]

    def new_channel(suffix, org=None, site="default", cred="default"):
        org = org or org_id
        site = site_id if site == "default" else site
        cred = cred_id if cred == "default" else cred
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO notification_channels (org_id, site_id, credential_id, name, kind, config) "
                         "VALUES (%s,%s,%s,%s,'email',%s) RETURNING id",
                         (str(org), str(site) if site else None, str(cred) if cred else None,
                          f"chan-{UID}-{suffix}", '{"to": ["ops@example.com"]}'))[0]

    chan_id = new_channel("main")
    ev_main = new_event("main")
    alert_id = new_alert("main", event=ev_main)
    new_transition(alert_id, 1)

    def new_outbox(alert, channel, seq, key_suffix):
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO notification_outbox (org_id, site_id, alert_id, channel_id, "
                         "transition_seq, idempotency_key, payload) "
                         "SELECT org_id, site_id, id, %s, %s, %s, %s FROM alerts WHERE id=%s RETURNING id",
                         (str(channel), seq, f"mid-{UID}-{key_suffix}",
                          '{"subject": "down"}', str(alert)))[0]

    ob_main = new_outbox(alert_id, chan_id, 1, "main")

    # B. events dedup ---------------------------------------------------
    def t_dedup_conflict():
        new_event("dd", key=f"ddk-{UID}")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO events (org_id, site_id, device_id, source, severity, dedup_key, "
                    "first_seen_at, last_seen_at, dedup_minute, message) "
                    "VALUES (%s,%s,%s,'poller','major',%s,%s,%s,%s,'x')",
                    (str(org_id), str(site_id), str(dev_id), f"ddk-{UID}-dd",
                     "2026-01-01 10:00:30+00", "2026-01-01 10:00:30+00", "2026-01-01 10:00:00+00"))
            except pgerr.UniqueViolation:
                pass
            else:
                raise AssertionError("same-minute duplicate accepted")

    def t_dedup_adjacent_minute():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO events (org_id, site_id, device_id, source, severity, dedup_key, "
                "first_seen_at, last_seen_at, dedup_minute, message) "
                "VALUES (%s,%s,%s,'poller','major',%s,%s,%s,%s,'x')",
                (str(org_id), str(site_id), str(dev_id), f"ddk-{UID}-dd",
                 "2026-01-01 10:01:10+00", "2026-01-01 10:01:10+00", "2026-01-01 10:01:00+00"))

    def t_dedup_trigger_overwrites():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            got = q_one(cur,
                        "INSERT INTO events (org_id, site_id, source, severity, dedup_key, "
                        "first_seen_at, last_seen_at, dedup_minute, message) "
                        "VALUES (%s,%s,'listener','minor',%s,%s,%s,%s,'x') RETURNING dedup_minute",
                        (str(org_id), str(site_id), f"trig-{UID}",
                         "2026-02-02 12:34:56+00", "2026-02-02 12:34:56+00", "1999-01-01 00:00:00+00"))[0]
            assert got == datetime(2026, 2, 2, 12, 34, tzinfo=timezone.utc), \
                f"trigger did not recompute: {got!r}"

    def t_event_checks():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for bad_sql, params, exc, label in [
                ("INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                 "last_seen_at, dedup_minute, message) VALUES (%s,%s,'poller','major',%s,%s,%s,%s,'x')",
                 (str(org_id), str(site_id), f"ck-{UID}", "2026-01-01 10:05:00+00",
                  "2026-01-01 10:04:00+00", "2026-01-01 10:05:00+00"), pgerr.CheckViolation, "last<first"),
                ("INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                 "last_seen_at, dedup_minute, message, count) VALUES (%s,%s,'poller','major',%s,%s,%s,%s,'x',0)",
                 (str(org_id), str(site_id), f"ck0-{UID}", "2026-01-01 10:05:00+00",
                  "2026-01-01 10:05:00+00", "2026-01-01 10:05:00+00"), pgerr.CheckViolation, "count<1"),
                ("INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                 "last_seen_at, dedup_minute, message) VALUES (%s,%s,'bogus','major',%s,%s,%s,%s,'x')",
                 (str(org_id), str(site_id), f"cks-{UID}", "2026-01-01 10:05:00+00",
                  "2026-01-01 10:05:00+00", "2026-01-01 10:05:00+00"), pgerr.CheckViolation, "bad source"),
                ("INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                 "last_seen_at, dedup_minute, message) VALUES (%s,%s,'poller','bogus',%s,%s,%s,%s,'x')",
                 (str(org_id), str(site_id), f"ckv-{UID}", "2026-01-01 10:05:00+00",
                  "2026-01-01 10:05:00+00", "2026-01-01 10:05:00+00"), pgerr.CheckViolation, "bad severity"),
            ]:
                try:
                    cur.execute(bad_sql, params)
                except exc:
                    pass
                else:
                    raise AssertionError(f"{label} accepted")
            cur.execute(
                "INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                "last_seen_at, dedup_minute, message) "
                "VALUES (%s,%s,'discovery','info',%s,%s,%s,%s,'x')",
                (str(org_id), str(site_id), f"nulldev-{UID}", "2026-01-01 11:00:00+00",
                 "2026-01-01 11:00:00+00", "2026-01-01 11:00:00+00"))

    def t_dedup_upsert_pattern():
        # Canonical fire-path upsert: conflict bumps count/last_seen, never duplicates.
        key = f"up-{UID}"
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                "last_seen_at, dedup_minute, message) VALUES (%s,%s,'poller','warning',%s,%s,%s,%s,'m') "
                "ON CONFLICT (org_id, site_id, dedup_key, dedup_minute) DO UPDATE SET "
                "count = events.count + 1, last_seen_at = excluded.last_seen_at",
                (str(org_id), str(site_id), key, "2026-03-03 09:00:10+00",
                 "2026-03-03 09:00:10+00", "2026-03-03 09:00:00+00"))
            cur.execute(
                "INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                "last_seen_at, dedup_minute, message) VALUES (%s,%s,'poller','warning',%s,%s,%s,%s,'m') "
                "ON CONFLICT (org_id, site_id, dedup_key, dedup_minute) DO UPDATE SET "
                "count = events.count + 1, last_seen_at = excluded.last_seen_at",
                (str(org_id), str(site_id), key, "2026-03-03 09:00:10+00",
                 "2026-03-03 09:00:40+00", "2026-03-03 09:00:00+00"))
            row = q_one(cur, "SELECT count, last_seen_at FROM events WHERE dedup_key=%s", (key,))
            assert row[0] == 2, f"count={row[0]}"
            assert row[1] == datetime(2026, 3, 3, 9, 0, 40, tzinfo=timezone.utc), row[1]

    # C. events tenancy --------------------------------------------------
    def t_cross_org_device_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO events (org_id, site_id, device_id, source, severity, dedup_key, "
                    "first_seen_at, last_seen_at, dedup_minute, message) "
                    "VALUES (%s,%s,%s,'poller','critical',%s,%s,%s,%s,'x')",
                    (str(org_id), str(site_id), str(dev2_id), f"xo-{UID}",
                     "2026-01-01 12:00:00+00", "2026-01-01 12:00:00+00", "2026-01-01 12:00:00+00"))
            except pgerr.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org device accepted")

    def t_device_delete_nulls():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            d = q_one(cur, "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                           "VALUES (%s,%s,%s,'10.96.9.9'::inet,'network') RETURNING id",
                      (str(org_id), str(site_id), f"gone-{UID}"))[0]
            e = q_one(cur, "INSERT INTO events (org_id, site_id, device_id, source, severity, dedup_key, "
                           "first_seen_at, last_seen_at, dedup_minute, message) "
                           "VALUES (%s,%s,%s,'poller','minor',%s,%s,%s,%s,'x') RETURNING id",
                      (str(org_id), str(site_id), str(d), f"gdel-{UID}",
                       "2026-01-01 12:00:00+00", "2026-01-01 12:00:00+00", "2026-01-01 12:00:00+00"))[0]
            cur.execute("DELETE FROM devices WHERE id=%s", (str(d),))
            row = q_one(cur, "SELECT device_id, org_id, site_id FROM events WHERE id=%s", (str(e),))
            assert row[0] is None and str(row[1]) == str(org_id) and str(row[2]) == str(site_id), row

    def t_site_delete_cascades_events():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            s = q_one(cur, "INSERT INTO sites (org_id, name, slug) VALUES (%s,%s,%s) RETURNING id",
                      (str(org_id), f"cass-{UID}", f"cass-{UID}"))[0]
            cur.execute("INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                        "last_seen_at, dedup_minute, message) VALUES (%s,%s,'poller','info',%s,%s,%s,%s,'x')",
                        (str(org_id), str(s), f"cass-{UID}", "2026-01-01 12:00:00+00",
                         "2026-01-01 12:00:00+00", "2026-01-01 12:00:00+00"))
            cur.execute("DELETE FROM sites WHERE id=%s", (str(s),))
            n = q_one(cur, "SELECT count(*) FROM events WHERE dedup_key=%s", (f"cass-{UID}",))[0]
            assert n == 0, "site delete did not cascade events"

    # D. rules / alerts / channels / windows ------------------------------
    def t_rule_site_tenant():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO alert_rules (org_id, site_id, name, severity) VALUES (%s,%s,%s,'major')",
                            (str(org_id), str(site2_id), f"xrule-{UID}"))
            except (pgerr.RaiseException, pgerr.ForeignKeyViolation):
                pass
            else:
                raise AssertionError("other-org rule site accepted")
            cur.execute("INSERT INTO alert_rules (org_id, site_id, name, severity) VALUES (%s,NULL,%s,'critical') "
                        "RETURNING id", (str(org_id), f"glob-{UID}"))

    def t_dup_rule_name_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO alert_rules (org_id, name, severity) VALUES (%s,%s,'major')",
                            (str(org_id), f"rule-{UID}-main"))
            except pgerr.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate rule name accepted")

    def t_cross_org_rule_rejected():
        r2 = new_rule("org2", org=org2_id, site=site2_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO alerts (org_id, site_id, rule_id, status, severity) "
                            "VALUES (%s,%s,%s,'firing','major')",
                            (str(org_id), str(site_id), str(r2)))
            except pgerr.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org rule accepted")

    def t_cross_org_alert_device_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO alerts (org_id, site_id, device_id, status, severity) "
                            "VALUES (%s,%s,%s,'firing','major')",
                            (str(org_id), str(site_id), str(dev2_id)))
            except pgerr.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org alert device accepted")

    def t_rule_delete_nulls():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            r = q_one(cur, "INSERT INTO alert_rules (org_id, name, severity) VALUES (%s,%s,'minor') RETURNING id",
                      (str(org_id), f"del-{UID}"))[0]
            a = q_one(cur, "INSERT INTO alerts (org_id, site_id, rule_id, status, severity) "
                           "VALUES (%s,%s,%s,'firing','minor') RETURNING id",
                      (str(org_id), str(site_id), str(r)))[0]
            cur.execute("DELETE FROM alert_rules WHERE id=%s", (str(r),))
            row = q_one(cur, "SELECT rule_id FROM alerts WHERE id=%s", (str(a),))
            assert row[0] is None, "rule delete did not null rule_id"

    def t_device_delete_cascades_alerts():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            d = q_one(cur, "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                           "VALUES (%s,%s,%s,'10.96.9.8'::inet,'network') RETURNING id",
                      (str(org_id), str(site_id), f"adel-{UID}"))[0]
            a = q_one(cur, "INSERT INTO alerts (org_id, site_id, device_id, status, severity) "
                           "VALUES (%s,%s,%s,'firing','critical') RETURNING id",
                      (str(org_id), str(site_id), str(d)))[0]
            cur.execute("DELETE FROM devices WHERE id=%s", (str(d),))
            n = q_one(cur, "SELECT count(*) FROM alerts WHERE id=%s", (str(a),))[0]
            assert n == 0, "device delete did not cascade alerts"

    def t_current_event_delete_nulls():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            e = q_one(cur, "INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                           "last_seen_at, dedup_minute, message) VALUES (%s,%s,'poller','info',%s,%s,%s,%s,'x') "
                           "RETURNING id",
                      (str(org_id), str(site_id), f"cev-{UID}", "2026-01-01 13:00:00+00",
                       "2026-01-01 13:00:00+00", "2026-01-01 13:00:00+00"))[0]
            a = q_one(cur, "INSERT INTO alerts (org_id, site_id, current_event, status, severity) "
                           "VALUES (%s,%s,%s,'firing','info') RETURNING id",
                      (str(org_id), str(site_id), str(e)))[0]
            cur.execute("DELETE FROM events WHERE id=%s", (str(e),))
            row = q_one(cur, "SELECT current_event FROM alerts WHERE id=%s", (str(a),))
            assert row[0] is None, "event delete did not null current_event"

    def t_alert_status_check():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO alerts (org_id, site_id, status, severity) VALUES (%s,%s,'bogus','major')",
                            (str(org_id), str(site_id)))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("bad alert status accepted")

    def t_transition_checks():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            a = new_alert("tr")
            new_transition(a, 1)
            try:
                new_transition(a, 1)
            except pgerr.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate (alert,seq) accepted")
            try:
                cur.execute("INSERT INTO alert_transitions (org_id, site_id, alert_id, seq, to_status) "
                            "SELECT org_id, site_id, id, 0, 'firing' FROM alerts WHERE id=%s", (str(a),))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("seq=0 accepted")
            try:
                cur.execute("INSERT INTO alert_transitions (org_id, site_id, alert_id, seq, to_status) "
                            "SELECT org_id, site_id, id, 2, 'bogus' FROM alerts WHERE id=%s", (str(a),))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("bad to_status accepted")

    def t_alert_events_join():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            e = new_event("join")
            cur.execute("INSERT INTO alert_events (alert_id, event_id) VALUES (%s,%s)", (str(alert_id), str(e)))
            try:
                cur.execute("INSERT INTO alert_events (alert_id, event_id) VALUES (%s,%s)", (str(alert_id), str(e)))
            except pgerr.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate alert_events pair accepted")
            n = q_one(cur, "SELECT count(*) FROM alert_events WHERE alert_id=%s", (str(alert_id),))[0]
            assert n == 1, n
            cur.execute("DELETE FROM events WHERE id=%s", (str(e),))
            n = q_one(cur, "SELECT count(*) FROM alert_events WHERE alert_id=%s", (str(alert_id),))[0]
            assert n == 0, "event delete did not cascade join row"

    def t_channel_tenant_and_restrict():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO notification_channels (org_id, name, kind, credential_id) "
                            "VALUES (%s,%s,'email',%s)", (str(org_id), f"xchan-{UID}", str(cred2_id)))
            except pgerr.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org channel credential accepted")
            try:
                cur.execute("DELETE FROM notification_channels WHERE id=%s", (str(chan_id),))
            except pgerr.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("channel delete with outbox history allowed")
            try:
                cur.execute("DELETE FROM credentials WHERE id=%s", (str(cred_id),))
            except pgerr.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("credential delete in channel use allowed")

    def t_channel_name_uniques():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            n1 = f"uniq-{UID}"
            cur.execute("INSERT INTO notification_channels (org_id, name, kind) VALUES (%s,%s,'email')",
                        (str(org_id), n1))
            try:
                cur.execute("INSERT INTO notification_channels (org_id, name, kind) VALUES (%s,%s,'email')",
                            (str(org_id), n1))
            except pgerr.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate global channel name accepted")
            cur.execute("INSERT INTO notification_channels (org_id, site_id, name, kind) VALUES (%s,%s,%s,'email')",
                        (str(org_id), str(site_id), n1))
            cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s,%s,%s) RETURNING id",
                        (str(org_id), f"cs-{UID}", f"cs-{UID}"))
            s2 = cur.fetchone()[0]
            cur.execute("INSERT INTO notification_channels (org_id, site_id, name, kind) VALUES (%s,%s,%s,'email')",
                        (str(org_id), str(s2), n1))
            try:
                cur.execute("INSERT INTO notification_channels (org_id, kind, name) VALUES (%s,'webhook',%s)",
                            (str(org_id), f"hook-{UID}"))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("non-email channel kind accepted")

    def t_windows():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO maintenance_windows (org_id, name, starts_at, ends_at) "
                            "VALUES (%s,%s,%s,%s)",
                            (str(org_id), f"bad-{UID}", "2026-04-01 02:00:00+00", "2026-04-01 01:00:00+00"))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("ends<=starts accepted")
            try:
                cur.execute("INSERT INTO maintenance_windows (org_id, site_id, name, starts_at, ends_at) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            (str(org_id), str(site2_id), f"xw-{UID}",
                             "2026-04-01 01:00:00+00", "2026-04-01 02:00:00+00"))
            except pgerr.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org window site accepted")
            cur.execute("INSERT INTO maintenance_windows (org_id, name, starts_at, ends_at) "
                        "VALUES (%s,%s,%s,%s)",
                        (str(org_id), f"glob-{UID}", "2026-04-01 01:00:00+00", "2026-04-01 02:00:00+00"))

    for name, fn in [
        ("dedup same-minute conflicts", t_dedup_conflict),
        ("dedup adjacent minute accepted", t_dedup_adjacent_minute),
        ("trigger recomputes dedup_minute", t_dedup_trigger_overwrites),
        ("event CHECKs + NULL device", t_event_checks),
        ("dedup upsert pattern", t_dedup_upsert_pattern),
        ("cross-org event device rejected", t_cross_org_device_rejected),
        ("device delete nulls device_id", t_device_delete_nulls),
        ("site delete cascades events", t_site_delete_cascades_events),
        ("rule site tenant + global rule", t_rule_site_tenant),
        ("duplicate rule name rejected", t_dup_rule_name_rejected),
        ("cross-org alert rule rejected", t_cross_org_rule_rejected),
        ("cross-org alert device rejected", t_cross_org_alert_device_rejected),
        ("rule delete nulls rule_id", t_rule_delete_nulls),
        ("device delete cascades alerts", t_device_delete_cascades_alerts),
        ("event delete nulls current_event", t_current_event_delete_nulls),
        ("bad alert status rejected", t_alert_status_check),
        ("transition seq/CHECK rules", t_transition_checks),
        ("alert_events join + cascade", t_alert_events_join),
        ("channel tenant + RESTRICTs", t_channel_tenant_and_restrict),
        ("channel name uniques + email-only", t_channel_name_uniques),
        ("maintenance windows", t_windows),
    ]:
        check(name, fn)

    # E. acks (G7) --------------------------------------------------------
    ack_alert = new_alert("ack")
    new_transition(ack_alert, 1)

    def t_ack_race_single_winner():
        race_alert = new_alert("race")
        new_transition(race_alert, 1)
        barrier = threading.Barrier(3)
        outcomes = []

        def acker(tag):
            with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
                barrier.wait(10)
                try:
                    cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, note) "
                                "SELECT org_id, site_id, id, %s FROM alerts WHERE id=%s",
                                (tag, str(race_alert)))
                    outcomes.append("win")
                except pgerr.UniqueViolation:
                    outcomes.append("lose")

        ths = [threading.Thread(target=acker, args=(f"n-{UID}-{i}",)) for i in range(2)]
        for th in ths:
            th.start()
        barrier.wait(10)
        for th in ths:
            th.join(15)
        assert sorted(outcomes) == ["lose", "win"], f"expected 1 winner/1 loser, got {outcomes}"

    def t_revoke_then_reack():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            a = q_one(cur, "INSERT INTO alert_acks (org_id, site_id, alert_id, note) "
                           "SELECT org_id, site_id, id, 'first' FROM alerts WHERE id=%s RETURNING id",
                      (str(ack_alert),))[0]
            cur.execute("UPDATE alert_acks SET revoked_at=now() WHERE id=%s", (str(a),))
            cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, note) "
                        "SELECT org_id, site_id, id, 'second' FROM alerts WHERE id=%s", (str(ack_alert),))
            # cleanup: revoke the second so later tests start clean
            cur.execute("UPDATE alert_acks SET revoked_at=now() WHERE alert_id=%s AND revoked_at IS NULL",
                        (str(ack_alert),))

    def t_expiry_effective_and_sweeper():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, note, expires_at) "
                        "SELECT org_id, site_id, id, 'short', now() + INTERVAL '1 second' "
                        "FROM alerts WHERE id=%s", (str(ack_alert),))
            assert q_one(cur, EFFECTIVE_SQL, (str(ack_alert),))[0] == 1, "fresh ack not effective"
            cur.execute("SELECT pg_sleep(1.5)")
            assert q_one(cur, EFFECTIVE_SQL, (str(ack_alert),))[0] == 0, "expired ack still effective"
            cur.execute(SWEEP_SQL)
            n = q_one(cur, "SELECT count(*) FROM alert_acks WHERE alert_id=%s AND revoked_at IS NULL",
                      (str(ack_alert),))[0]
            assert n == 0, "sweeper did not revoke expired ack"

    def t_same_txn_reack():
        with psycopg.connect(DBURL) as c, c.cursor() as cur:  # explicit txn
            cur.execute("UPDATE alert_acks SET revoked_at=now() WHERE alert_id=%s "
                        "AND revoked_at IS NULL AND expires_at <= now()", (str(ack_alert),))
            cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, note) "
                        "SELECT org_id, site_id, id, 're' FROM alerts WHERE id=%s", (str(ack_alert),))
            c.commit()
        with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
            assert q_one(cur2, EFFECTIVE_SQL, (str(ack_alert),))[0] == 1, "re-ack not effective"

    def t_ack_check_floors():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            a2 = new_alert("ackfloor")
            new_transition(a2, 1)
            try:
                cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, acked_at, expires_at) "
                            "SELECT org_id, site_id, id, now(), now() - INTERVAL '1 hour' "
                            "FROM alerts WHERE id=%s", (str(a2),))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("expires<=acked accepted")
            aid = q_one(cur, "INSERT INTO alert_acks (org_id, site_id, alert_id) "
                             "SELECT org_id, site_id, id FROM alerts WHERE id=%s RETURNING id",
                        (str(a2),))[0]
            try:
                cur.execute("UPDATE alert_acks SET revoked_at = acked_at - INTERVAL '1 minute' WHERE id=%s",
                            (str(aid),))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("revoked<acked accepted")

    def t_ack_composite_tenant():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            a3 = new_alert("ackxo", org=org2_id, site=site2_id, dev=dev2_id,
                           rule=None, event=None)
            with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
                # cross-org alert reference under org1/site1 must fail the composite FK
                try:
                    cur2.execute("INSERT INTO alert_acks (org_id, site_id, alert_id) VALUES (%s,%s,%s)",
                                 (str(org_id), str(site_id), str(a3)))
                except pgerr.ForeignKeyViolation:
                    pass
                else:
                    raise AssertionError("cross-org ack accepted")

    for name, fn in [
        ("concurrent acks single winner", t_ack_race_single_winner),
        ("revoke then re-ack", t_revoke_then_reack),
        ("expiry query-time + sweeper", t_expiry_effective_and_sweeper),
        ("same-txn revoke-expired-then-insert", t_same_txn_reack),
        ("ack CHECK floors", t_ack_check_floors),
        ("ack composite tenant FK", t_ack_composite_tenant),
    ]:
        check(name, fn)

    # F. outbox (G5 locked + A1) -------------------------------------------
    def t_claim_and_recovery():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            a = new_alert("claim")
            new_transition(a, 1)
            ob = new_outbox(a, chan_id, 1, "claim")
            cur.execute("UPDATE notification_outbox SET status='sending', sending_since=now() "
                        "WHERE id=%s AND status='queued'", (str(ob),))
            assert cur.rowcount == 1, "claim failed"
            cur.execute("UPDATE notification_outbox SET status='sending', sending_since=now() "
                        "WHERE id=%s AND status='queued'", (str(ob),))
            assert cur.rowcount == 0, "double claim succeeded"
            cur.execute("UPDATE notification_outbox SET sending_since = now() - INTERVAL '10 minutes' "
                        "WHERE id=%s", (str(ob),))
            got = q_one(cur, RECOVER_SQL)[0]
            assert got == 1, f"recover returned {got}"
            row = q_one(cur, "SELECT status, attempts, sending_since FROM notification_outbox WHERE id=%s",
                        (str(ob),))
            assert row[0] == 'queued' and row[1] == 0 and row[2] is None, f"recovery bumped attempts: {row}"
            a2 = new_alert("claimfresh")
            new_transition(a2, 1)
            ob2 = new_outbox(a2, chan_id, 1, "claimfresh")
            cur.execute("UPDATE notification_outbox SET status='sending', sending_since=now() WHERE id=%s",
                        (str(ob2),))
            got = q_one(cur, RECOVER_SQL)[0]
            assert got == 0, f"fresh sender requeued: {got}"

    def t_g5_third_failure_dlq():
        # Locked G5: attempts+1>=3 -> failed on the THIRD failure (erratum: not 4th).
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            a = new_alert("dlq")
            new_transition(a, 1)
            ob = new_outbox(a, chan_id, 1, "dlq")
            cur.execute(FAIL_SQL, ("timeout", str(ob)))
            row = q_one(cur, "SELECT status, attempts, next_retry_at FROM notification_outbox WHERE id=%s",
                        (str(ob),))
            assert row[0] == 'queued' and row[1] == 1 and row[2] is not None, row
            delta = (row[2] - datetime.now(timezone.utc)).total_seconds()
            assert 60 <= delta <= 180, f"backoff1 not ~2min: {delta}s"
            cur.execute(FAIL_SQL, ("timeout", str(ob)))
            row = q_one(cur, "SELECT status, attempts, next_retry_at FROM notification_outbox WHERE id=%s",
                        (str(ob),))
            assert row[0] == 'queued' and row[1] == 2 and row[2] is not None, row
            delta = (row[2] - datetime.now(timezone.utc)).total_seconds()
            assert 180 <= delta <= 300, f"backoff2 not ~4min: {delta}s"
            cur.execute(FAIL_SQL, ("timeout", str(ob)))
            row = q_one(cur, "SELECT status, attempts, next_retry_at FROM notification_outbox WHERE id=%s",
                        (str(ob),))
            assert row[0] == 'failed' and row[1] == 3 and row[2] is None, f"3rd failure must DLQ: {row}"

    def t_permanent_failure_immediate():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            a = new_alert("perm")
            new_transition(a, 1)
            ob = new_outbox(a, chan_id, 1, "perm")
            # 5xx classification is relay-side: terminal write lands immediately, no backoff.
            cur.execute("UPDATE notification_outbox SET status='failed', attempts=attempts+1, "
                        "last_error='550 rejected', next_retry_at=NULL WHERE id=%s", (str(ob),))
            row = q_one(cur, "SELECT status, attempts, next_retry_at FROM notification_outbox WHERE id=%s",
                        (str(ob),))
            assert row[0] == 'failed' and row[1] == 1 and row[2] is None, row

    def t_dup_triple_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO notification_outbox (org_id, site_id, alert_id, channel_id, "
                            "transition_seq, idempotency_key, payload) "
                            "SELECT org_id, site_id, id, %s, 1, 'mid-other', '{}' FROM alerts WHERE id=%s",
                            (str(chan_id), str(alert_id)))
            except pgerr.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate (alert,channel,seq) accepted")

    def t_message_id_stable():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            before = q_one(cur, "SELECT idempotency_key FROM notification_outbox WHERE id=%s", (str(ob_main),))[0]
            cur.execute(FAIL_SQL, ("timeout", str(ob_main)))
            after = q_one(cur, "SELECT idempotency_key, attempts FROM notification_outbox WHERE id=%s",
                          (str(ob_main),))
            assert before == after[0] and after[1] == 1, "Message-ID changed across retry"

    def t_outbox_composite_tenant():
        a3 = new_alert("obxo", org=org2_id, site=site2_id, dev=dev2_id, rule=None, event=None)
        new_transition(a3, 1)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO notification_outbox (org_id, site_id, alert_id, channel_id, "
                            "transition_seq, idempotency_key, payload) "
                            "VALUES (%s,%s,%s,%s,1,'mid-xo','{}')",
                            (str(org_id), str(site_id), str(a3), str(chan_id)))
            except pgerr.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org outbox accepted")

    def t_a1_same_txn_both_orders():
        for tag, first in (("tfirst", True), ("ofirst", False)):
            a = new_alert(f"a1-{tag}", rule=None, event=None)
            with psycopg.connect(DBURL) as c, c.cursor() as cur:  # explicit txn
                if first:
                    cur.execute("INSERT INTO alert_transitions (org_id, site_id, alert_id, seq, to_status) "
                                "SELECT org_id, site_id, id, 1, 'firing' FROM alerts WHERE id=%s", (str(a),))
                    cur.execute("INSERT INTO notification_outbox (org_id, site_id, alert_id, channel_id, "
                                "transition_seq, idempotency_key, payload) "
                                "SELECT org_id, site_id, id, %s, 1, %s, '{}' FROM alerts WHERE id=%s",
                                (str(chan_id), f"a1-{UID}-{tag}", str(a)))
                else:
                    cur.execute("INSERT INTO notification_outbox (org_id, site_id, alert_id, channel_id, "
                                "transition_seq, idempotency_key, payload) "
                                "SELECT org_id, site_id, id, %s, 1, %s, '{}' FROM alerts WHERE id=%s",
                                (str(chan_id), f"a1-{UID}-{tag}", str(a)))
                    cur.execute("INSERT INTO alert_transitions (org_id, site_id, alert_id, seq, to_status) "
                                "SELECT org_id, site_id, id, 1, 'firing' FROM alerts WHERE id=%s", (str(a),))
                c.commit()
            with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
                n = q_one(cur2, "SELECT count(*) FROM notification_outbox WHERE idempotency_key=%s",
                          (f"a1-{UID}-{tag}",))[0]
                assert n == 1, f"{tag} order did not commit"

    def t_a1_mismatch_fails_at_commit():
        a = new_alert("a1mm", rule=None, event=None)
        with psycopg.connect(DBURL) as c, c.cursor() as cur:
            cur.execute("INSERT INTO notification_outbox (org_id, site_id, alert_id, channel_id, "
                        "transition_seq, idempotency_key, payload) "
                        "SELECT org_id, site_id, id, %s, 99, %s, '{}' FROM alerts WHERE id=%s",
                        (str(chan_id), f"a1mm-{UID}", str(a)))
            try:
                c.commit()
            except pgerr.ForeignKeyViolation:
                c.rollback()
            else:
                raise AssertionError("mismatched transition_seq committed")
        with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
            n = q_one(cur2, "SELECT count(*) FROM notification_outbox WHERE idempotency_key=%s",
                      (f"a1mm-{UID}",))[0]
            assert n == 0, "mismatched row persisted"

    def t_a1_delete_timing():
        a = new_alert("a1del", rule=None, event=None)
        new_transition(a, 1)
        ob = new_outbox(a, chan_id, 1, "a1del")
        with psycopg.connect(DBURL) as c, c.cursor() as cur:  # NO ACTION: stmt ok, COMMIT fails
            cur.execute("DELETE FROM alert_transitions WHERE alert_id=%s AND seq=1", (str(a),))
            try:
                c.commit()
            except pgerr.ForeignKeyViolation:
                c.rollback()
            else:
                raise AssertionError("referenced transition delete committed")
        with psycopg.connect(DBURL) as c, c.cursor() as cur:  # delete dependent first -> commits
            cur.execute("DELETE FROM notification_outbox WHERE id=%s", (str(ob),))
            cur.execute("DELETE FROM alert_transitions WHERE alert_id=%s AND seq=1", (str(a),))
            c.commit()

    for name, fn in [
        ("claim + recovery w/o attempts bump", t_claim_and_recovery),
        ("G5: 3rd failure -> failed (erratum: not 4th)", t_g5_third_failure_dlq),
        ("permanent failure immediate", t_permanent_failure_immediate),
        ("duplicate triple rejected", t_dup_triple_rejected),
        ("Message-ID stable across retry", t_message_id_stable),
        ("outbox composite tenant FK", t_outbox_composite_tenant),
        ("A1 same-txn both orders commit", t_a1_same_txn_both_orders),
        ("A1 mismatch fails at COMMIT", t_a1_mismatch_fails_at_commit),
        ("A1 deferred delete timing", t_a1_delete_timing),
    ]:
        check(name, fn)

    # G. grants -----------------------------------------------------------
    def t_role_grants():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for set_role in ("SET ROLE app_role", "SET ROLE svc_ingest"):
                cur.execute(set_role)
                try:
                    for tbl in TABLES_07:
                        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(tbl)))
                        cur.fetchone()
                finally:
                    cur.execute("RESET ROLE")
            cur.execute("SET ROLE app_role")
            try:
                try:
                    cur.execute("SELECT notification_outbox_recover()")
                    cur.fetchone()
                except pgerr.InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("notification_outbox_recover() executable by app_role")
            finally:
                cur.execute("RESET ROLE")
        with admin_cursor() as cur:
            provision_org(cur, org_id, (site_id,))
        with tenant_cursor(API_ROLE, org_id) as cur:
            cur.execute("INSERT INTO events (org_id, site_id, source, severity, dedup_key, first_seen_at, "
                        "last_seen_at, dedup_minute, message) VALUES (%s,%s,'poller','info',%s,%s,%s,%s,'g')",
                        (str(org_id), str(site_id), f"grant-{UID}", "2026-05-05 05:05:05+00",
                         "2026-05-05 05:05:05+00", "2026-05-05 05:05:00+00"))

    check("role grants intact + recover revoked", t_role_grants)

    # H. precedent / deferrals ----------------------------------------------
    def t_deferrals_intact():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            assert q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' "
                              "AND tablename='metric_defs'")[0] == 0, "metric_defs placeholder created"
            has10 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='10_ops'")[0] == 1
            n10 = q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' "
                             "AND tablename='dlq_entries'")[0]
            assert (n10 == 1) == has10, f"dlq_entries presence must follow 10 applied={has10}"
            n = q_one(cur, "SELECT count(*) FROM pg_constraint c JOIN pg_attribute a "
                           "ON a.attrelid=c.conrelid AND a.attnum = ANY(c.conkey) "
                           "WHERE c.conrelid='alert_acks'::regclass AND c.contype='f' "
                           "AND a.attname='acked_by'")[0]
            has09 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='09_users_security'")[0] == 1
            if has09:
                assert n == 1, "acked_by FK must exist once 09 applied"
                d = q_one(cur, "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                               "WHERE conname='alert_acks_acked_by_fk'")[0]
                assert "REFERENCES users(id)" in d and "SET NULL" in d, d
            else:
                assert n == 0, "acked_by FK must stay deferred to stage 09"
            n = q_one(cur, "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' "
                           "AND table_name IN ('events','alert_rules','alerts','alert_events','alert_transitions',"
                           "'alert_acks','notification_channels','notification_outbox','maintenance_windows') "
                           "AND data_type='bytea'")[0]
            assert n == 0, "07 tables must hold no secret bytes"
            n = q_one(cur, "SELECT count(*) FROM timescaledb_information.hypertables "
                           "WHERE hypertable_schema='public' AND hypertable_name='events'")[0]
            assert n == 0, "events must not be a hypertable"

    check("deferrals intact (metric_defs/dlq/acked_by/no-bytea/no-hypertable)", t_deferrals_intact)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
