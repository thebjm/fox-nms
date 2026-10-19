#!/usr/bin/env python3
"""Automated tests for migrations 01-04. Safe practices only:
- DATABASE_URL from env, never committed.
- All value interpolation via psycopg %s params (no f-string SQL).
- Disposable test DB only.
"""
import os
import sys
import uuid

import psycopg
from psycopg import sql

DBURL = os.environ.get("DATABASE_URL")
if not DBURL:
    print("DATABASE_URL must be set", file=sys.stderr)
    sys.exit(2)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stage11_guard import enforce as _stage11_enforce  # noqa: E402
from tenant_harness import (  # noqa: E402
    API_ROLE,
    admin_cursor,
    provision_org,
    q_one as h_one,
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

with psycopg.connect(DBURL, autocommit=True) as admin:
    # A. critical objects ------------------------------------------------
    def t_extensions():
        row = q_one(admin.cursor(), "SELECT extname FROM pg_extension WHERE extname IN ('pgcrypto','citext','timescaledb')")
        assert row is not None, "extensions missing"
        cur = admin.cursor()
        cur.execute("SELECT extname FROM pg_extension WHERE extname IN ('pgcrypto','citext','timescaledb')")
        got = {r[0] for r in cur.fetchall()}
        assert {"pgcrypto", "citext", "timescaledb"} <= got, f"got {got}"

    def t_roles():
        cur = admin.cursor()
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('app_role','svc_ingest','cred_vault','nms_api','nms_worker')")
        got = {r[0] for r in cur.fetchall()}
        assert {"app_role", "svc_ingest", "cred_vault", "nms_api", "nms_worker"} <= got, f"got {got}"

    def t_tables():
        cur = admin.cursor()
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN "
            "('organizations','vendors','sites','system_config','monitoring_profiles','device_models','devices','interfaces',"
            "'interface_ifindex_history','discovery_history','device_configs','credentials','device_credentials',"
            "'credential_leases','credential_audit','schema_migrations')"
        )
        got = {r[0] for r in cur.fetchall()}
        assert len(got) == 16, f"missing tables: {got}"

    def t_versions():
        row = q_one(admin.cursor(), "SELECT count(*) FROM schema_migrations WHERE version_num IN ('01_extensions_roles','02_base','03_inventory','04_credentials')")
        assert row[0] == 4, f"schema_migrations has {row[0]} of 4"

    check("extensions installed", t_extensions)
    check("roles exist", t_roles)
    check("tables exist", t_tables)
    check("migration versions recorded", t_versions)

    # Seed org/site/vendor/profile/model/device/interface/credential ----------
    org_id = uuid.uuid4()
    org2_id = uuid.uuid4()
    with admin.cursor() as cur:
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)", (str(org_id), f"test-org-{UID}", f"test-org-{UID}"))
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)", (str(org2_id), f"other-org-{UID}", f"other-org-{UID}"))
        cur.execute("INSERT INTO vendors (name) VALUES (%s) ON CONFLICT (name) DO NOTHING", (f"test-vendor-{UID}",))
        vendor_id = q_one(cur, "SELECT id FROM vendors WHERE name = %s", (f"test-vendor-{UID}",))[0]
        cur.execute(
            "INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
            (str(org_id), f"site-{UID}", f"site-{UID}"),
        )
        site_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO monitoring_profiles (org_id, name, kind, interval_sec) VALUES (%s, %s, 'snmp_network', 300) RETURNING id",
            (str(org_id), f"prof-{UID}"),
        )
        prof_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO device_models (org_id, vendor_id, model) VALUES (%s, %s, %s) RETURNING id",
            (str(org_id), vendor_id, f"model-{UID}"),
        )
        model_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, vendor_id, model_id, device_type, monitoring_profile_id) "
            "VALUES (%s, %s, %s, %s::inet, %s, %s, 'network', %s) RETURNING id, updated_at",
            (str(org_id), str(site_id), f"dev-{UID}", "10.99.0.1", vendor_id, model_id, prof_id),
        )
        dev_row = cur.fetchone()
        dev_id, updated_before = dev_row[0], dev_row[1]
        cur.execute(
            "INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex, mac) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
            (str(org_id), str(site_id), str(dev_id), "Gig0/1", 1, "AA:BB:CC:DD:EE:FF"),
        )
        iface_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO credentials (org_id, site_id, name, cred_type, dek_wrapped, secret_ciphertext) "
            "VALUES (%s,%s,%s,'snmpv2c', decode(%s,'hex'), decode(%s,'hex')) RETURNING id",
            (str(org_id), str(site_id), f"cred-{UID}", "00" * 32, "11" * 32),
        )
        cred_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO device_credentials (org_id, site_id, device_id, credential_id, purpose) VALUES (%s,%s,%s,%s,'polling')",
            (str(org_id), str(site_id), str(dev_id), str(cred_id)),
        )
        # Second-org fixtures for cross-org tenant tests.
        cur.execute(
            "INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
            (str(org2_id), f"site2-{UID}", f"site2-{UID}"),
        )
        site2_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
            "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
            (str(org2_id), str(site2_id), f"dev2org2-{UID}", "10.99.0.21"),
        )
        dev2_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex) VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (str(org2_id), str(site2_id), str(dev2_id), "Gig0/1", 1),
        )
        iface2_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO credentials (org_id, site_id, name, cred_type, dek_wrapped, secret_ciphertext) "
            "VALUES (%s,%s,%s,'snmpv2c', decode(%s,'hex'), decode(%s,'hex')) RETURNING id",
            (str(org2_id), str(site2_id), f"cred2-{UID}", "00" * 32, "22" * 32),
        )
        cred2_id = cur.fetchone()[0]

    # B. updated_at trigger ------------------------------------------------
    def t_updated_at():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            before = q_one(cur, "SELECT updated_at FROM devices WHERE id = %s", (str(dev_id),))[0]
            cur.execute("SELECT pg_sleep(0.05)")
            cur.execute("UPDATE devices SET hostname = %s WHERE id = %s", (f"dev2-{UID}", str(dev_id)))
            after = q_one(cur, "SELECT updated_at FROM devices WHERE id = %s", (str(dev_id),))[0]
            assert after > before, f"updated_at not bumped: {before} -> {after}"

    # C. same-org triggers --------------------------------------------------
    def t_cross_org_model_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            other_prof = q_one(
                cur,
                "INSERT INTO monitoring_profiles (org_id, name, kind, interval_sec) VALUES (%s,%s,'snmp_network',300) RETURNING id",
                (str(org2_id), f"prof2-{UID}"),
            )[0]
            try:
                cur.execute(
                    "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type, monitoring_profile_id) "
                    "VALUES (%s,%s,%s,%s::inet,'network',%s)",
                    (str(org_id), str(site_id), f"xdev-{UID}", "10.99.0.9", str(other_prof)),
                )
            except psycopg.errors.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org profile accepted")

    def t_global_model_accepted():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            gm = q_one(
                cur,
                "INSERT INTO device_models (org_id, vendor_id, model) VALUES (NULL, %s, %s) RETURNING id",
                (vendor_id, f"gmodel-{UID}"),
            )[0]
            cur.execute(
                "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type, model_id) "
                "VALUES (%s,%s,%s,%s::inet,'network',%s)",
                (str(org_id), str(site_id), f"gdev-{UID}", "10.99.0.10", str(gm)),
            )

    def t_cross_org_device_model_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            other_model = q_one(
                cur,
                "INSERT INTO device_models (org_id, vendor_id, model) VALUES (%s, %s, %s) RETURNING id",
                (str(org2_id), vendor_id, f"xmodel-{UID}"),
            )[0]
            try:
                cur.execute(
                    "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type, model_id) "
                    "VALUES (%s,%s,%s,%s::inet,'network',%s)",
                    (str(org_id), str(site_id), f"xdevm-{UID}", "10.99.0.11", str(other_model)),
                )
            except psycopg.errors.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org device_model accepted")

    def t_cross_org_lease_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            # Positive control: same-org lease succeeds.
            cur.execute(
                "INSERT INTO credential_leases (org_id, site_id, credential_id, worker_id, purpose, expires_at, result) "
                "VALUES (%s,%s,%s,%s,'polling', now() + INTERVAL '60 seconds','issued')",
                (str(org_id), str(site_id), str(cred_id), f"w-{UID}"),
            )
            try:
                cur.execute(
                    "INSERT INTO credential_leases (org_id, site_id, credential_id, worker_id, purpose, expires_at, result) "
                    "VALUES (%s,%s,%s,%s,'polling', now() + INTERVAL '60 seconds','issued')",
                    (str(org_id), str(site_id), str(cred2_id), f"w-{UID}"),
                )
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org lease (org1/site1 + cred2) accepted")
            try:
                cur.execute(
                    "INSERT INTO credential_leases (org_id, site_id, credential_id, worker_id, purpose, expires_at, result) "
                    "VALUES (%s,%s,%s,%s,'polling', now() + INTERVAL '60 seconds','issued')",
                    (str(org2_id), str(site2_id), str(cred_id), f"w-{UID}"),
                )
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org lease (org2/site2 + cred1) accepted")

    def t_cross_org_audit_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            # Positive control: same-org audit succeeds.
            cur.execute(
                "INSERT INTO credential_audit (org_id, credential_id, actor, action) VALUES (%s,%s,'test','created')",
                (str(org_id), str(cred_id)),
            )
            try:
                cur.execute(
                    "INSERT INTO credential_audit (org_id, credential_id, actor, action) VALUES (%s,%s,'test','created')",
                    (str(org_id), str(cred2_id)),
                )
            except psycopg.errors.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org audit (org1 + cred2) accepted")
            try:
                cur.execute(
                    "INSERT INTO credential_audit (org_id, credential_id, actor, action) VALUES (%s,%s,'test','created')",
                    (str(org2_id), str(cred_id)),
                )
            except psycopg.errors.RaiseException as e:
                assert "cross-org" in str(e), str(e)
            else:
                raise AssertionError("cross-org audit (org2 + cred1) accepted")

    def t_cross_org_ifhistory_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            # Positive control: same-org history succeeds.
            cur.execute(
                "INSERT INTO interface_ifindex_history (org_id, site_id, interface_id, old_ifindex, new_ifindex) "
                "VALUES (%s,%s,%s,%s,%s)",
                (str(org_id), str(site_id), str(iface_id), 1, 2),
            )
            try:
                cur.execute(
                    "INSERT INTO interface_ifindex_history (org_id, site_id, interface_id, old_ifindex, new_ifindex) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    (str(org2_id), str(site2_id), str(iface_id), 1, 2),
                )
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org ifhistory (org2/site2 + iface1) accepted")
            try:
                cur.execute(
                    "INSERT INTO interface_ifindex_history (org_id, site_id, interface_id, old_ifindex, new_ifindex) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    (str(org_id), str(site_id), str(iface2_id), 1, 2),
                )
            except psycopg.errors.ForeignKeyViolation:
                pass
            else:
                raise AssertionError("cross-org ifhistory (org1/site1 + iface2) accepted")

    def t_dup_global_model_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO device_models (org_id, vendor_id, model) VALUES (NULL, %s, %s)",
                (vendor_id, f"dupglob-{UID}"),
            )
            try:
                cur.execute(
                    "INSERT INTO device_models (org_id, vendor_id, model) VALUES (NULL, %s, %s)",
                    (vendor_id, f"dupglob-{UID}"),
                )
            except psycopg.errors.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate global device_model accepted")

    def t_same_model_diff_orgs_allowed():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO device_models (org_id, vendor_id, model) VALUES (%s, %s, %s)",
                (str(org_id), vendor_id, f"shared-{UID}"),
            )
            cur.execute(
                "INSERT INTO device_models (org_id, vendor_id, model) VALUES (%s, %s, %s)",
                (str(org2_id), vendor_id, f"shared-{UID}"),
            )

    # D. mac validation ------------------------------------------------------
    def t_mac_bad_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex, mac) VALUES (%s,%s,%s,%s,%s,%s)",
                    (str(org_id), str(site_id), str(dev_id), f"bad-{UID}", 99, "not-a-mac"),
                )
            except psycopg.errors.CheckViolation:
                pass
            else:
                raise AssertionError("bad mac accepted")

    def t_mac_null_ok():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex, mac) VALUES (%s,%s,%s,%s,%s,NULL)",
                (str(org_id), str(site_id), str(dev_id), f"nullmac-{UID}", 100),
            )

    # E. credential lockdown --------------------------------------------------
    def t_secret_denied_app_role():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("SET ROLE app_role")
            try:
                cur.execute("SELECT dek_wrapped FROM credentials LIMIT 1")
                cur.fetchall()
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("app_role can SELECT secrets")
            finally:
                cur.execute("RESET ROLE")

    def t_metadata_allowed():
        with admin_cursor() as cur:
            provision_org(cur, org_id)
        with tenant_cursor(API_ROLE, org_id) as cur:
            rows = h_one(cur, "SELECT count(*) FROM credentials WHERE org_id = %s", (str(org_id),))
            assert rows[0] >= 1, "metadata not readable"

    def t_audit_append_only():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            aid = q_one(
                cur,
                "INSERT INTO credential_audit (org_id, credential_id, actor, action) VALUES (%s,%s,'test','created') RETURNING id",
                (str(org_id), str(cred_id)),
            )[0]
            try:
                cur.execute("UPDATE credential_audit SET actor='x' WHERE id=%s", (str(aid),))
            except psycopg.errors.RaiseException:
                pass
            else:
                raise AssertionError("audit UPDATE allowed")
            try:
                cur.execute("DELETE FROM credential_audit WHERE id=%s", (str(aid),))
            except psycopg.errors.RaiseException:
                pass
            else:
                raise AssertionError("audit DELETE allowed")

    def t_no_secret_in_audit():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("SELECT detail::text FROM credential_audit")
            for (d,) in cur.fetchall():
                assert "11" * 8 not in d, "secret bytes in audit detail"

    # F. negatives -------------------------------------------------------------
    def t_dup_slug_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s,%s,%s)", (str(org_id), "dup", f"site-{UID}"))
            except psycopg.errors.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate site slug accepted")

    def t_dup_ip_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) VALUES (%s,%s,%s,%s::inet,'network')",
                    (str(org_id), str(site_id), f"dupip-{UID}", "10.99.0.1"),
                )
            except psycopg.errors.UniqueViolation:
                pass
            else:
                raise AssertionError("duplicate mgmt_ip accepted")

    def t_bad_port_rejected():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO credentials (org_id, site_id, name, cred_type, port, dek_wrapped, secret_ciphertext) "
                    "VALUES (%s,%s,%s,'ssh_password',99999, decode(%s,'hex'), decode(%s,'hex'))",
                    (str(org_id), str(site_id), f"badport-{UID}", "00" * 32, "11" * 32),
                )
            except psycopg.errors.CheckViolation:
                pass
            else:
                raise AssertionError("bad port accepted")

    # G+H. failure recovery (transactional) -------------------------------------
    def t_error_rolls_back():
        with psycopg.connect(DBURL) as c, c.cursor() as cur:  # txn block
            cur.execute(
                "INSERT INTO sites (org_id, name, slug) VALUES (%s,%s,%s)",
                (str(org_id), f"rollback-{UID}", f"rollback-{UID}"),
            )
            try:
                cur.execute("THIS_IS_NOT_SQL")
            except psycopg.errors.SyntaxError:
                pass
            c.rollback()
        with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
            n = q_one(cur2, "SELECT count(*) FROM sites WHERE slug=%s", (f"rollback-{UID}",))[0]
            assert n == 0, "partial row survived rollback"

    def t_killed_conn_rolls_back():
        import threading

        victim_dsn = DBURL
        started = threading.Event()
        pid_holder = {}

        def victim():
            with psycopg.connect(victim_dsn, autocommit=False) as c, c.cursor() as cur:
                pid_holder["pid"] = q_one(cur, "SELECT pg_backend_pid()")[0]
                started.set()
                cur.execute(
                    "INSERT INTO sites (org_id, name, slug) VALUES (%s,%s,%s)",
                    (str(org_id), f"killme-{UID}", f"killme-{UID}"),
                )
                # Hold the open txn until terminated; sleep interruptibly.
                try:
                    cur.execute("SELECT pg_sleep(30)")
                except Exception:
                    pass

        th = threading.Thread(target=victim, daemon=True)
        th.start()
        assert started.wait(10), "victim never started"
        with psycopg.connect(DBURL, autocommit=True) as killer, killer.cursor() as kcur:
            kcur.execute("SELECT pg_terminate_backend(%s)", (pid_holder["pid"],))
        th.join(10)
        with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
            n = q_one(cur2, "SELECT count(*) FROM sites WHERE slug=%s", (f"killme-{UID}",))[0]
            assert n == 0, "killed-txn row survived"

    for name, fn in [
        ("updated_at bumps on device update", t_updated_at),
        ("cross-org profile rejected", t_cross_org_model_rejected),
        ("cross-org device_model rejected", t_cross_org_device_model_rejected),
        ("cross-org credential lease rejected", t_cross_org_lease_rejected),
        ("cross-org credential audit rejected", t_cross_org_audit_rejected),
        ("cross-org ifindex_history rejected", t_cross_org_ifhistory_rejected),
        ("duplicate global device_model rejected", t_dup_global_model_rejected),
        ("same model/vendor across orgs allowed", t_same_model_diff_orgs_allowed),
        ("global model accepted", t_global_model_accepted),
        ("bad mac rejected", t_mac_bad_rejected),
        ("null mac allowed", t_mac_null_ok),
        ("app_role cannot SELECT secrets", t_secret_denied_app_role),
        ("app_role can read metadata", t_metadata_allowed),
        ("audit append-only", t_audit_append_only),
        ("no secret bytes in audit", t_no_secret_in_audit),
        ("duplicate site slug rejected", t_dup_slug_rejected),
        ("duplicate mgmt_ip rejected", t_dup_ip_rejected),
        ("bad credential port rejected", t_bad_port_rejected),
        ("SQL error rolls back", t_error_rolls_back),
        ("terminated connection rolls back", t_killed_conn_rolls_back),
    ]:
        check(name, fn)

print(f"\n{ PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
