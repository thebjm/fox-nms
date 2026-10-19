#!/usr/bin/env python3
"""Automated tests for migration 05_jobs_registry. Safe practices only:
- DATABASE_URL from env, never committed.
- All value interpolation via psycopg %s params (no f-string SQL).
- Disposable test DB only.
- metric_defs is intentionally deferred (Decision 5): its absence is expected.
"""
import os
import sys
import threading
import uuid

import psycopg
from psycopg import sql

DBURL = os.environ.get("DATABASE_URL")
if not DBURL:
    print("DATABASE_URL must be set", file=sys.stderr)
    sys.exit(2)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stage11_guard import enforce as _stage11_enforce  # noqa: E402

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

with psycopg.connect(DBURL, autocommit=True) as admin:
    # A. critical objects ------------------------------------------------
    def t_tables():
        cur = admin.cursor()
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN "
            "('poll_schedules','poll_jobs','poll_results','ingest_idempotency','log_ingest_keys')"
        )
        got = {r[0] for r in cur.fetchall()}
        assert len(got) == 5, f"missing tables: {got}"

    def t_version():
        row = q_one(admin.cursor(), "SELECT count(*) FROM schema_migrations WHERE version_num = '05_jobs_registry'")
        assert row[0] == 1, "05_jobs_registry not recorded"

    def t_metric_defs_deferred():
        cur = admin.cursor()
        cur.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename='metric_defs'")
        assert cur.fetchone()[0] == 0, "metric_defs must remain deferred (no placeholder)"

    check("05 tables exist", t_tables)
    check("05 version recorded", t_version)
    check("metric_defs deferred (absent as decided)", t_metric_defs_deferred)

    # Seed orgs/sites/profiles/devices ------------------------------------
    org_id = uuid.uuid4()
    org2_id = uuid.uuid4()
    with admin.cursor() as cur:
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)", (str(org_id), f"j05-org-{UID}", f"j05-org-{UID}"))
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)", (str(org2_id), f"j05-org2-{UID}", f"j05-org2-{UID}"))
        cur.execute(
            "INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
            (str(org_id), f"j05-site-{UID}", f"j05-site-{UID}"),
        )
        site_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
            (str(org2_id), f"j05-site2-{UID}", f"j05-site2-{UID}"),
        )
        site2_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO monitoring_profiles (org_id, name, kind, interval_sec) VALUES (%s, %s, 'snmp_network', 300) RETURNING id",
            (str(org_id), f"j05-prof-{UID}"),
        )
        prof_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO monitoring_profiles (org_id, name, kind, interval_sec) VALUES (%s, %s, 'snmp_network', 300) RETURNING id",
            (str(org2_id), f"j05-prof2-{UID}"),
        )
        prof2_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
            "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
            (str(org_id), str(site_id), f"j05-dev-{UID}", "10.98.0.1"),
        )
        dev_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
            "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
            (str(org2_id), str(site2_id), f"j05-dev2-{UID}", "10.98.0.2"),
        )
        dev2_id = cur.fetchone()[0]

    def new_job(suffix, org= None, site=None, dev=None, prof=None):
        org = org or org_id
        site = site or site_id
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(
                cur,
                "INSERT INTO poll_jobs (org_id, site_id, device_id, profile_id, cycle_at, idempotency_key) "
                "VALUES (%s, %s, %s, %s, now(), %s) RETURNING job_id",
                (str(org), str(site), str(dev) if dev else None, str(prof) if prof else None, f"j05key-{UID}-{suffix}"),
            )[0]

    CLAIM = (
        "UPDATE poll_jobs SET status='leased', lease_token=gen_random_uuid(), lease_seq=lease_seq+1, "
        "leased_by=%s, leased_at=now(), attempts=attempts+1 "
        "WHERE job_id=%s AND status='queued' RETURNING lease_token, lease_seq"
    )
    COMPLETE_4PART = (
        "UPDATE poll_jobs SET status='done' WHERE job_id=%s AND status='leased' AND lease_token=%s AND lease_seq=%s"
    )

    # B. claim single winner (concurrent) -----------------------------------
    def t_claim_single_winner():
        jid = new_job("race", dev=dev_id, prof=prof_id)
        barrier = threading.Barrier(3)
        outcomes = []

        def claimant(tag):
            with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
                barrier.wait(10)
                cur.execute(CLAIM, (tag, str(jid)))
                outcomes.append(cur.fetchall())

        ths = [threading.Thread(target=claimant, args=(f"w-{UID}-{i}",)) for i in range(2)]
        for th in ths:
            th.start()
        barrier.wait(10)
        for th in ths:
            th.join(15)
        winners = [o for o in outcomes if len(o) == 1]
        losers = [o for o in outcomes if len(o) == 0]
        assert len(winners) == 1 and len(losers) == 1, f"expected 1 winner/1 loser, got {outcomes}"
        tok, seq = winners[0][0]
        assert tok is not None and seq == 1, f"unexpected fencing values {winners[0][0]}"

    # C. fencing: 4-part complete, stale token/seq rejected ------------------
    def t_complete_4part_ok():
        jid = new_job("fin-ok", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(CLAIM, (f"w-{UID}", str(jid)))
            tok, seq = cur.fetchone()
            cur.execute(COMPLETE_4PART, (str(jid), str(tok), seq))
            assert cur.rowcount == 1, f"valid 4-part complete updated {cur.rowcount} rows"
            assert q_one(cur, "SELECT status FROM poll_jobs WHERE job_id=%s", (str(jid),))[0] == "done"

    def t_stale_token_rejected():
        jid = new_job("stale-tok", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(CLAIM, ("w-a", str(jid)))
            tok1, seq1 = cur.fetchone()
            # Simulate loss + reclaim + re-claim by a second worker.
            cur.execute("UPDATE poll_jobs SET leased_at = now() - INTERVAL '10 minutes' WHERE job_id=%s", (str(jid),))
            cur.execute(
                "UPDATE poll_jobs SET status='queued', leased_by=NULL, leased_at=NULL "
                "WHERE status='leased' AND leased_at < now() - INTERVAL '5 minutes'"
            )
            cur.execute(CLAIM, ("w-b", str(jid)))
            tok2, seq2 = cur.fetchone()
            assert (str(tok1), seq1) != (str(tok2), seq2), "re-claim must rotate fencing"
            cur.execute(COMPLETE_4PART, (str(jid), str(tok1), seq1))
            assert cur.rowcount == 0, "stale token/seq complete must update 0 rows"

    def t_stale_seq_rejected():
        jid = new_job("stale-seq", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(CLAIM, ("w-a", str(jid)))
            tok, seq = cur.fetchone()
            cur.execute(COMPLETE_4PART, (str(jid), str(tok), seq + 99))
            assert cur.rowcount == 0, "wrong lease_seq complete must update 0 rows"
            cur.execute(COMPLETE_4PART, (str(jid), str(tok), seq))
            assert cur.rowcount == 1, "correct token+seq must complete"

    def t_complete_requires_leased():
        jid = new_job("not-leased", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(COMPLETE_4PART, (str(jid), str(uuid.uuid4()), 0))
            assert cur.rowcount == 0, "complete on queued job must update 0 rows"

    # D. reclaim + attempts ---------------------------------------------------
    def t_reclaim_stale():
        jid = new_job("reclaim", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(CLAIM, ("w-old", str(jid)))
            cur.fetchone()
            cur.execute("UPDATE poll_jobs SET leased_at = now() - INTERVAL '10 minutes' WHERE job_id=%s", (str(jid),))
            cur.execute(
                "UPDATE poll_jobs SET status='queued', leased_by=NULL, leased_at=NULL "
                "WHERE status='leased' AND leased_at < now() - INTERVAL '5 minutes'"
            )
            assert q_one(cur, "SELECT status FROM poll_jobs WHERE job_id=%s", (str(jid),))[0] == "queued"
            jid2 = new_job("reclaim-fresh", dev=dev_id, prof=prof_id)
            cur.execute(CLAIM, ("w-x", str(jid2)))
            cur.fetchone()
            cur.execute(
                "UPDATE poll_jobs SET status='queued', leased_by=NULL, leased_at=NULL "
                "WHERE status='leased' AND leased_at < now() - INTERVAL '5 minutes'"
            )
            assert q_one(cur, "SELECT status FROM poll_jobs WHERE job_id=%s", (str(jid2),))[0] == "leased"

    def t_attempts_increment():
        jid = new_job("attempts", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            assert q_one(cur, "SELECT attempts FROM poll_jobs WHERE job_id=%s", (str(jid),))[0] == 0
            cur.execute(CLAIM, ("w-1", str(jid)))
            cur.fetchone()
            assert q_one(cur, "SELECT attempts FROM poll_jobs WHERE job_id=%s", (str(jid),))[0] == 1

    # E. terminal immutability + result_summary write-once --------------------
    def t_terminal_immutable():
        jid = new_job("terminal", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(CLAIM, ("w-t", str(jid)))
            tok, seq = cur.fetchone()
            cur.execute(COMPLETE_4PART, (str(jid), str(tok), seq))
            assert cur.rowcount == 1
            try:
                cur.execute("UPDATE poll_jobs SET status='queued' WHERE job_id=%s", (str(jid),))
            except psycopg.errors.RaiseException:
                pass
            else:
                raise AssertionError("terminal status change allowed")
            cur.execute("UPDATE poll_jobs SET result_summary=%s WHERE job_id=%s", ("first", str(jid)))
            try:
                cur.execute("UPDATE poll_jobs SET result_summary=%s WHERE job_id=%s", ("second", str(jid)))
            except psycopg.errors.RaiseException:
                pass
            else:
                raise AssertionError("second result_summary write allowed")
            try:
                cur.execute("UPDATE poll_jobs SET leased_by='x' WHERE job_id=%s", (str(jid),))
            except psycopg.errors.RaiseException:
                pass
            else:
                raise AssertionError("terminal non-summary change allowed")
            try:
                cur.execute("DELETE FROM poll_jobs WHERE job_id=%s", (str(jid),))
            except psycopg.errors.RaiseException:
                pass
            else:
                raise AssertionError("terminal DELETE allowed")

    # F. tenant isolation ------------------------------------------------------
    def t_cross_org_device_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO poll_jobs (org_id, site_id, device_id, cycle_at, idempotency_key) "
                    "VALUES (%s,%s,%s,now(),%s)",
                    (str(org_id), str(site_id), str(dev2_id), f"xo-dev-{UID}"),
                )
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org device accepted")

    def t_cross_org_profile_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO poll_jobs (org_id, site_id, device_id, profile_id, cycle_at, idempotency_key) "
                    "VALUES (%s,%s,%s,%s,now(),%s)",
                    (str(org_id), str(site_id), str(dev_id), str(prof2_id), f"xo-prof-{UID}"),
                )
            except psycopg.errors.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org profile accepted")

    def t_schedule_composite():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO poll_schedules (device_id, org_id, site_id, next_poll_at, interval_sec) "
                "VALUES (%s,%s,%s,now(),300)",
                (str(dev_id), str(org_id), str(site_id)),
            )
            try:
                cur.execute(
                    "INSERT INTO poll_schedules (device_id, org_id, site_id, next_poll_at, interval_sec) "
                    "VALUES (%s,%s,%s,now(),300)",
                    (str(dev2_id), str(org_id), str(site_id)),
                )
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org schedule accepted")

    def t_results_composite():
        jid = new_job("res-ok", dev=dev_id, prof=prof_id)
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO poll_results (job_id, org_id, site_id, success, latency_ms, points_written) "
                "VALUES (%s,%s,%s,TRUE,12,100)",
                (str(jid), str(org_id), str(site_id)),
            )
            try:
                cur.execute(
                    "INSERT INTO poll_results (job_id, org_id, site_id, success) VALUES (%s,%s,%s,TRUE)",
                    (str(jid), str(org_id), str(site_id)),
                )
            except psycopg.errors.UniqueViolation:
                pass
            else:
                raise AssertionError("second result for same job accepted")
            jid2 = new_job("res-xo", dev=dev_id, prof=prof_id)
            try:
                cur.execute(
                    "INSERT INTO poll_results (job_id, org_id, site_id, success) VALUES (%s,%s,%s,TRUE)",
                    (str(jid2), str(org2_id), str(site2_id)),
                )
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org result accepted")

    # G. idempotency (G3 atomic-registry pattern) ------------------------------------
    def t_idempotency_replay():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            key = f"idem-{UID}-1"
            cur.execute(
                "INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id, job_id) "
                "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING idempotency_key",
                (key, str(org_id), str(site_id), None),
            )
            assert len(cur.fetchall()) == 1, "first insert must register"
            cur.execute(
                "INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id, job_id) "
                "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING idempotency_key",
                (key, str(org_id), str(site_id), None),
            )
            assert cur.fetchall() == [], "replay must register 0 rows"
            assert q_one(cur, "SELECT count(*) FROM ingest_idempotency WHERE idempotency_key=%s", (key,))[0] == 1

    def t_idempotency_gate_cte():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            key = f"idem-{UID}-gate"
            rows = q_one(
                cur,
                "WITH reg AS (INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id) "
                "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING idempotency_key) "
                "SELECT count(*) FROM reg",
                (key, str(org_id), str(site_id)),
            )[0]
            assert rows == 1, "first gate must open"
            rows = q_one(
                cur,
                "WITH reg AS (INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id) "
                "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING idempotency_key) "
                "SELECT count(*) FROM reg",
                (key, str(org_id), str(site_id)),
            )[0]
            assert rows == 0, "replay gate must stay closed"

    def t_registry_rollback():
        with psycopg.connect(DBURL) as c, c.cursor() as cur:  # txn block
            cur.execute(
                "INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id) VALUES (%s,%s,%s)",
                (f"idem-{UID}-rb", str(org_id), str(site_id)),
            )
            try:
                cur.execute("THIS_IS_NOT_SQL")
            except psycopg.errors.SyntaxError:
                pass
            c.rollback()
        with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
            n = q_one(cur2, "SELECT count(*) FROM ingest_idempotency WHERE idempotency_key=%s", (f"idem-{UID}-rb",))[0]
            assert n == 0, "partial registry row survived rollback"

    def t_ctid_cleanup_ok():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "DELETE FROM ingest_idempotency WHERE ctid IN "
                "(SELECT ctid FROM ingest_idempotency WHERE first_seen < now() - INTERVAL '16 days' LIMIT 10000)"
            )
            cur.execute(
                "DELETE FROM log_ingest_keys WHERE ctid IN "
                "(SELECT ctid FROM log_ingest_keys WHERE first_seen < now() - INTERVAL '31 days' LIMIT 10000)"
            )

    def t_delete_limit_fails():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("DELETE FROM ingest_idempotency WHERE first_seen < now() LIMIT 10")
            except psycopg.errors.SyntaxError:
                pass
            else:
                raise AssertionError("DELETE..LIMIT unexpectedly accepted")

    # H. grants (least privilege intact) -----------------------------------------
    def t_role_grants():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for set_role in ("SET ROLE app_role", "SET ROLE svc_ingest"):
                cur.execute(set_role)
                try:
                    for tbl in ("poll_schedules", "poll_jobs", "poll_results", "ingest_idempotency", "log_ingest_keys"):
                        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(tbl)))
                        cur.fetchone()
                finally:
                    cur.execute("RESET ROLE")
            cur.execute("SET ROLE app_role")
            try:
                cur.execute(
                    "INSERT INTO log_ingest_keys (hash) VALUES (%s) ON CONFLICT DO NOTHING",
                    (f"grant-{UID}",),
                )
            finally:
                cur.execute("RESET ROLE")

    for name, fn in [
        ("claim single winner (concurrent)", t_claim_single_winner),
        ("4-part complete ok", t_complete_4part_ok),
        ("stale token rejected", t_stale_token_rejected),
        ("stale seq rejected", t_stale_seq_rejected),
        ("complete requires leased", t_complete_requires_leased),
        ("stale lease reclaimed, fresh kept", t_reclaim_stale),
        ("attempts increment on claim", t_attempts_increment),
        ("terminal immutable + summary write-once", t_terminal_immutable),
        ("cross-org device rejected", t_cross_org_device_rejected),
        ("cross-org profile rejected", t_cross_org_profile_rejected),
        ("schedule composite FK", t_schedule_composite),
        ("results composite + one-per-job", t_results_composite),
        ("idempotency replay 0 rows", t_idempotency_replay),
        ("idempotency gate CTE", t_idempotency_gate_cte),
        ("registry rollback", t_registry_rollback),
        ("ctid cleanup batches ok", t_ctid_cleanup_ok),
        ("DELETE..LIMIT fails", t_delete_limit_fails),
        ("role grants intact", t_role_grants),
    ]:
        check(name, fn)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
