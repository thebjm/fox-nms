#!/usr/bin/env python3
"""Automated tests for migration 09_users_security. Safe practices only:
- DATABASE_URL from env, never committed.
- All value interpolation via psycopg %s params (no f-string SQL).
- Disposable test DB only.
- Locked decisions: Gate-A email/CITEXT/Option-B, Gate-B global/per-org
  roles + partial uniques, Gate-C config:write only, Gates D/E hash-only,
  Gate-F append-only + NULL-org, Gate-G wildcard (no GUC), Gate-H seeds,
  Gate-I no cleanup, alert_acks.acked_by completion (SET NULL, no trigger).
"""
import os
import sys
import threading
import uuid

import psycopg
from psycopg import errors as pgerr
from psycopg import sql

DBURL = os.environ.get("DATABASE_URL")
if not DBURL:
    print("DATABASE_URL must be set", file=sys.stderr)
    sys.exit(2)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stage11_guard import enforce as _stage11_enforce  # noqa: E402
from tenant_harness import (  # noqa: E402
    API_ROLE,
    WORKER_ROLE,
    admin_cursor,
    provision_org,
    raw_cursor,
    tenant_cursor,
)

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
TABLES_09 = ("users", "roles", "permissions", "role_permissions", "user_roles",
             "sessions", "api_tokens", "audit_log")

with psycopg.connect(DBURL, autocommit=True) as admin:
    # A. critical objects ------------------------------------------------
    def t_tables():
        cur = admin.cursor()
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN "
                    "('users','roles','permissions','role_permissions','user_roles',"
                    "'sessions','api_tokens','audit_log')")
        got = {r[0] for r in cur.fetchall()}
        assert len(got) == 8, f"missing tables: {got}"

    def t_version():
        row = q_one(admin.cursor(), "SELECT count(*) FROM schema_migrations WHERE version_num = '09_users_security'")
        assert row[0] == 1, "09_users_security not recorded"

    def t_triggers():
        cur = admin.cursor()
        for tg in ("trg_user_roles_org", "trg_audit_log_no_update"):
            n = q_one(cur, "SELECT count(*) FROM pg_trigger WHERE tgname=%s AND NOT tgisinternal", (tg,))[0]
            assert n == 1, f"{tg} missing"
        n = q_one(cur, "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                       "WHERE c.relname IN ('users','roles','permissions','role_permissions','user_roles',"
                       "'sessions','api_tokens','audit_log') AND NOT t.tgisinternal")[0]
        assert n == 2, f"exactly two triggers expected, found {n}"

    def t_seeds():
        cur = admin.cursor()
        rows = sorted(r[0] for r in cur.execute(
            "SELECT name FROM roles WHERE org_id IS NULL ORDER BY 1").fetchall())
        assert rows == ['admin', 'operator', 'viewer'], rows
        names = [r[0] for r in cur.execute("SELECT name FROM permissions ORDER BY 1").fetchall()]
        assert names == ['config:write'], names

    def t_acked_fk():
        row = q_one(admin.cursor(), "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                                    "WHERE conname='alert_acks_acked_by_fk'")
        assert row is not None and "REFERENCES users(id)" in row[0] and "SET NULL" in row[0], row

    def t_no_guc():
        cur = admin.cursor()
        cur.execute("SELECT proname FROM pg_proc p WHERE pronamespace='public'::regnamespace "
                    "AND prosrc LIKE '%%current_setting%%' "
                    "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=p.oid AND d.deptype='e')")
        assert cur.fetchall() == [], "GUC-based mechanism present"

    check("09 tables exist", t_tables)
    check("09 version recorded", t_version)
    check("exactly two triggers", t_triggers)
    check("locked seeds present", t_seeds)
    check("acked_by FK completed", t_acked_fk)
    check("no GUC mechanism", t_no_guc)

    # Seed orgs/sites ------------------------------------------------------
    org_id = uuid.uuid4()
    org2_id = uuid.uuid4()
    with admin.cursor() as cur:
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org_id), f"u09-org-{UID}", f"u09-org-{UID}"))
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org2_id), f"u09-org2-{UID}", f"u09-org2-{UID}"))
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org_id), f"u09-site-{UID}", f"u09-site-{UID}"))
        site_id = cur.fetchone()[0]
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org2_id), f"u09-site2-{UID}", f"u09-site2-{UID}"))
        site2_id = cur.fetchone()[0]
        cur.execute("INSERT INTO users (org_id, email, password_hash, display_name) VALUES (%s,%s,%s,%s) RETURNING id",
                    (str(org_id), f"op-{UID}@example.com", "$argon2id$v=19$m=1,t=1,p=1$c2FsdA$h", "Op"))
        uA_id = cur.fetchone()[0]
        cur.execute("INSERT INTO users (org_id, email, password_hash) VALUES (%s,%s,%s) RETURNING id",
                    (str(org2_id), f"other-{UID}@example.com", "$argon2id$v=19$m=1,t=1,p=1$c2FsdA$h2"))
        uB_id = cur.fetchone()[0]
        cur.execute("INSERT INTO users (org_id, email, password_hash, is_superadmin) VALUES (NULL,%s,%s,true) RETURNING id",
                    (f"root-{UID}@example.com", "$argon2id$v=19$m=1,t=1,p=1$c2FsdA$h3"))
        uS_id = cur.fetchone()[0]
        cur.execute("INSERT INTO roles (org_id, name) VALUES (%s,%s) RETURNING id",
                    (str(org_id), f"auditor-{UID}"))
        rAud_id = cur.fetchone()[0]
        rAdmin_id = q_one(cur, "SELECT id FROM roles WHERE org_id IS NULL AND name='admin'")[0]

    # B. users Gate A --------------------------------------------------------
    def t_citext_global():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO users (org_id, email, password_hash) VALUES (%s,%s,%s)",
                            (str(org2_id), f"OP-{UID}@EXAMPLE.COM", "$argon2id$h"))
                dup = False
            except pgerr.UniqueViolation:
                dup = True
            assert dup, "case-variant duplicate accepted"

    def t_email_race():
        barrier = threading.Barrier(3)
        outcomes = []

        def racer():
            with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
                barrier.wait(10)
                try:
                    cur.execute("INSERT INTO users (org_id, email, password_hash) VALUES (%s,%s,%s)",
                                (str(org_id), f"race-{UID}@example.com", "$argon2id$h"))
                    outcomes.append("ok")
                except pgerr.UniqueViolation:
                    outcomes.append("dup")

        ths = [threading.Thread(target=racer) for _ in range(2)]
        for th in ths:
            th.start()
        barrier.wait(10)
        for th in ths:
            th.join(20)
        assert sorted(outcomes) == ["dup", "ok"], outcomes

    def t_option_b_matrix():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for org, flag, mail, ok, label in [
                (str(org_id), False, f"m1-{UID}@e.com", True, "org,false"),
                (None, True, f"m2-{UID}@e.com", True, "NULL,true"),
                (None, False, f"m3-{UID}@e.com", False, "NULL,false"),
                (str(org_id), True, f"m4-{UID}@e.com", False, "org,true"),
            ]:
                try:
                    cur.execute("INSERT INTO users (org_id, email, password_hash, is_superadmin) "
                                "VALUES (%s,%s,%s,%s)", (org, mail, "$argon2id$h", flag))
                    good = True
                except pgerr.CheckViolation:
                    good = False
                assert good == ok, label

    def t_no_username_no_plaintext():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cols = [r[0] for r in cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='users'").fetchall()]
            assert "username" not in cols, cols
            assert not any(x in ("token", "secret", "plaintext") for x in cols), cols

    def t_org_cascade_and_retention():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO users (org_id, email, password_hash, is_active) VALUES (%s,%s,%s,false) RETURNING id",
                        (str(org_id), f"dis-{UID}@e.com", "$argon2id$h"))
            du = cur.fetchone()[0]
            cur.execute("INSERT INTO user_roles (org_id, user_id, role_id) VALUES (%s,%s,%s)",
                        (str(org_id), str(du), str(rAdmin_id)))
            od = uuid.uuid4()
            cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
                        (str(od), f"del-{UID}", f"del-{UID}"))
            cur.execute("INSERT INTO users (org_id, email, password_hash) VALUES (%s,%s,%s)",
                        (str(od), f"gone-{UID}@e.com", "$argon2id$h"))
            cur.execute("DELETE FROM organizations WHERE id=%s", (str(od),))
            n = q_one(cur, "SELECT count(*) FROM users WHERE email=%s", (f"gone-{UID}@e.com",))[0]
            assert n == 0, "org delete did not cascade users"

    # C. roles/grants Gate B ---------------------------------------------------
    def t_role_uniques():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO roles (org_id, name) VALUES (NULL,'admin')")
                dup = False
            except pgerr.UniqueViolation:
                dup = True
            assert dup, "duplicate global admin accepted"

    def t_grant_matrix():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO user_roles (org_id, user_id, role_id) VALUES (%s,%s,%s)",
                        (str(org_id), str(uA_id), str(rAdmin_id)))
            cur.execute("INSERT INTO user_roles (org_id, user_id, role_id, site_id) VALUES (%s,%s,%s,%s)",
                        (str(org_id), str(uA_id), str(rAdmin_id), str(site_id)))
            rB = q_one(cur, "INSERT INTO roles (org_id, name) VALUES (%s,%s) RETURNING id",
                       (str(org2_id), f"opsB-{UID}"))[0]
            for org, user, role, site, label in [
                (str(org_id), str(uA_id), str(rB), None, "xo-role"),
                (str(org_id), str(uB_id), str(rAdmin_id), None, "xo-user"),
                (str(org_id), str(uA_id), str(rAdmin_id), str(site2_id), "xo-site"),
            ]:
                try:
                    cur.execute("INSERT INTO user_roles (org_id, user_id, role_id, site_id) "
                                "VALUES (%s,%s,%s,%s)", (org, user, role, site))
                    bad = False
                except pgerr.RaiseException as e:
                    bad = "cross-org" in str(e)
                assert bad, f"{label} accepted"
            for dup_sql, params, label in [
                ("INSERT INTO user_roles (org_id, user_id, role_id) VALUES (%s,%s,%s)",
                 (str(org_id), str(uA_id), str(rAdmin_id)), "dup-orgwide"),
                ("INSERT INTO user_roles (org_id, user_id, role_id, site_id) VALUES (%s,%s,%s,%s)",
                 (str(org_id), str(uA_id), str(rAdmin_id), str(site_id)), "dup-scoped"),
            ]:
                try:
                    cur.execute(dup_sql, params)
                    dup = False
                except pgerr.UniqueViolation:
                    dup = True
                assert dup, f"{label} accepted"
            cur.execute("INSERT INTO user_roles (org_id, user_id, role_id, site_id) VALUES (%s,%s,%s,%s)",
                        (str(org_id), str(uS_id), str(rAdmin_id), str(site_id)))

    def t_grant_race_and_lock():
        barrier = threading.Barrier(3)
        outcomes = []

        def gracer():
            with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
                barrier.wait(10)
                try:
                    cur.execute("INSERT INTO user_roles (org_id, user_id, role_id) VALUES (%s,%s,%s)",
                                (str(org2_id), str(uB_id), str(rAdmin_id)))
                    outcomes.append("ok")
                except pgerr.UniqueViolation:
                    outcomes.append("dup")

        ths = [threading.Thread(target=gracer) for _ in range(2)]
        for th in ths:
            th.start()
        barrier.wait(10)
        for th in ths:
            th.join(20)
        assert sorted(outcomes) == ["dup", "ok"], outcomes
        ca = psycopg.connect(DBURL, autocommit=False)
        cb = psycopg.connect(DBURL, autocommit=True)
        try:
            ca.cursor().execute("INSERT INTO user_roles (org_id, user_id, role_id) VALUES (%s,%s,%s)",
                                (str(org_id), str(uA_id), str(rAud_id)))
            cb.cursor().execute("SET lock_timeout='3s'")
            try:
                cb.cursor().execute("DELETE FROM roles WHERE id=%s", (str(rAud_id),))
                blocked = False
            except pgerr.LockNotAvailable:
                blocked = True
            assert blocked, "uncommitted grant did not block role DELETE"
        finally:
            ca.rollback()
            ca.close()
            cb.close()

    def t_grant_cascades():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id=%s", (str(uB_id),))
            n = q_one(cur, "SELECT count(*) FROM user_roles WHERE user_id=%s", (str(uB_id),))[0]
            assert n == 0, "user delete did not cascade grants"
            s = q_one(cur, "INSERT INTO sites (org_id, name, slug) VALUES (%s,%s,%s) RETURNING id",
                      (str(org_id), f"sC-{UID}", f"sC-{UID}"))[0]
            cur.execute("INSERT INTO user_roles (org_id, user_id, role_id, site_id) VALUES (%s,%s,%s,%s)",
                        (str(org_id), str(uA_id), str(rAdmin_id), str(s)))
            cur.execute("DELETE FROM sites WHERE id=%s", (str(s),))
            n = q_one(cur, "SELECT count(*) FROM user_roles WHERE site_id=%s", (str(s),))[0]
            m = q_one(cur, "SELECT count(*) FROM user_roles WHERE user_id=%s AND site_id IS NULL",
                      (str(uA_id),))[0]
            assert (n, m) == (0, 1), f"site cascade wrong: {(n, m)}"

    # D. sessions ------------------------------------------------------------------
    def t_sessions():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            s1 = q_one(cur, "INSERT INTO sessions (user_id, refresh_hash, expires_at) "
                            "VALUES (%s,%s,now()+INTERVAL '7 days') RETURNING id",
                       (str(uA_id), "aa" * 32))[0]
            for bad, params, exc, label in [
                ("INSERT INTO sessions (user_id, refresh_hash, expires_at) VALUES (%s,%s,now()+INTERVAL '7 days')",
                 (str(uA_id), "aa" * 32), pgerr.UniqueViolation, "dup-hash"),
                ("INSERT INTO sessions (user_id, refresh_hash, expires_at) VALUES (%s,%s,now()-INTERVAL '1 hour')",
                 (str(uA_id), "bb" * 32), pgerr.CheckViolation, "bad-expiry"),
                ("INSERT INTO sessions (user_id, refresh_hash, expires_at, revoked_at) "
                 "VALUES (%s,%s,now()+INTERVAL '7 days',now()-INTERVAL '2 days')",
                 (str(uA_id), "cc" * 32), pgerr.CheckViolation, "bad-revoked"),
            ]:
                try:
                    cur.execute(bad, params)
                except exc:
                    pass
                else:
                    raise AssertionError(f"{label} accepted")
            cur.execute("UPDATE sessions SET revoked_at=now() WHERE id=%s", (str(s1),))
            cur.execute("INSERT INTO sessions (user_id, refresh_hash, expires_at) VALUES (%s,%s,now()+INTERVAL '7 days')",
                        (str(uA_id), "dd" * 32))
            cur.execute("INSERT INTO sessions (user_id, refresh_hash, expires_at) VALUES (%s,%s,now()+INTERVAL '7 days')",
                        (str(uA_id), "ee" * 32))

    # E. tokens ----------------------------------------------------------------------
    def t_tokens():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            row = q_one(cur, "INSERT INTO api_tokens (user_id, prefix, token_hash, scopes) "
                             "VALUES (%s,%s,%s,%s) RETURNING scopes",
                        (str(uA_id), f"prefA-{UID}", "ff" * 32, ["alerts:read"]))
            assert list(row[0]) == ["alerts:read"], row
            row = q_one(cur, "INSERT INTO api_tokens (user_id, prefix, token_hash) VALUES (%s,%s,%s) RETURNING scopes",
                        (str(uA_id), f"prefB-{UID}", "ab" * 32))
            assert list(row[0]) == [], row
            for bad, params, exc, label in [
                ("INSERT INTO api_tokens (user_id, prefix, token_hash) VALUES (%s,%s,%s)",
                 (str(uA_id), f"prefA-{UID}", "cd" * 32), pgerr.UniqueViolation, "dup-prefix"),
                ("INSERT INTO api_tokens (user_id, prefix, token_hash) VALUES (%s,%s,%s)",
                 (str(uA_id), f"prefC-{UID}", "ff" * 32), pgerr.UniqueViolation, "dup-hash"),
                ("INSERT INTO api_tokens (user_id, prefix, token_hash, revoked_at) VALUES (%s,%s,%s,now()-INTERVAL '2 days')",
                 (str(uA_id), f"prefD-{UID}", "ef" * 32), pgerr.CheckViolation, "bad-revoked"),
            ]:
                try:
                    cur.execute(bad, params)
                except exc:
                    pass
                else:
                    raise AssertionError(f"{label} accepted")
            cols = [r[0] for r in cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='api_tokens'").fetchall()]
            assert "token_hash" in cols and not any(x in ("token", "secret", "plaintext") for x in cols), cols

    def t_token_race_and_cascade():
        barrier = threading.Barrier(3)
        outcomes = []

        def tracer():
            with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
                barrier.wait(10)
                try:
                    cur.execute("INSERT INTO api_tokens (user_id, prefix, token_hash) VALUES (%s,%s,%s)",
                                (str(uA_id), f"rp-{UID}", "12" * 32))
                    outcomes.append("ok")
                except pgerr.UniqueViolation:
                    outcomes.append("dup")

        ths = [threading.Thread(target=tracer) for _ in range(2)]
        for th in ths:
            th.start()
        barrier.wait(10)
        for th in ths:
            th.join(20)
        assert sorted(outcomes) == ["dup", "ok"], outcomes
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id=%s", (str(uS_id),))
            n = q_one(cur, "SELECT count(*) FROM api_tokens WHERE user_id=%s", (str(uS_id),))[0]
            m = q_one(cur, "SELECT count(*) FROM sessions WHERE user_id=%s", (str(uS_id),))[0]
            assert (n, m) == (0, 0), "user delete did not cascade tokens+sessions"

    # F. audit -------------------------------------------------------------------------
    def t_audit_forms():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
                        "VALUES (%s,%s,%s,%s,%s)", (str(org_id), f"op-{UID}@example.com", "device.update", "device", "x"))
            cur.execute("INSERT INTO audit_log (actor, action, object_type, object_id, worker_id) "
                        "VALUES (%s,%s,%s,%s,%s)", ("worker:s:1", "jobs.lease", "credential", "y", "w1"))
            cur.execute("INSERT INTO audit_log (actor, action, object_type, object_id) "
                        "VALUES ('system','rbac.grant','user_roles','z')")

    def t_audit_append_only():
        with admin_cursor() as cur:
            provision_org(cur, org_id, (site_id,))
            cur.execute("INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
                        "VALUES (%s,'nms','x','t',%s)", (str(org_id), f"aao-{UID}"))
        for role, site in ((API_ROLE, None), (WORKER_ROLE, site_id)):
            with tenant_cursor(role, org_id, site) as cur:
                cur.execute("INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
                            "VALUES (%s,%s,'a','o','2')", (str(org_id), role))
                try:
                    cur.execute("UPDATE audit_log SET action='x' WHERE object_id=%s", (f"aao-{UID}",))
                    up = False
                except (pgerr.RaiseException, pgerr.InsufficientPrivilege):
                    up = True
                assert up, f"{role} UPDATE not blocked"
        for role, site in ((API_ROLE, None), (WORKER_ROLE, site_id)):
            with tenant_cursor(role, org_id, site) as cur:
                try:
                    cur.execute("DELETE FROM audit_log WHERE object_id=%s", (f"aao-{UID}",))
                    dele = False
                except (pgerr.RaiseException, pgerr.InsufficientPrivilege):
                    dele = True
                assert dele, f"{role} DELETE not blocked"
        with admin_cursor() as cur:
            for stmt, params in (
                ("UPDATE audit_log SET action='owned' WHERE object_id=%s", (f"aao-{UID}",)),
                ("DELETE FROM audit_log WHERE object_id=%s", (f"aao-{UID}",)),
            ):
                try:
                    cur.execute(stmt, params)
                    blocked = False
                except pgerr.RaiseException:
                    blocked = True
                assert blocked, "owner bypassed append-only"

    # G. acked_by completion --------------------------------------------------------------
    def t_acked_completion():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            al = q_one(cur, "INSERT INTO alerts (org_id, site_id, status, severity) "
                            "VALUES (%s,%s,'firing','major') RETURNING id", (str(org_id), str(site_id)))[0]
            au = q_one(cur, "INSERT INTO users (org_id, email, password_hash) VALUES (%s,%s,%s) RETURNING id",
                       (str(org_id), f"acker-{UID}@e.com", "$argon2id$h"))[0]
            cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, acked_by) VALUES (%s,%s,%s,%s)",
                        (str(org_id), str(site_id), str(al), str(au)))
            cur.execute("UPDATE alert_acks SET revoked_at=now() WHERE alert_id=%s AND revoked_at IS NULL", (str(al),))
            cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, acked_by) VALUES (%s,%s,%s,NULL)",
                        (str(org_id), str(site_id), str(al)))
            # clear the active slot so the FK (not the one-active unique) arbitrates the dangling probe
            cur.execute("UPDATE alert_acks SET revoked_at=now() WHERE alert_id=%s AND revoked_at IS NULL", (str(al),))
            try:
                cur.execute("INSERT INTO alert_acks (org_id, site_id, alert_id, acked_by) VALUES (%s,%s,%s,%s)",
                            (str(org_id), str(site_id), str(al), str(uuid.uuid4())))
                dang = False
            except pgerr.ForeignKeyViolation:
                dang = True
            assert dang, "dangling user accepted"
            cur.execute("DELETE FROM users WHERE id=%s", (str(au),))
            row = q_one(cur, "SELECT acked_by FROM alert_acks WHERE alert_id=%s AND acked_by IS NOT NULL", (str(al),))
            n = q_one(cur, "SELECT count(*) FROM alert_acks WHERE alert_id=%s", (str(al),))[0]
            assert row is None and n == 2, f"user delete must SET NULL, rows kept: {(row, n)}"
            n = q_one(cur, "SELECT count(*) FROM pg_trigger WHERE tgrelid='alert_acks'::regclass AND NOT tgisinternal")[0]
            assert n == 0, "tenant trigger added on alert_acks"

    for name, fn in [
        ("CITEXT global uniqueness", t_citext_global),
        ("email duplicate race", t_email_race),
        ("Option-B user matrix", t_option_b_matrix),
        ("no username / no plaintext cols", t_no_username_no_plaintext),
        ("org CASCADE + disabled retention", t_org_cascade_and_retention),
        ("duplicate global/org role names", t_role_uniques),
        ("grant tenant matrix + wildcard", t_grant_matrix),
        ("grant race + FOR KEY SHARE lock", t_grant_race_and_lock),
        ("grant cascade matrix", t_grant_cascades),
        ("sessions lifecycle + non-enforced rotation", t_sessions),
        ("tokens lifecycle + no-plaintext", t_tokens),
        ("token race + user cascade", t_token_race_and_cascade),
        ("audit human/worker/system forms", t_audit_forms),
        ("audit append-only all roles+owner", t_audit_append_only),
        ("acked_by completion + SET NULL", t_acked_completion),
    ]:
        check(name, fn)

    # H. grants (least-privilege matrix) -----------------------------------------------------
    def t_least_privilege():
        def denied(cur, stmt, params=None):
            cur.execute("SAVEPOINT sp_lp")
            try:
                cur.execute(stmt, params)
            except pgerr.InsufficientPrivilege:
                cur.execute("ROLLBACK TO SAVEPOINT sp_lp")
                return True
            finally:
                cur.execute("RELEASE SAVEPOINT sp_lp")
            return False

        with admin_cursor() as cur:
            provision_org(cur, org_id, (site_id,))
        with tenant_cursor(API_ROLE, org_id) as cur:
            cur.execute("SELECT id, email FROM users LIMIT 1")
            cur.fetchall()
            assert denied(cur, "SELECT password_hash FROM users LIMIT 1"), "app_role can SELECT password_hash"
            cur.execute("INSERT INTO sessions (user_id, refresh_hash, expires_at) VALUES (%s,%s,now()+INTERVAL '7 days')",
                        (str(uA_id), "zz" * 32))
            assert denied(cur, "SELECT refresh_hash FROM sessions LIMIT 1"), "app_role can SELECT refresh_hash"
            cur.execute("INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
                        "VALUES (%s,'nms_api','g','o','1')", (str(org_id),))
        with raw_cursor(WORKER_ROLE) as cur:
            try:
                cur.execute("SELECT id, email FROM users LIMIT 1")
                u_sel = False
            except pgerr.InsufficientPrivilege:
                u_sel = True
            assert u_sel, "svc_ingest can SELECT users (Stage 11 locks auth tables to app_role)"
            try:
                cur.execute("INSERT INTO users (org_id, email, password_hash) VALUES (%s,%s,%s)",
                            (str(org_id), f"svc-{UID}@e.com", "$argon2id$h"))
                w = False
            except pgerr.InsufficientPrivilege:
                w = True
            assert w, "svc_ingest can INSERT users"
            try:
                cur.execute("SELECT count(*) FROM sessions")
                cur.fetchone()
                s = False
            except pgerr.InsufficientPrivilege:
                s = True
            assert s, "svc_ingest can read sessions"
            cur.execute("SELECT count(*) FROM roles")
            cur.fetchone()

    check("least-privilege grant matrix", t_least_privilege)

    # I. seeds + deferrals ----------------------------------------------------------------------
    def t_seeds_stable():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for rn in ("admin", "operator", "viewer"):
                cur.execute("INSERT INTO roles (org_id, name) VALUES (NULL,%s) ON CONFLICT DO NOTHING", (rn,))
                assert cur.rowcount == 0, f"reseed {rn} inserted"
            cur.execute("INSERT INTO permissions (name) VALUES ('config:write') ON CONFLICT (name) DO NOTHING")
            assert cur.rowcount == 0, "reseed config:write inserted"

    def t_deferrals_intact():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            assert q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' "
                              "AND tablename='metric_defs'")[0] == 0, "metric_defs placeholder created"
            has10 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='10_ops'")[0] == 1
            for t in ("pollers", "dlq_entries"):
                n10 = q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename=%s",
                            (t,))[0]
                assert (n10 == 1) == has10, f"{t} presence must follow 10 applied={has10}"
            nvw = q_one(cur, "SELECT count(*) FROM pg_views WHERE schemaname='public' "
                             "AND viewname='worker_sites'")[0]
            assert (nvw == 1) == has10, f"worker_sites presence must follow 10 applied={has10}"
            has11 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='11_rls'")[0] == 1
            n11 = q_one(cur, "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                             "WHERE n.nspname='app_tenant' AND p.proname='set_tenant'")[0]
            assert (n11 == 1) == has11, f"set_tenant presence must follow 11 applied={has11}"
            n11 = q_one(cur, "SELECT count(*) FROM pg_policies WHERE schemaname='public'")[0]
            assert (n11 > 0) == has11, f"RLS policy presence must follow 11 applied={has11}"
            n = q_one(cur, "SELECT count(*) FROM timescaledb_information.hypertables "
                           "WHERE hypertable_schema='public'")[0]
            assert n == 5, f"hypertables changed: {n}"
            n = q_one(cur, "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' "
                           "AND table_name IN ('users','roles','permissions','role_permissions','user_roles',"
                           "'sessions','api_tokens','audit_log') AND data_type='bytea'")[0]
            assert n == 0, "09 tables must hold no secret bytes"
            cur.execute("SELECT proname FROM pg_proc p WHERE pronamespace='public'::regnamespace "
                        "AND (proname ILIKE '%sweep%' OR proname ILIKE '%cleanup%' OR proname ILIKE '%ttl%') "
                        "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=p.oid AND d.deptype='e')")
            assert cur.fetchall() == [], "cleanup function invented"

    check("seeds rerun-stable", t_seeds_stable)
    check("deferrals intact", t_deferrals_intact)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
