#!/usr/bin/env python3
"""Stage 11 tests: RLS enforcement, HMAC tenant context, auth hardening.

Runs only against the isolated Stage 11 environment (guard enforced via the
harness import). All role connections use real logins (session_user shape is
part of the contract); tenant writes roll back.
"""
import hashlib
import os
import sys
import uuid
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg import errors as pgerr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tenant_harness import (  # noqa: E402
    API_ROLE,
    TEST_KEY,
    TEST_KEY_HEX,
    WORKER_ROLE,
    admin_cursor,
    api_url,
    assert_context_cleared,
    canonical,
    context_values,
    current_window,
    key_id_for,
    provision_org,
    q_one,
    raw_cursor,
    sign,
    tenant_cursor,
    worker_url,
)

ROOT = Path(__file__).resolve().parents[2]
UID = uuid.uuid4().hex[:8]
ORG_A = str(uuid.uuid4())
ORG_B = str(uuid.uuid4())
SITE_A = str(uuid.uuid4())
SITE_B = str(uuid.uuid4())
STATIC_KEY_ID = "ak-00000000-0000-0000-0000-000000000001"
STATIC_ORG = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
STATIC_WINDOW = 47354814
STATIC_PID = 12345
STATIC_DIGEST = "07687aeda4d0a3b14f479784532a99a911db48ba3f73c75258257773e8593bf7"
HYPERTABLES = ("metric_if", "metric_host", "metric_sensor", "metric_icmp", "log_raw")

PASS, FAIL = 0, 0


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


def seed():
    with admin_cursor() as cur:
        provision_org(cur, ORG_A, (SITE_A,))
        provision_org(cur, ORG_B, (SITE_B,))
        cur.execute(
            "INSERT INTO app_crypto.signing_keys (key_id, org_id, secret, status, revoked_at) "
            "VALUES (%s,%s,%s,'revoked',now()) ON CONFLICT (key_id) DO UPDATE SET status='revoked', revoked_at=now()",
            (f"ak-revoked-{UID}", ORG_A, TEST_KEY),
        )
        cur.execute(
            "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
            "VALUES (%s,%s,%s,%s,'server_linux'), (%s,%s,%s,%s,'server_linux') "
            "ON CONFLICT DO NOTHING",
            (ORG_A, SITE_A, f"h-a-{UID}", "10.99.1.1", ORG_B, SITE_B, f"h-b-{UID}", "10.99.2.1"),
        )
        cur.execute(
            "INSERT INTO metric_host (time, org_id, site_id, device_id, metric, value) "
            "VALUES (now(),%s,%s,gen_random_uuid(),'cpu',1.0)",
            (ORG_A, SITE_A),
        )


def t_static_vector():
    with admin_cursor() as cur:
        canonical_sql = q_one(
            cur,
            "SELECT app_tenant.build_canonical(%s,%s,NULL,%s,%s), "
            "octet_length(pg_catalog.convert_to(app_tenant.build_canonical(%s,%s,NULL,%s,%s),'UTF8'))",
            (STATIC_KEY_ID, STATIC_ORG, STATIC_WINDOW, STATIC_PID,
             STATIC_KEY_ID, STATIC_ORG, STATIC_WINDOW, STATIC_PID),
        )
    expected = f"{STATIC_KEY_ID}\x1f{STATIC_ORG}\x1f\x1f{STATIC_WINDOW}\x1f{STATIC_PID}\x1f\x1f"
    assert canonical_sql[0] == expected, "canonical text mismatch"
    assert canonical_sql[1] == 94, f"canonical length {canonical_sql[1]} != 94"
    py = canonical(STATIC_KEY_ID, STATIC_ORG, None, STATIC_WINDOW, STATIC_PID)
    assert py.decode() == expected, "python canonical mismatch"
    digest = sign(STATIC_KEY_ID, STATIC_ORG, None, STATIC_WINDOW, STATIC_PID, TEST_KEY)
    assert digest == STATIC_DIGEST, f"digest {digest} != recorded vector"


def t_valid_api_context():
    with tenant_cursor(API_ROLE, ORG_A) as cur:
        vals = context_values(cur)
        assert vals["app.tenant.org_id"] == ORG_A, vals
        assert vals["app.tenant.site_id"] is None, vals
        assert vals["app.tenant.pid"] == str(q_one(cur, "SELECT pg_backend_pid()")[0]), vals
        assert q_one(cur, "SELECT app_tenant.current_org_id()")[0] == uuid.UUID(ORG_A)
        assert q_one(cur, "SELECT app_tenant.current_site_id()")[0] is None
        assert q_one(cur, "SELECT count(*) FROM organizations")[0] == 1
        assert q_one(cur, "SELECT count(*) FROM sites")[0] == 1
        assert q_one(cur, "SELECT count(*) FROM sites WHERE id=%s", (SITE_B,))[0] == 0


def t_valid_worker_context():
    with tenant_cursor(WORKER_ROLE, ORG_A, SITE_A) as cur:
        assert q_one(cur, "SELECT app_tenant.current_site_id()")[0] == uuid.UUID(SITE_A)
        assert q_one(cur, "SELECT count(*) FROM sites")[0] == 1
        assert q_one(cur, "SELECT count(*) FROM devices")[0] == 1
        assert q_one(cur, "SELECT count(*) FROM devices WHERE site_id=%s", (SITE_B,))[0] == 0


def t_negative_matrix():
    def attempt(role, org, site, window, key_id, signature):
        url = api_url() if role == API_ROLE else worker_url()
        with psycopg.connect(url, autocommit=False) as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_backend_pid()")
            pid = cur.fetchone()[0]
            cur.execute(
                "SELECT app_tenant.set_tenant(%s,%s,%s,%s,%s)",
                (key_id, org, site, window, signature),
            )
            ok = cur.fetchone()[0]
            assert_context_cleared(cur)
            assert q_one(cur, "SELECT count(*) FROM public.sites")[0] == 0
            conn.rollback()
            return ok

    w = current_window()
    with psycopg.connect(api_url()) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_backend_pid()")
        pid = cur.fetchone()[0]
        conn.rollback()
    assert attempt(API_ROLE, ORG_A, SITE_A, w, key_id_for(ORG_A), "0" * 64) is False, "api+site accepted"
    assert attempt(WORKER_ROLE, ORG_A, None, w, key_id_for(ORG_A), "0" * 64) is False, "worker no-site accepted"
    assert attempt(API_ROLE, ORG_A, None, w, key_id_for(ORG_A), "0" * 64) is False, "bad signature accepted"
    assert attempt(API_ROLE, ORG_A, None, w, key_id_for(ORG_A), sign(key_id_for(ORG_A), ORG_A, None, w, pid + 1)) is False, "pid mismatch accepted"
    assert attempt(API_ROLE, ORG_A, None, w - 1, key_id_for(ORG_A), sign(key_id_for(ORG_A), ORG_A, None, w - 1, pid)) is False, "stale window accepted"
    assert attempt(API_ROLE, ORG_B, None, w, key_id_for(ORG_A), "0" * 64) is False, "org/key mismatch accepted"
    assert attempt(API_ROLE, ORG_A, None, w, f"ak-revoked-{UID}", sign(f"ak-revoked-{UID}", ORG_A, None, w, pid)) is False, "revoked key accepted"
    assert attempt(API_ROLE, ORG_A, None, w, f"ak-missing-{UID}", "0" * 64) is False, "unknown key accepted"


def t_clear_first():
    w = current_window()
    with psycopg.connect(api_url()) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_backend_pid()")
        pid = cur.fetchone()[0]
        kid = key_id_for(ORG_A)
        cur.execute(
            "SELECT app_tenant.set_tenant(%s,%s,NULL,%s,%s)",
            (kid, ORG_A, w, sign(kid, ORG_A, None, w, pid)),
        )
        assert cur.fetchone()[0] is True
        assert q_one(cur, "SELECT app_tenant.current_org_id()")[0] == uuid.UUID(ORG_A)
        cur.execute(
            "SELECT app_tenant.set_tenant(%s,%s,NULL,%s,%s)",
            (kid, ORG_A, w, "f" * 64),
        )
        assert cur.fetchone()[0] is False, "invalid call after valid accepted"
        assert_context_cleared(cur)
        assert q_one(cur, "SELECT app_tenant.current_org_id()")[0] is None
        assert q_one(cur, "SELECT count(*) FROM public.sites")[0] == 0
        conn.rollback()


def t_no_context_fail_closed():
    with raw_cursor(API_ROLE) as cur:
        assert q_one(cur, "SELECT app_tenant.current_org_id()")[0] is None
        assert q_one(cur, "SELECT count(*) FROM organizations")[0] == 0
        assert q_one(cur, "SELECT count(*) FROM sites")[0] == 0
        assert q_one(cur, "SELECT count(*) FROM devices")[0] == 0
        try:
            cur.execute(
                "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                "VALUES (%s,%s,%s,%s,'server_linux')",
                (ORG_A, SITE_A, f"x-{UID}", "10.99.9.9"),
            )
        except pgerr.InsufficientPrivilege:
            pass
        else:
            raise AssertionError("no-context insert allowed")
        cur.execute("UPDATE organizations SET name='x'")
        assert cur.rowcount == 0, "no-context update touched rows"
        try:
            cur.execute("DELETE FROM sites")
        except pgerr.InsufficientPrivilege:
            pass
        else:
            assert cur.rowcount == 0, "no-context delete touched rows"


def t_cross_org_isolation():
    with tenant_cursor(API_ROLE, ORG_A) as cur:
        assert q_one(cur, "SELECT count(*) FROM sites WHERE id=%s", (SITE_A,))[0] == 1
        assert q_one(cur, "SELECT count(*) FROM sites WHERE id=%s", (SITE_B,))[0] == 0
        assert q_one(cur, "SELECT count(*) FROM devices WHERE site_id=%s", (SITE_B,))[0] == 0
    with tenant_cursor(WORKER_ROLE, ORG_B, SITE_B) as cur:
        assert q_one(cur, "SELECT count(*) FROM devices")[0] == 1
        assert q_one(cur, "SELECT count(*) FROM sites")[0] == 1
        assert q_one(cur, "SELECT count(*) FROM devices WHERE site_id=%s", (SITE_A,))[0] == 0


def t_worker_write_scope():
    with tenant_cursor(WORKER_ROLE, ORG_A, SITE_A) as cur:
        cur.execute(
            "INSERT INTO metric_host (time, org_id, site_id, device_id, metric, value) "
            "VALUES (now(),%s,%s,gen_random_uuid(),'cpu',2.0)",
            (ORG_A, SITE_A),
        )
        try:
            cur.execute(
                "INSERT INTO metric_host (time, org_id, site_id, device_id, metric, value) "
                "VALUES (now(),%s,%s,gen_random_uuid(),'cpu',3.0)",
                (ORG_B, SITE_B),
            )
        except pgerr.InsufficientPrivilege:
            pass
        else:
            raise AssertionError("worker cross-site metric insert allowed")


def t_audit_p4():
    def try_stmt(cur, stmt, params=None):
        if cur.connection.autocommit:
            try:
                cur.execute(stmt, params)
                return False
            except (pgerr.InsufficientPrivilege, pgerr.RaiseException):
                return True
        cur.execute("SAVEPOINT sp_audit")
        try:
            cur.execute(stmt, params)
            return False
        except (pgerr.InsufficientPrivilege, pgerr.RaiseException):
            cur.execute("ROLLBACK TO SAVEPOINT sp_audit")
            return True
        finally:
            cur.execute("RELEASE SAVEPOINT sp_audit")

    with tenant_cursor(API_ROLE, ORG_A) as cur:
        cur.execute(
            "INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
            "VALUES (%s,'nms_api','x','t','1')",
            (ORG_A,),
        )
        assert try_stmt(cur, "INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
                             "VALUES (%s,'spoof','x','t','2')", (ORG_A,)), "audit actor spoof allowed"
        for stmt in ("UPDATE audit_log SET action='y'", "DELETE FROM audit_log"):
            assert try_stmt(cur, stmt), f"tenant audit write passed: {stmt}"
    with raw_cursor(API_ROLE) as cur:
        assert try_stmt(cur, "INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
                             "VALUES (%s,'nms_api','x','t','3')", (ORG_A,)), "no-context audit insert allowed"
    with admin_cursor() as cur:
        cur.execute("INSERT INTO audit_log (org_id, actor, action, object_type, object_id) "
                    "VALUES (%s,'nms','x','t','owner-probe')", (ORG_A,))
        for stmt in ("UPDATE audit_log SET action='y' WHERE object_id='owner-probe'",
                     "DELETE FROM audit_log WHERE object_id='owner-probe'"):
            assert try_stmt(cur, stmt), f"owner audit write passed: {stmt}"


def t_chunk_enforcement():
    with admin_cursor() as cur:
        for h in HYPERTABLES:
            n = q_one(cur, "SELECT count(*) FROM pg_trigger WHERE tgname=%s AND NOT tgisinternal", (f"trg_{h}_chunk_acl",))[0]
            assert n == 1, f"missing chunk trigger on {h}"
        n = q_one(cur, "SELECT count(*) FROM timescaledb_information.hypertables WHERE compression_enabled")[0]
        assert n == 0, f"{n} hypertables still compression-enabled"
        n = q_one(cur, "SELECT count(*) FROM timescaledb_information.jobs WHERE proc_name='policy_compression'")[0]
        assert n == 0, f"{n} compression policies remain"
        n = q_one(cur, "SELECT count(*) FROM timescaledb_information.chunks c "
                       "WHERE has_table_privilege('app_role', "
                       "format('%I.%I', c.chunk_schema, c.chunk_name)::regclass, 'SELECT') "
                       "OR has_table_privilege('svc_ingest', "
                       "format('%I.%I', c.chunk_schema, c.chunk_name)::regclass, 'SELECT')")[0]
        assert n == 0, f"{n} chunks expose tenant SELECT"
        chunk = q_one(cur, "SELECT chunk_name FROM timescaledb_information.chunks WHERE hypertable_name='metric_host' "
                           "ORDER BY range_start DESC LIMIT 1")[0]
    with raw_cursor(API_ROLE) as cur:
        try:
            cur.execute(sql.SQL("SELECT count(*) FROM _timescaledb_internal.{}").format(sql.Identifier(chunk)))
        except pgerr.InsufficientPrivilege:
            pass
        else:
            raise AssertionError("direct chunk SELECT allowed")
    with tenant_cursor(API_ROLE, ORG_A) as cur:
        assert q_one(cur, "SELECT count(*) FROM metric_host")[0] >= 1


def t_privilege_matrix():
    with raw_cursor(API_ROLE) as cur:
        cur.execute("DELETE FROM events")
        assert cur.rowcount == 0, "no-context DELETE events touched rows"
    with raw_cursor(WORKER_ROLE) as cur:
        for tbl in ("devices", "alert_rules", "credentials"):
            try:
                cur.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(tbl)))
            except pgerr.InsufficientPrivilege:
                pass
            else:
                raise AssertionError(f"worker DELETE {tbl} allowed")
        for tbl in ("vendors", "system_config", "roles", "permissions"):
            q_one(cur, sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(tbl)))
            try:
                cur.execute(sql.SQL("INSERT INTO {} DEFAULT VALUES").format(sql.Identifier(tbl)))
            except pgerr.InsufficientPrivilege:
                pass
            else:
                raise AssertionError(f"worker INSERT {tbl} allowed")
    with admin_cursor() as cur:
        n = q_one(cur, "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                       "WHERE n.nspname='app_auth' AND p.proname IN "
                       "('create_user','update_user','create_session','revoke_session','create_api_token','revoke_api_token')")[0]
        assert n == 6, f"auth write stubs found: {n}"
        n = q_one(cur, "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                       "WHERE n.nspname='app_auth' AND p.proname LIKE '%user%' "
                       "AND (has_function_privilege('app_role', p.oid, 'EXECUTE') "
                       "OR has_function_privilege('svc_ingest', p.oid, 'EXECUTE') "
                       "OR has_function_privilege('nms_auth', p.oid, 'EXECUTE'))")[0]
        assert n == 0, f"{n} auth functions executable by non-migrator roles"
        n = q_one(cur, "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                       "WHERE n.nspname='app_auth' AND p.proname IN ('lookup_identity','lookup_session','lookup_api_token') "
                       "AND has_function_privilege('nms_auth', p.oid, 'EXECUTE')")[0]
        assert n == 3, "lookups not granted to nms_auth"
        n = q_one(cur, "SELECT count(*) FROM pg_proc p WHERE p.proname='notification_outbox_recover' "
                       "AND (has_function_privilege('app_role', p.oid, 'EXECUTE') "
                       "OR has_function_privilege('svc_ingest', p.oid, 'EXECUTE'))")[0]
        assert n == 0, "notification_outbox_recover executable by tenant roles"


def t_signing_key_secrecy():
    with admin_cursor() as cur:
        for role in ("app_role", "svc_ingest", "nms_auth"):
            assert q_one(cur, "SELECT has_schema_privilege(%s,'app_crypto','USAGE')", (role,))[0] is False, role
        assert q_one(cur, "SELECT has_schema_privilege('app_tenant_owner','app_crypto','USAGE')")[0] is True
        cur.execute("SET ROLE app_role")
        try:
            cur.execute("SELECT key_id FROM app_crypto.signing_keys LIMIT 1")
        except pgerr.InsufficientPrivilege:
            pass
        else:
            raise AssertionError("app_role read signing_keys")
        finally:
            cur.execute("RESET ROLE")
        cur.execute("SET ROLE app_tenant_owner")
        try:
            assert q_one(cur, "SELECT count(*) FROM app_crypto.signing_keys")[0] >= 1
        finally:
            cur.execute("RESET ROLE")


def t_savepoint_replay():
    w = current_window()
    with psycopg.connect(api_url()) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_backend_pid()")
        pid = cur.fetchone()[0]
        kid = key_id_for(ORG_A)
        cur.execute(
            "SELECT app_tenant.set_tenant(%s,%s,NULL,%s,%s)",
            (kid, ORG_A, w, sign(kid, ORG_A, None, w, pid)),
        )
        assert cur.fetchone()[0] is True
        cur.execute("SAVEPOINT sp")
        cur.execute("SELECT set_config('app.tenant.org_id', %s, true)", (ORG_B,))
        assert q_one(cur, "SELECT app_tenant.current_org_id()")[0] is None
        cur.execute("ROLLBACK TO SAVEPOINT sp")
        assert q_one(cur, "SELECT app_tenant.current_org_id()")[0] == uuid.UUID(ORG_A)
        conn.rollback()
        assert q_one(cur, "SELECT app_tenant.current_org_id()")[0] is None


def t_rls_metadata():
    with admin_cursor() as cur:
        target = os.environ.get("NMS_TEST_TARGET", "stage11")
        expected = 12 if target == "stage12" else 11
        n = q_one(cur, "SELECT count(*) FROM schema_migrations")[0]
        assert n == expected, f"schema_migrations has {n}, expected {expected}"
        row = q_one(cur, "SELECT checksum FROM schema_migrations WHERE version_num='11_rls'")
        digest = hashlib.sha256((ROOT / "db" / "migrations" / "11_rls.sql").read_bytes()).hexdigest()
        assert row[0] == digest[:len(row[0])], f"11_rls checksum drift: {row[0]} != {digest}"
        if target == "stage12":
            row = q_one(cur, "SELECT checksum FROM schema_migrations WHERE version_num='12_aggregates'")
            digest = hashlib.sha256((ROOT / "db" / "migrations" / "12_aggregates.sql").read_bytes()).hexdigest()
            assert row is not None, "12_aggregates is not recorded"
            assert row[0] == digest[:len(row[0])], f"12_aggregates checksum drift: {row[0]} != {digest}"
        force_expected = {"users", "sessions", "api_tokens", "audit_log"}
        for tbl in ("organizations", "sites", "devices", "interfaces", "credentials", "metric_host",
                    "users", "sessions", "api_tokens", "audit_log", "user_roles"):
            row = q_one(cur, "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid=%s::regclass", (f"public.{tbl}",))
            assert row[0] is True, f"{tbl} rls={row}"
            assert row[1] is (tbl in force_expected), f"{tbl} force={row[1]}"
        n = q_one(cur, "SELECT count(*) FROM pg_policies WHERE schemaname='public'")[0]
        assert n > 0, "no policies"
        n = q_one(cur, "SELECT count(*) FROM pg_policies WHERE schemaname='public' AND cmd='DELETE' "
                       "AND 'svc_ingest' = ANY(roles)")[0]
        assert n == 0, f"{n} worker DELETE policies"
        for view in ("worker_sites", "dlq_by_stream"):
            opts = q_one(cur, "SELECT array_to_string(reloptions,',') FROM pg_class WHERE oid=%s::regclass", (f"public.{view}",))[0]
            assert opts and "security_invoker=true" in opts, f"{view} options={opts}"
    with admin_cursor() as cur:
        cur.execute("INSERT INTO pollers (org_id, site_id, worker_id) VALUES (%s,%s,%s) "
                    "ON CONFLICT DO NOTHING", (ORG_A, SITE_A, f"t11-{UID}"))
    with tenant_cursor(WORKER_ROLE, ORG_A, SITE_A) as cur:
        n = q_one(cur, "SELECT count(*) FROM worker_sites WHERE worker_id=%s", (f"t11-{UID}",))[0]
        assert n == 1, f"worker_sites rows {n}"
    with tenant_cursor(WORKER_ROLE, ORG_B, SITE_B) as cur:
        n = q_one(cur, "SELECT count(*) FROM worker_sites WHERE worker_id=%s", (f"t11-{UID}",))[0]
        assert n == 0, f"worker_sites leaked: {n}"


def main():
    seed()
    for name, fn in [
        ("static canonical/HMAC vector", t_static_vector),
        ("valid api context", t_valid_api_context),
        ("valid worker context", t_valid_worker_context),
        ("negative set_tenant matrix", t_negative_matrix),
        ("clear-first on invalid call", t_clear_first),
        ("no-context fail-closed", t_no_context_fail_closed),
        ("cross-org isolation", t_cross_org_isolation),
        ("worker write scope", t_worker_write_scope),
        ("audit P4 semantics", t_audit_p4),
        ("chunk ACL enforcement", t_chunk_enforcement),
        ("privilege matrix", t_privilege_matrix),
        ("signing key secrecy", t_signing_key_secrecy),
        ("savepoint replay semantics", t_savepoint_replay),
        ("RLS metadata + views", t_rls_metadata),
    ]:
        check(name, fn)
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
