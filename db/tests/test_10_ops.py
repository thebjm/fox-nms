#!/usr/bin/env python3
"""Automated tests for migration 10_ops (pollers, dlq_entries, views). Safe practices only:
- DATABASE_URL from env, never committed.
- All value interpolation via psycopg %s params (no f-string SQL).
- Disposable test DB only.
- Locked decisions per docs/STAGE_10_DECISION_RECORD.md: C1 literals + UNIQUE,
  C2-B reason NULL + allow-lists, C3-A FAIL_SQL preserved, C4-A queued/leased
  status-only, backfill scope, passthrough views, privilege split,
  global UNIQUE(worker_id), CASCADE retention trade-off, scope lock.
- Application-writer simulations below are CONTRACT-CONFORMANCE tests: they
  execute the same SQL statements the application would issue, proving the
  database permits/constrains them. They are NOT proof that production
  application code implements the behavior (no application code exists here).
"""
import os
import sys
import uuid

import psycopg
from psycopg import errors as pgerr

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

# FAIL_SQL bytes imported verbatim from test_07_events_alerts.py:54-61.
# This file does not redefine retry semantics; it reuses the locked bytes
# to drive contract-conformance simulations of the DLQ writer path.
FAIL_SQL = (
    "UPDATE notification_outbox SET "
    "status=CASE WHEN attempts+1>=3 THEN 'failed' ELSE 'queued' END, "
    "attempts=attempts+1, last_error=%s, "
    "next_retry_at=CASE WHEN attempts+1>=3 THEN NULL ELSE "
    "now()+make_interval(mins => LEAST(1440, power(2, attempts+1)::int)) END "
    "WHERE id=%s"
)

DLQ_OUTBOX_SQL = (
    "INSERT INTO dlq_entries (stream, source_id, org_id, site_id, reason, payload) "
    "SELECT 'notification_outbox', id, org_id, site_id, NULL, "
    "jsonb_build_object('org_id', org_id, 'site_id', site_id, 'outbox_id', id, "
    "'alert_id', alert_id, 'channel_id', channel_id, 'transition_seq', transition_seq, "
    "'idempotency_key', idempotency_key, 'status', status, 'attempts', attempts) "
    "FROM notification_outbox WHERE id=%s AND status='failed' "
    "ON CONFLICT (stream, source_id) DO NOTHING"
)

DLQ_JOB_SQL = (
    "INSERT INTO dlq_entries (stream, source_id, org_id, site_id, reason, payload) "
    "SELECT 'poll_jobs', job_id, org_id, site_id, NULL, "
    "jsonb_build_object('org_id', org_id, 'site_id', site_id, 'job_id', job_id, "
    "'device_id', device_id, 'idempotency_key', idempotency_key, 'status', status, "
    "'attempts', attempts, 'cycle_at', cycle_at) "
    "FROM poll_jobs WHERE job_id=%s AND status='dlq' "
    "ON CONFLICT (stream, source_id) DO NOTHING"
)

OUTBOX_KEYS = {"org_id", "site_id", "outbox_id", "alert_id", "channel_id",
               "transition_seq", "idempotency_key", "status", "attempts"}
JOB_KEYS = {"org_id", "site_id", "job_id", "device_id", "idempotency_key",
            "status", "attempts", "cycle_at"}

with psycopg.connect(DBURL, autocommit=True) as admin:
    # A. critical objects ------------------------------------------------
    def t_tables_views():
        cur = admin.cursor()
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN "
                    "('pollers','dlq_entries')")
        got = {r[0] for r in cur.fetchall()}
        assert got == {"pollers", "dlq_entries"}, f"missing tables: {got}"
        cur.execute("SELECT viewname FROM pg_views WHERE schemaname='public' AND viewname IN "
                    "('worker_sites','dlq_by_stream')")
        got = {r[0] for r in cur.fetchall()}
        assert got == {"worker_sites", "dlq_by_stream"}, f"missing views: {got}"
        for v in ("worker_sites", "dlq_by_stream"):
            n = q_one(cur, "SELECT count(*) FROM pg_class WHERE relname=%s AND relkind='v'", (v,))[0]
            assert n == 1, f"{v} is not an ordinary view"

    def t_version():
        row = q_one(admin.cursor(), "SELECT count(*) FROM schema_migrations WHERE version_num = '10_ops'")
        assert row[0] == 1, "10_ops not recorded"

    def t_columns_constraints():
        cur = admin.cursor()
        n = q_one(cur, "SELECT count(*) FROM information_schema.columns "
                       "WHERE table_schema='public' AND table_name='pollers'")[0]
        assert n == 5, f"pollers columns: {n}"
        n = q_one(cur, "SELECT count(*) FROM information_schema.columns "
                       "WHERE table_schema='public' AND table_name='dlq_entries'")[0]
        assert n == 8, f"dlq_entries columns: {n}"
        for c in ("pollers_worker_id_uniq", "dlq_entries_stream_source_uniq"):
            n = q_one(cur, "SELECT count(*) FROM pg_class WHERE relname=%s AND relkind='i'", (c,))[0]
            assert n == 1, f"{c} missing"
        n = q_one(cur, "SELECT count(*) FROM pg_class WHERE relname='pollers_org_site_id_uniq'")[0]
        assert n == 0, "redundant pollers_org_site_id_uniq must not exist"
        n = q_one(cur, "SELECT count(*) FROM pg_constraint WHERE conname='dlq_entries_reason_null'")[0]
        assert n == 1, "dlq_entries_reason_null missing"
        d = q_one(cur, "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                       "WHERE conname='dlq_entries_reason_null'")[0]
        assert "reason IS NULL" in d, f"reason CHECK form: {d}"
        n = q_one(cur, "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                       "WHERE c.relname IN ('pollers','dlq_entries') AND NOT t.tgisinternal")[0]
        assert n == 0, f"triggers on stage 10 tables: {n}"
        n = q_one(cur, "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' "
                       "AND table_name IN ('pollers','dlq_entries') AND data_type='bytea'")[0]
        assert n == 0, "10 tables must hold no secret bytes"

    def t_deferrals_intact():
        cur = admin.cursor()
        assert q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' "
                          "AND tablename='metric_defs'")[0] == 0, "metric_defs placeholder created"
        has11 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='11_rls'")[0] == 1
        n11 = q_one(cur, "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                         "WHERE n.nspname='app_tenant' AND p.proname='set_tenant'")[0]
        assert (n11 == 1) == has11, f"set_tenant presence must follow 11 applied={has11}"
        n11 = q_one(cur, "SELECT count(*) FROM pg_policies WHERE schemaname='public'")[0]
        assert (n11 > 0) == has11, f"RLS policy presence must follow 11 applied={has11}"
        n = q_one(cur, "SELECT count(*) FROM timescaledb_information.hypertables "
                       "WHERE hypertable_schema='public'")[0]
        assert n == 5, f"hypertables changed: {n}"
        cur.execute("SELECT proname FROM pg_proc p WHERE pronamespace='public'::regnamespace "
                    "AND (proname ILIKE '%sweep%' OR proname ILIKE '%cleanup%' OR proname ILIKE '%ttl%') "
                    "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=p.oid AND d.deptype='e')")
        assert cur.fetchall() == [], "cleanup function invented"

    check("10 tables + views exist", t_tables_views)
    check("10 version recorded", t_version)
    check("10 columns, constraints, no triggers", t_columns_constraints)
    check("deferrals intact (11/12 still deferred)", t_deferrals_intact)

    # Seed orgs/sites/devices/profiles/credentials ----------------------
    org_id = uuid.uuid4()
    org2_id = uuid.uuid4()
    with admin.cursor() as cur:
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org_id), f"e10-org-{UID}", f"e10-org-{UID}"))
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org2_id), f"e10-org2-{UID}", f"e10-org2-{UID}"))
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org_id), f"e10-site-{UID}", f"e10-site-{UID}"))
        site_id = cur.fetchone()[0]
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org2_id), f"e10-site2-{UID}", f"e10-site2-{UID}"))
        site2_id = cur.fetchone()[0]
        cur.execute("INSERT INTO monitoring_profiles (org_id, name, kind, interval_sec) "
                    "VALUES (%s, %s, 'snmp_network', 300) RETURNING id",
                    (str(org_id), f"e10-prof-{UID}"))
        prof_id = cur.fetchone()[0]
        cur.execute("INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                    "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
                    (str(org_id), str(site_id), f"e10-dev-{UID}", "10.110.0.1"))
        dev_id = cur.fetchone()[0]
        cur.execute("INSERT INTO credentials (org_id, site_id, name, cred_type, dek_wrapped, secret_ciphertext) "
                    "VALUES (%s,%s,%s,'snmpv2c', decode(%s,'hex'), decode(%s,'hex')) RETURNING id",
                    (str(org_id), str(site_id), f"e10-cred-{UID}", "00" * 32, "33" * 32))
        cred_id = cur.fetchone()[0]

    def new_alert(suffix):
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            ev = q_one(cur,
                       "INSERT INTO events (org_id, site_id, device_id, source, severity, dedup_key, "
                       "first_seen_at, last_seen_at, dedup_minute, message) "
                       "VALUES (%s,%s,%s,'poller','major',%s,%s,%s,%s,%s) RETURNING id",
                       (str(org_id), str(site_id), str(dev_id), f"e10k-{UID}-{suffix}",
                        "2026-01-01 10:00:30+00", "2026-01-01 10:00:30+00",
                        "2026-01-01 10:00:30+00", f"msg-{UID}-{suffix}"))[0]
            rule = q_one(cur,
                         "INSERT INTO alert_rules (org_id, site_id, name, severity, condition) "
                         "VALUES (%s,%s,%s,'major',%s) RETURNING id",
                         (str(org_id), str(site_id), f"rule-{UID}-{suffix}",
                          '{"op": "gt", "metric": "cpu.util", "threshold": 90}'))[0]
            a = q_one(cur,
                      "INSERT INTO alerts (org_id, site_id, device_id, rule_id, current_event, status, severity) "
                      "VALUES (%s,%s,%s,%s,%s,'firing','major') RETURNING id",
                      (str(org_id), str(site_id), str(dev_id), str(rule), str(ev)))[0]
            q_one(cur,
                  "INSERT INTO alert_transitions (org_id, site_id, alert_id, seq, from_status, to_status) "
                  "SELECT org_id, site_id, id, 1, NULL, 'firing' FROM alerts WHERE id=%s RETURNING id",
                  (str(a),))
            chan = q_one(cur,
                         "INSERT INTO notification_channels (org_id, site_id, credential_id, name, kind, config) "
                         "VALUES (%s,%s,%s,%s,'email',%s) RETURNING id",
                         (str(org_id), str(site_id), str(cred_id), f"chan-{UID}-{suffix}",
                          '{"to": ["ops@example.com"]}'))[0]
            return a, chan

    def new_outbox(alert, channel, key_suffix, payload='{"subject": "down"}'):
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO notification_outbox (org_id, site_id, alert_id, channel_id, "
                         "transition_seq, idempotency_key, payload) "
                         "SELECT org_id, site_id, id, %s, 1, %s, %s FROM alerts WHERE id=%s RETURNING id",
                         (str(channel), f"mid-{UID}-{key_suffix}", payload, str(alert)))[0]

    def new_job(suffix):
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur,
                         "INSERT INTO poll_jobs (org_id, site_id, device_id, profile_id, cycle_at, idempotency_key) "
                         "VALUES (%s, %s, %s, %s, now(), %s) RETURNING job_id",
                         (str(org_id), str(site_id), str(dev_id), str(prof_id), f"e10key-{UID}-{suffix}"))[0]

    # Contract-conformance helpers (same statements the application would
    # issue; explicit transactions prove same-txn atomicity). These do not
    # prove production application code exists.
    def fail_outbox_with_dlq(ob_id, err):
        with psycopg.connect(DBURL) as c, c.cursor() as cur:
            cur.execute(FAIL_SQL, (err, str(ob_id)))
            st = q_one(cur, "SELECT status FROM notification_outbox WHERE id=%s", (str(ob_id),))[0]
            if st == "failed":
                cur.execute(DLQ_OUTBOX_SQL, (str(ob_id),))
            c.commit()
            return st

    def dlq_job_txn(jid):
        with psycopg.connect(DBURL) as c, c.cursor() as cur:
            cur.execute("UPDATE poll_jobs SET status='dlq' WHERE job_id=%s AND status IN ('queued','leased')",
                        (str(jid),))
            updated = cur.rowcount
            if updated == 1:
                cur.execute(DLQ_JOB_SQL, (str(jid),))
            c.commit()
            return updated

    # B. backfill logic (same statements as migration, on seeded rows) ----
    def t_backfill_outbox():
        a, chan = new_alert("bf-ob")
        ob = new_outbox(a, chan, "bf-ob")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("UPDATE notification_outbox SET status='failed', attempts=3, last_error='seed-fail' "
                        "WHERE id=%s", (str(ob),))
            cur.execute(DLQ_OUTBOX_SQL, (str(ob),))
            assert cur.rowcount == 1, f"gated backfill inserted {cur.rowcount}"
            row = q_one(cur, "SELECT reason, payload FROM dlq_entries "
                             "WHERE stream='notification_outbox' AND source_id=%s", (str(ob),))
            assert row[0] is None, f"reason not NULL: {row[0]}"
            assert set(row[1].keys()) == OUTBOX_KEYS, f"outbox keys: {sorted(row[1].keys())}"
            cur.execute(DLQ_OUTBOX_SQL, (str(ob),))
            assert cur.rowcount == 0, "backfill rerun inserted duplicate"

    def t_backfill_jobs():
        jid = new_job("bf-job")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("UPDATE poll_jobs SET status='dlq' WHERE job_id=%s", (str(jid),))
            cur.execute(DLQ_JOB_SQL, (str(jid),))
            assert cur.rowcount == 1, f"gated backfill inserted {cur.rowcount}"
            row = q_one(cur, "SELECT reason, payload FROM dlq_entries "
                             "WHERE stream='poll_jobs' AND source_id=%s", (str(jid),))
            assert row[0] is None, f"reason not NULL: {row[0]}"
            assert set(row[1].keys()) == JOB_KEYS, f"job keys: {sorted(row[1].keys())}"
            cur.execute(DLQ_JOB_SQL, (str(jid),))
            assert cur.rowcount == 0, "backfill rerun inserted duplicate"

    check("backfill outbox failed rows (allow-list, idempotent)", t_backfill_outbox)
    check("backfill poll_jobs dlq rows (allow-list, idempotent)", t_backfill_jobs)

    # C. reason NULL enforcement ------------------------------------------
    def t_reason_null_enforced():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO dlq_entries (stream, source_id, org_id, site_id, reason, payload) "
                            "VALUES ('poll_jobs', %s, %s, %s, 'should-fail', '{}')",
                            (str(uuid.uuid4()), str(org_id), str(site_id)))
            except pgerr.CheckViolation:
                pass
            else:
                raise AssertionError("non-NULL reason accepted")

    check("reason NULL enforced by CHECK", t_reason_null_enforced)

    # D. secrets exclusion --------------------------------------------------
    def t_secrets_excluded():
        sentinel = f"sentinel-{UID}"
        err = f"timeout-{UID}"
        rs = f"rs-secret-{UID}"
        a, chan = new_alert("sec")
        ob = new_outbox(a, chan, "sec", payload='{"subject": "down", "top_secret": "%s"}' % sentinel)
        jid = new_job("sec")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("UPDATE poll_jobs SET result_summary=%s WHERE job_id=%s", (rs, str(jid)))
            cur.execute("UPDATE poll_jobs SET status='leased', lease_token=gen_random_uuid(), "
                        "lease_seq=lease_seq+1, leased_by='w', leased_at=now(), attempts=attempts+1 "
                        "WHERE job_id=%s AND status='queued' RETURNING lease_token", (str(jid),))
            tok = str(cur.fetchone()[0])
        assert fail_outbox_with_dlq(ob, err) == "queued"
        assert fail_outbox_with_dlq(ob, err) == "queued"
        assert fail_outbox_with_dlq(ob, err) == "failed"
        assert dlq_job_txn(jid) == 1
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            ob_pay = q_one(cur, "SELECT payload::text FROM dlq_entries "
                                "WHERE stream='notification_outbox' AND source_id=%s", (str(ob),))[0]
            job_pay = q_one(cur, "SELECT payload::text FROM dlq_entries "
                                 "WHERE stream='poll_jobs' AND source_id=%s", (str(jid),))[0]
            for secret in (sentinel, err, rs, tok, "secret_ciphertext", "dek_wrapped",
                           "password_hash", "token_hash", "lease_token", "lease_seq"):
                assert secret not in ob_pay, f"secret leaked in outbox DLQ: {secret}"
                assert secret not in job_pay, f"secret leaked in job DLQ: {secret}"

    check("secrets excluded from both DLQ payloads", t_secrets_excluded)

    # E. outbox writer-path contract conformance -----------------------------
    def t_outbox_conditional_dlq():
        a, chan = new_alert("cond")
        ob = new_outbox(a, chan, "cond")
        assert fail_outbox_with_dlq(ob, "timeout") == "queued"
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            n = q_one(cur, "SELECT count(*) FROM dlq_entries "
                           "WHERE stream='notification_outbox' AND source_id=%s", (str(ob),))[0]
            assert n == 0, "DLQ row for non-failed outbox"
            mid0 = q_one(cur, "SELECT idempotency_key FROM notification_outbox WHERE id=%s", (str(ob),))[0]
        assert fail_outbox_with_dlq(ob, "timeout") == "queued"
        assert fail_outbox_with_dlq(ob, "timeout") == "failed"
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            row = q_one(cur, "SELECT status, attempts, idempotency_key FROM notification_outbox WHERE id=%s",
                        (str(ob),))
            assert row[0] == "failed" and row[1] == 3, row
            assert row[2] == mid0, "Message-ID changed across retry"
            n = q_one(cur, "SELECT count(*) FROM dlq_entries "
                           "WHERE stream='notification_outbox' AND source_id=%s", (str(ob),))[0]
            assert n == 1, f"expected 1 DLQ row, got {n}"
            cur.execute(DLQ_OUTBOX_SQL, (str(ob),))
            assert cur.rowcount == 0, "duplicate DLQ insert"

    check("outbox DLQ only when failed (contract conformance)", t_outbox_conditional_dlq)

    # F. poll_jobs writer-path contract conformance ---------------------------
    def t_jobs_queued_leased_only():
        j1, j2, j3 = new_job("q"), new_job("l"), new_job("t")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("UPDATE poll_jobs SET status='leased', lease_token=gen_random_uuid(), "
                        "lease_seq=lease_seq+1, leased_by='w', leased_at=now(), attempts=attempts+1 "
                        "WHERE job_id=%s AND status='queued'", (str(j2),))
            assert cur.rowcount == 1, "lease setup failed"
            cur.execute("UPDATE poll_jobs SET status='done' WHERE job_id=%s AND status IN ('queued','leased')",
                        (str(j3),))
            assert cur.rowcount == 1, "terminal setup failed"
        assert dlq_job_txn(j1) == 1, "queued->dlq failed"
        assert dlq_job_txn(j2) == 1, "leased->dlq failed"
        assert dlq_job_txn(j3) == 0, "terminal job mutated"
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for jid in (j1, j2):
                row = q_one(cur, "SELECT status FROM poll_jobs WHERE job_id=%s", (str(jid),))
                assert row[0] == "dlq", row
                tok = q_one(cur, "SELECT lease_token, lease_seq FROM poll_jobs WHERE job_id=%s", (str(jid),))
                assert tok is not None, "lease fencing lost"
                n = q_one(cur, "SELECT count(*) FROM dlq_entries "
                               "WHERE stream='poll_jobs' AND source_id=%s", (str(jid),))[0]
                assert n == 1, f"expected 1 DLQ row for {jid}"
            n = q_one(cur, "SELECT count(*) FROM dlq_entries "
                           "WHERE stream='poll_jobs' AND source_id=%s", (str(j3),))[0]
            assert n == 0, "DLQ row for terminal job"

    def t_jobs_rollback_atomic():
        jid = new_job("rb")
        try:
            with psycopg.connect(DBURL) as c, c.cursor() as cur:
                cur.execute("UPDATE poll_jobs SET status='dlq' WHERE job_id=%s AND status IN ('queued','leased')",
                            (str(jid),))
                assert cur.rowcount == 1, "setup update failed"
                cur.execute(DLQ_JOB_SQL, (str(jid),))
                raise RuntimeError("simulated crash before commit")
        except RuntimeError:
            pass
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            st = q_one(cur, "SELECT status FROM poll_jobs WHERE job_id=%s", (str(jid),))[0]
            assert st == "queued", f"rollback failed, status={st}"
            n = q_one(cur, "SELECT count(*) FROM dlq_entries "
                           "WHERE stream='poll_jobs' AND source_id=%s", (str(jid),))[0]
            assert n == 0, "DLQ row survived rollback"

    check("poll_jobs dlq only from queued/leased (contract conformance)", t_jobs_queued_leased_only)
    check("poll_jobs DLQ transaction rolls back atomically", t_jobs_rollback_atomic)

    # G. tenant boundaries + worker identity ----------------------------------
    def t_tenant_and_worker():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            w = f"fp-{UID}-a"
            pid = q_one(cur, "INSERT INTO pollers (org_id, site_id, worker_id) VALUES (%s,%s,%s) RETURNING id",
                        (str(org_id), str(site_id), w))[0]
            assert pid is not None
            try:
                cur.execute("INSERT INTO pollers (org_id, site_id, worker_id) VALUES (%s,%s,%s)",
                            (str(org_id), str(site_id), w))
            except pgerr.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate worker_id accepted")
            try:
                cur.execute("INSERT INTO pollers (org_id, site_id, worker_id) VALUES (%s,%s,%s)",
                            (str(org_id), str(uuid.uuid4()), f"fp-{UID}-bad"))
            except pgerr.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-site poller accepted")
            row = q_one(cur, "SELECT org_id, site_id FROM worker_sites WHERE worker_id=%s", (w,))
            assert str(row[0]) == str(org_id) and str(row[1]) == str(site_id), row
            n = q_one(cur, "SELECT count(*) FROM dlq_by_stream WHERE reason IS NOT NULL")[0]
            assert n == 0, "dlq_by_stream exposes non-NULL reason"

    check("tenant boundaries + global worker identity", t_tenant_and_worker)

    # H. privilege matrix ------------------------------------------------------
    def t_poller_privileges():
        with admin_cursor() as cur:
            provision_org(cur, org_id, (site_id,))
        with tenant_cursor(API_ROLE, org_id) as cur:
            pid = q_one(cur, "INSERT INTO pollers (org_id, site_id, worker_id) VALUES (%s,%s,%s) RETURNING id",
                        (str(org_id), str(site_id), f"fp-{UID}-priv"))[0]
            cur.execute("UPDATE pollers SET worker_id=%s WHERE id=%s", (f"fp-{UID}-priv2", str(pid)))
            cur.execute("DELETE FROM pollers WHERE id=%s", (str(pid),))
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("SET ROLE svc_ingest")
            try:
                q_one(cur, "SELECT count(*) FROM pollers")[0]
                try:
                    cur.execute("INSERT INTO pollers (org_id, site_id, worker_id) VALUES (%s,%s,%s)",
                                (str(org_id), str(site_id), f"fp-{UID}-nope"))
                except pgerr.InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("svc_ingest pollers INSERT allowed")
            finally:
                cur.execute("RESET ROLE")

    def t_dlq_privileges():
        a, chan = new_alert("priv")
        ob = new_outbox(a, chan, "priv")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for role in ("app_role", "svc_ingest"):
                cur.execute(f"SET ROLE {role}")
                try:
                    cur.execute(DLQ_OUTBOX_SQL, (str(ob),))
                    q_one(cur, "SELECT count(*) FROM dlq_entries")[0]
                    q_one(cur, "SELECT count(*) FROM dlq_by_stream")[0]
                    try:
                        cur.execute("UPDATE dlq_entries SET payload='{}' WHERE source_id=%s", (str(ob),))
                    except pgerr.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError(f"{role} DLQ UPDATE allowed")
                    try:
                        cur.execute("DELETE FROM dlq_entries WHERE source_id=%s", (str(ob),))
                    except pgerr.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError(f"{role} DLQ DELETE allowed")
                finally:
                    cur.execute("RESET ROLE")

    check("poller privilege split (app CRUD, ingest SELECT)", t_poller_privileges)
    check("DLQ SELECT+INSERT only, views readable", t_dlq_privileges)

    # I. regression: 01-09 intact ------------------------------------------------
    def t_regression():
        cur = admin.cursor()
        for t in ("organizations", "sites", "devices", "credentials", "poll_jobs",
                  "events", "alerts", "notification_outbox", "discovery_runs",
                  "users", "audit_log"):
            n = q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename=%s", (t,))[0]
            assert n == 1, f"{t} missing"
        for tg in ("trg_poll_jobs_terminal_guard", "trg_user_roles_org", "trg_audit_log_no_update"):
            n = q_one(cur, "SELECT count(*) FROM pg_trigger WHERE tgname=%s AND NOT tgisinternal", (tg,))[0]
            assert n == 1, f"{tg} missing"
        n = q_one(cur, "SELECT count(*) FROM pg_proc WHERE proname='notification_outbox_recover'")[0]
        assert n == 1, "notification_outbox_recover() missing"
        n = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num IN "
                       "('01_extensions_roles','02_base','03_inventory','04_credentials','05_jobs_registry',"
                       "'06_hypertables','07_events_alerts','08_discovery_topo','09_users_security')")[0]
        assert n == 9, f"01-09 ledger changed: {n}"

    check("regression: migrations 01-09 intact", t_regression)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
