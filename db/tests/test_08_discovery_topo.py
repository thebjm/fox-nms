#!/usr/bin/env python3
"""Automated tests for migration 08_discovery_topo. Safe practices only:
- DATABASE_URL from env, never committed.
- All value interpolation via psycopg %s params (no f-string SQL).
- Disposable test DB only.
- Locked decisions: Gate-1 names; Gate-6 Option A (run NOT NULL);
  column-list SET NULL (device_id) on failures.device; nosrc-only guard;
  append-only snapshots + 30d ctid cleanup; service-only running guard;
  exactly one trigger (promotion pointer), zero functions.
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
TABLES_08 = ("discovery_runs", "discovered_hosts", "topology_links", "link_history",
             "arp_snapshots", "mac_snapshots", "discovery_failures")

with psycopg.connect(DBURL, autocommit=True) as admin:
    # A. critical objects ------------------------------------------------
    def t_tables():
        cur = admin.cursor()
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN "
                    "('discovery_runs','discovered_hosts','topology_links','link_history',"
                    "'arp_snapshots','mac_snapshots','discovery_failures')")
        got = {r[0] for r in cur.fetchall()}
        assert len(got) == 7, f"missing tables: {got}"

    def t_version():
        row = q_one(admin.cursor(), "SELECT count(*) FROM schema_migrations WHERE version_num = '08_discovery_topo'")
        assert row[0] == 1, "08_discovery_topo not recorded"

    def t_trigger_only_one():
        cur = admin.cursor()
        n = q_one(cur, "SELECT count(*) FROM pg_trigger WHERE tgname='trg_discovered_hosts_tenant' AND NOT tgisinternal")[0]
        assert n == 1, "trg_discovered_hosts_tenant missing"
        n = q_one(cur, "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                       "WHERE c.relname IN ('discovery_runs','discovered_hosts','topology_links','link_history',"
                       "'arp_snapshots','mac_snapshots','discovery_failures') AND NOT t.tgisinternal")[0]
        assert n == 1, f"exactly one trigger expected, found {n}"

    def t_nosrc_guard():
        row = q_one(admin.cursor(), "SELECT pg_get_expr(i.indpred, i.indrelid) FROM pg_index i JOIN pg_class c "
                                    "ON c.oid=i.indexrelid WHERE c.relname='topology_links_nosrc_uniq'")
        norm = row[0].replace("(", "").replace(")", "").replace("  ", " ").strip()
        assert norm == "src_interface_id IS NULL AND dst_device_id IS NOT NULL", row[0]

    def t_brin_pair():
        cur = admin.cursor()
        for idx in ("arp_snapshots_observed_brin", "mac_snapshots_observed_brin"):
            d = q_one(cur, "SELECT indexdef FROM pg_indexes WHERE indexname=%s", (idx,))[0]
            assert "USING brin" in d and "observed_at" in d, d

    def t_history_fk():
        row = q_one(admin.cursor(), "SELECT condeferrable, condeferred, confdeltype FROM pg_constraint "
                                    "WHERE conname='discovery_history_run_fk'")
        assert row == (True, True, 'c'), f"history run FK flags {row}"

    def t_column_list_setnull():
        row = q_one(admin.cursor(), "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                                    "WHERE conrelid='discovery_failures'::regclass AND confrelid='devices'::regclass "
                                    "AND contype='f' AND array_length(conkey,1)=3")
        assert row is not None and "ON DELETE SET NULL (device_id)" in row[0], row

    check("08 tables exist", t_tables)
    check("08 version recorded", t_version)
    check("exactly one trigger (promotion tenant)", t_trigger_only_one)
    check("nosrc guard exact predicate", t_nosrc_guard)
    check("BRIN pair on observed_at", t_brin_pair)
    check("history run FK deferrable/CASCADE", t_history_fk)
    check("failures device FK column-list SET NULL", t_column_list_setnull)

    # Seed orgs/sites/devices/interfaces --------------------------------
    org_id = uuid.uuid4()
    org2_id = uuid.uuid4()
    with admin.cursor() as cur:
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org_id), f"d08-org-{UID}", f"d08-org-{UID}"))
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                    (str(org2_id), f"d08-org2-{UID}", f"d08-org2-{UID}"))
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org_id), f"d08-site-{UID}", f"d08-site-{UID}"))
        site_id = cur.fetchone()[0]
        cur.execute("INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
                    (str(org2_id), f"d08-site2-{UID}", f"d08-site2-{UID}"))
        site2_id = cur.fetchone()[0]
        cur.execute("INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                    "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
                    (str(org_id), str(site_id), f"d08-devA-{UID}", "10.95.0.1"))
        devA_id = cur.fetchone()[0]
        cur.execute("INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                    "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
                    (str(org_id), str(site_id), f"d08-devA2-{UID}", "10.95.0.12"))
        devA2_id = cur.fetchone()[0]
        cur.execute("INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                    "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
                    (str(org2_id), str(site2_id), f"d08-devB-{UID}", "10.95.0.2"))
        devB_id = cur.fetchone()[0]
        cur.execute("INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex) "
                    "VALUES (%s,%s,%s,'Gig0/1',1) RETURNING id",
                    (str(org_id), str(site_id), str(devA_id)))
        ifA_id = cur.fetchone()[0]
        cur.execute("INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex) "
                    "VALUES (%s,%s,%s,'Gig0/2',1) RETURNING id",
                    (str(org_id), str(site_id), str(devA2_id)))
        ifA2_id = cur.fetchone()[0]
        cur.execute("INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex) "
                    "VALUES (%s,%s,%s,'Gig0/1',1) RETURNING id",
                    (str(org2_id), str(site2_id), str(devB_id)))
        ifB_id = cur.fetchone()[0]

    def new_run(suffix, org=None, site=None, status="pending"):
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur, "INSERT INTO discovery_runs (org_id, site_id, status, targets, method) "
                              "VALUES (%s,%s,%s,'[\"10.95.0.0/24\"]','snmp') RETURNING id",
                         (str(org or org_id), str(site or site_id), status))[0]

    runA_id = new_run("main", status="running")

    def new_link(src_dev, dst_dev, src_if=None, dst_if=None, source="cdp", org=None, site=None):
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            return q_one(cur, "INSERT INTO topology_links (org_id, site_id, src_device_id, dst_device_id, "
                              "src_interface_id, dst_interface_id, source, confidence, first_seen_at, last_seen_at) "
                              "VALUES (%s,%s,%s,%s,%s,%s,%s,50,now(),now()) RETURNING id",
                         (str(org or org_id), str(site or site_id),
                          str(src_dev) if src_dev else None, str(dst_dev) if dst_dev else None,
                          str(src_if) if src_if else None, str(dst_if) if dst_if else None, source))[0]

    # B. runs ------------------------------------------------------------
    def t_run_checks():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for bad_sql, params, exc, label in [
                ("INSERT INTO discovery_runs (org_id, site_id, status) VALUES (%s,%s,'bogus')",
                 (str(org_id), str(site_id)), pgerr.CheckViolation, "bad status"),
                ("INSERT INTO discovery_runs (org_id, site_id, progress_pct) VALUES (%s,%s,101)",
                 (str(org_id), str(site_id)), pgerr.CheckViolation, "pct>100"),
                ("INSERT INTO discovery_runs (org_id, site_id, method) VALUES (%s,%s,'sweep')",
                 (str(org_id), str(site_id)), pgerr.CheckViolation, "bad method"),
                ("INSERT INTO discovery_runs (org_id, site_id, started_at, finished_at) "
                 "VALUES (%s,%s,now(),now()-INTERVAL '1 hour')",
                 (str(org_id), str(site_id)), pgerr.CheckViolation, "finished<started"),
                ("INSERT INTO discovery_runs (org_id, site_id) VALUES (%s,%s)",
                 (str(org_id), str(site2_id)), pgerr.ForeignKeyViolation, "cross-org site"),
            ]:
                try:
                    cur.execute(bad_sql, params)
                except exc:
                    pass
                else:
                    raise AssertionError(f"{label} accepted")
            r = q_one(cur, "INSERT INTO discovery_runs (org_id, site_id, status, progress_pct) "
                           "VALUES (%s,%s,'running',40) RETURNING status, progress_pct",
                      (str(org_id), str(site_id)))
            assert r[0] == "running" and r[1] == 40, r
            # Gate 7 locked: no DB running-guard; second running row same site accepted.
            cur.execute("INSERT INTO discovery_runs (org_id, site_id, status) VALUES (%s,%s,'running')",
                        (str(org_id), str(site_id)))

    def t_run_delete_cascades():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            r = new_run("del")
            cur.execute("INSERT INTO discovered_hosts (org_id, site_id, discovery_run_id, address) "
                        "VALUES (%s,%s,%s,'10.95.9.1'::inet)", (str(org_id), str(site_id), str(r)))
            cur.execute("INSERT INTO discovery_failures (org_id, site_id, discovery_run_id, subject, error) "
                        "VALUES (%s,%s,%s,'10.95.9.2','timeout')", (str(org_id), str(site_id), str(r)))
            cur.execute("DELETE FROM discovery_runs WHERE id=%s", (str(r),))
            n = q_one(cur, "SELECT count(*) FROM discovered_hosts WHERE discovery_run_id=%s", (str(r),))[0]
            m = q_one(cur, "SELECT count(*) FROM discovery_failures WHERE discovery_run_id=%s", (str(r),))[0]
            assert (n, m) == (0, 0), f"run delete did not cascade hosts+failures: {(n, m)}"

    # C. hosts ------------------------------------------------------------
    def t_host_dedup_and_promotion():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO discovered_hosts (org_id, site_id, discovery_run_id, address, sysobjectid, mac, promoted_device_id) "
                        "VALUES (%s,%s,%s,'10.95.0.5'::inet,'1.3.6.1.4.1.9','AA:BB:CC:DD:EE:01',%s)",
                        (str(org_id), str(site_id), str(runA_id), str(devA_id)))
            try:
                cur.execute("INSERT INTO discovered_hosts (org_id, site_id, discovery_run_id, address) "
                            "VALUES (%s,%s,%s,'10.95.0.5'::inet)", (str(org_id), str(site_id), str(runA_id)))
                dup = False
            except pgerr.UniqueViolation:
                dup = True
            assert dup, "duplicate (run,address) accepted"
            try:
                cur.execute("INSERT INTO discovered_hosts (org_id, site_id, discovery_run_id, address, promoted_device_id) "
                            "VALUES (%s,%s,%s,'10.95.0.6'::inet,%s)",
                            (str(org_id), str(site_id), str(runA_id), str(devB_id)))
                xo = False
            except pgerr.RaiseException as e:
                xo = "cross-org" in str(e)
            assert xo, "cross-org promotion accepted"
            d = q_one(cur, "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                           "VALUES (%s,%s,%s,'10.95.0.77'::inet,'network') RETURNING id",
                      (str(org_id), str(site_id), f"pd08-{UID}"))[0]
            h = q_one(cur, "INSERT INTO discovered_hosts (org_id, site_id, discovery_run_id, address, promoted_device_id) "
                           "VALUES (%s,%s,%s,'10.95.0.77'::inet,%s) RETURNING id",
                      (str(org_id), str(site_id), str(runA_id), str(d)))[0]
            cur.execute("DELETE FROM devices WHERE id=%s", (str(d),))
            row = q_one(cur, "SELECT promoted_device_id, org_id, site_id FROM discovered_hosts WHERE id=%s", (str(h),))
            assert row[0] is None and str(row[1]) == str(org_id) and str(row[2]) == str(site_id), row

    def t_promotion_race():
        barrier = threading.Barrier(3)
        outcomes = []

        def updater(dev):
            with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
                barrier.wait(10)
                try:
                    cur.execute("UPDATE discovered_hosts SET promoted_device_id=%s "
                                "WHERE discovery_run_id=%s AND address='10.95.0.5'::inet", (str(dev), str(runA_id)))
                    outcomes.append("ok")
                except Exception as e:  # noqa: BLE001
                    outcomes.append(f"err:{type(e).__name__}")

        ths = [threading.Thread(target=updater, args=(d,)) for d in (devA_id, devA2_id)]
        for th in ths:
            th.start()
        barrier.wait(10)
        for th in ths:
            th.join(20)
        assert sorted(outcomes) == ["ok", "ok"], f"concurrent pointer updates failed: {outcomes}"

    # D. links -------------------------------------------------------------
    def t_nosrc_matrix():
        new_link(devA_id, devA2_id, None, ifA2_id, "cdp")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                new_link(devA_id, devA2_id, None, ifA2_id, "cdp")
                dup = False
            except pgerr.UniqueViolation:
                dup = True
            assert dup, "duplicate nosrc link accepted"
            for src in ("lldp", "fdb", "arp"):
                new_link(devA_id, devA2_id, None, ifA2_id, src)
            n = q_one(cur, "SELECT count(*) FROM topology_links WHERE src_device_id=%s AND src_interface_id IS NULL",
                      (str(devA_id),))[0]
            assert n == 4, f"4 sources must coexist, got {n}"

    def t_iface_links_and_checks():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            new_link(devA_id, devA2_id, ifA_id, ifA2_id, "lldp", )
            new_link(devA_id, devA2_id, ifA_id, ifA2_id, "lldp")
            for bad_sql, params, exc, label in [
                ("INSERT INTO topology_links (org_id,site_id,src_device_id,dst_device_id,source) VALUES (%s,%s,%s,%s,'ospf')",
                 (str(org_id), str(site_id), str(devA_id), str(devA2_id)), pgerr.CheckViolation, "bad source"),
                ("INSERT INTO topology_links (org_id,site_id,src_device_id,dst_device_id,source,confidence) VALUES (%s,%s,%s,%s,'cdp',101)",
                 (str(org_id), str(site_id), str(devA_id), str(devA2_id)), pgerr.CheckViolation, "conf>100"),
                ("INSERT INTO topology_links (org_id,site_id,src_device_id,dst_device_id,source,status) VALUES (%s,%s,%s,%s,'cdp','bogus')",
                 (str(org_id), str(site_id), str(devA_id), str(devA2_id)), pgerr.CheckViolation, "bad status"),
                ("INSERT INTO topology_links (org_id,site_id,src_device_id,dst_device_id,source) VALUES (%s,%s,%s,%s,'cdp')",
                 (str(org_id), str(site_id), str(devB_id), str(devA_id)), pgerr.ForeignKeyViolation, "xo device"),
                ("INSERT INTO topology_links (org_id,site_id,src_device_id,dst_device_id,src_interface_id,source) VALUES (%s,%s,%s,%s,%s,'cdp')",
                 (str(org_id), str(site_id), str(devA_id), str(devA2_id), str(ifB_id)), pgerr.ForeignKeyViolation, "xo iface"),
            ]:
                try:
                    cur.execute(bad_sql, params)
                except exc:
                    pass
                else:
                    raise AssertionError(f"{label} accepted")

    def t_confirm_flow_and_history():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            lid = new_link(devA2_id, devA_id, None, ifA_id, "fdb")
            row = q_one(cur, "SELECT status FROM topology_links WHERE id=%s", (str(lid),))
            assert row[0] == "proposed", row
            cur.execute("UPDATE topology_links SET status='confirmed', confidence=80 WHERE id=%s", (str(lid),))
            cur.execute("INSERT INTO link_history (org_id, site_id, link_id, change, detail) VALUES (%s,%s,%s,'confirmed','{\"by\":\"op\"}')",
                        (str(org_id), str(site_id), str(lid)))
            cur.execute("UPDATE topology_links SET status='rejected' WHERE id=%s", (str(lid),))
            cur.execute("INSERT INTO link_history (org_id, site_id, link_id, change) VALUES (%s,%s,%s,'rejected: stale')",
                        (str(org_id), str(site_id), str(lid)))
            n = q_one(cur, "SELECT count(*) FROM link_history WHERE link_id=%s", (str(lid),))[0]
            assert n == 2, f"history must append, got {n}"
            try:
                cur.execute("INSERT INTO link_history (org_id, site_id, link_id, change) VALUES (%s,%s,%s,'x')",
                            (str(org_id), str(site_id), str(uuid.uuid4())))
                dangling = False
            except pgerr.ForeignKeyViolation:
                dangling = True
            assert dangling, "dangling link_history accepted"
            cur.execute("DELETE FROM topology_links WHERE id=%s", (str(lid),))
            n = q_one(cur, "SELECT count(*) FROM link_history WHERE link_id=%s", (str(lid),))[0]
            assert n == 0, "link delete did not cascade history"

    def t_device_delete_cascades_links():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            d = q_one(cur, "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                           "VALUES (%s,%s,%s,'10.95.0.88'::inet,'network') RETURNING id",
                      (str(org_id), str(site_id), f"ldel-{UID}"))[0]
            lid = new_link(devA_id, d, None, None, "arp")
            cur.execute("INSERT INTO link_history (org_id, site_id, link_id, change) VALUES (%s,%s,%s,'seen')",
                        (str(org_id), str(site_id), str(lid)))
            cur.execute("DELETE FROM devices WHERE id=%s", (str(d),))
            n = q_one(cur, "SELECT count(*) FROM topology_links WHERE id=%s", (str(lid),))[0]
            m = q_one(cur, "SELECT count(*) FROM link_history WHERE link_id=%s", (str(lid),))[0]
            assert (n, m) == (0, 0), f"device delete must cascade links+history: {(n, m)}"

    # E. snapshots ----------------------------------------------------------
    def t_arp_matrix():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO arp_snapshots (org_id, site_id, device_id, interface_id, ip, mac, vlan) "
                        "VALUES (%s,%s,%s,%s,'10.95.0.60'::inet,'AA:BB:CC:DD:EE:60',10)",
                        (str(org_id), str(site_id), str(devA_id), str(ifA_id)))
            cur.execute("INSERT INTO arp_snapshots (org_id, site_id, device_id, ip, mac) "
                        "VALUES (%s,%s,%s,'10.95.0.61'::inet,'AA:BB:CC:DD:EE:61')",
                        (str(org_id), str(site_id), str(devA_id)))
            cur.execute("INSERT INTO arp_snapshots (org_id, site_id, device_id, ip, mac, vlan) "
                        "VALUES (%s,%s,%s,'10.95.0.60'::inet,'AA:BB:CC:DD:EE:60',10)",
                        (str(org_id), str(site_id), str(devA_id)))
            for bad_sql, params, exc, label in [
                ("INSERT INTO arp_snapshots (org_id,site_id,device_id,interface_id) VALUES (%s,%s,%s,%s)",
                 (str(org_id), str(site_id), str(devA_id), str(ifB_id)), pgerr.ForeignKeyViolation, "xo iface"),
                ("INSERT INTO arp_snapshots (org_id,site_id,device_id,vlan) VALUES (%s,%s,%s,5000)",
                 (str(org_id), str(site_id), str(devA_id)), pgerr.CheckViolation, "vlan range"),
                ("INSERT INTO arp_snapshots (org_id,site_id,device_id) VALUES (%s,%s,%s)",
                 (str(org_id), str(site_id), str(devB_id)), pgerr.ForeignKeyViolation, "xo device"),
            ]:
                try:
                    cur.execute(bad_sql, params)
                except exc:
                    pass
                else:
                    raise AssertionError(f"{label} accepted")

    def t_mac_matrix():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cols = [r[0] for r in cur.execute("SELECT column_name FROM information_schema.columns "
                                              "WHERE table_schema='public' AND table_name='mac_snapshots'").fetchall()]
            assert "ip" not in cols and len(cols) == 8, cols
            for _ in range(2):
                cur.execute("INSERT INTO mac_snapshots (org_id, site_id, device_id, interface_id, mac, vlan) "
                            "VALUES (%s,%s,%s,%s,'AA:BB:CC:DD:EE:70',20)",
                            (str(org_id), str(site_id), str(devA_id), str(ifA_id)))

    def t_snapshot_cleanup():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for tbl in ("arp_snapshots", "mac_snapshots"):
                cur.execute(f"INSERT INTO {tbl} (org_id, site_id, device_id, mac, observed_at) "
                            "VALUES (%s,%s,%s,'AA:BB:CC:DD:EE:99',now()-INTERVAL '31 days'),"
                            "(%s,%s,%s,'AA:BB:CC:DD:EE:98',now()-INTERVAL '40 days')",
                            (str(org_id), str(site_id), str(devA_id), str(org_id), str(site_id), str(devA_id)))
                cur.execute(f"DELETE FROM {tbl} WHERE ctid IN "
                            f"(SELECT ctid FROM {tbl} WHERE observed_at < now() - INTERVAL '30 days' LIMIT 1000)")
                assert cur.rowcount == 2, f"{tbl}: removed {cur.rowcount}, expected 2"
                n = q_one(cur, f"SELECT count(*) FROM {tbl} WHERE observed_at >= now() - INTERVAL '30 days'")[0]
                assert n >= 2, f"{tbl}: fresh rows lost (n={n})"
            try:
                cur.execute("DELETE FROM arp_snapshots WHERE observed_at < now() LIMIT 10")
            except pgerr.SyntaxError:
                pass
            else:
                raise AssertionError("DELETE..LIMIT accepted")

    # F. failures (Gate-6 Option A locked) ------------------------------------
    def t_failures_locked():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("INSERT INTO discovery_failures (org_id,site_id,discovery_run_id,subject,error) "
                            "VALUES (%s,%s,NULL,%s,'x')", (str(org_id), str(site_id), "10.95.0.99"))
                nullok = False
            except pgerr.NotNullViolation:
                nullok = True
            assert nullok, "NULL discovery_run_id accepted (Gate 6A violated)"
            cur.execute("INSERT INTO discovery_failures (org_id,site_id,discovery_run_id,device_id,subject,error) "
                        "VALUES (%s,%s,%s,%s,%s,'snmp timeout')",
                        (str(org_id), str(site_id), str(runA_id), str(devA_id), "10.95.0.5"))
            try:
                cur.execute("INSERT INTO discovery_failures (org_id,site_id,discovery_run_id,device_id,subject,error) "
                            "VALUES (%s,%s,%s,%s,%s,'x')",
                            (str(org_id), str(site_id), str(runA_id), str(devB_id), "10.95.0.5"))
                xo = False
            except pgerr.ForeignKeyViolation:
                xo = True
            assert xo, "cross-org failure device accepted (no trigger needed)"
            try:
                cur.execute("INSERT INTO discovery_failures (org_id,site_id,discovery_run_id,subject,error) "
                            "VALUES (%s,%s,%s,NULL,'x')", (str(org_id), str(site_id), str(runA_id)))
                nosub = False
            except pgerr.NotNullViolation:
                nosub = True
            assert nosub, "NULL subject accepted"
            try:
                cur.execute("INSERT INTO discovery_failures (org_id,site_id,discovery_run_id,subject,error) "
                            "VALUES (%s,%s,%s,%s,NULL)", (str(org_id), str(site_id), str(runA_id), "10.95.0.5"))
                noerr = False
            except pgerr.NotNullViolation:
                noerr = True
            assert noerr, "NULL error accepted"
            d = q_one(cur, "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
                           "VALUES (%s,%s,%s,'10.95.0.78'::inet,'network') RETURNING id",
                      (str(org_id), str(site_id), f"fd08-{UID}"))[0]
            f = q_one(cur, "INSERT INTO discovery_failures (org_id,site_id,discovery_run_id,device_id,subject,error) "
                           "VALUES (%s,%s,%s,%s,%s,'x') RETURNING id",
                      (str(org_id), str(site_id), str(runA_id), str(d), "10.95.0.78"))[0]
            cur.execute("DELETE FROM devices WHERE id=%s", (str(d),))
            row = q_one(cur, "SELECT device_id, org_id, site_id FROM discovery_failures WHERE id=%s", (str(f),))
            assert row[0] is None and str(row[1]) == str(org_id) and str(row[2]) == str(site_id), \
                f"device delete must null ONLY device_id: {row}"

    # G. discovery_history completion ------------------------------------------
    def t_history_fk_completion():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            # Pre-existing NULL rows (seeded by 03-era writes) stay valid.
            cur.execute("INSERT INTO discovery_history (org_id, site_id, method) VALUES (%s,%s,'ping')",
                        (str(org_id), str(site_id)))
            # Valid run reference accepted.
            cur.execute("INSERT INTO discovery_history (org_id, site_id, discovery_run_id, method) "
                        "VALUES (%s,%s,%s,'snmp')", (str(org_id), str(site_id), str(runA_id)))
            # Dangling non-NULL reference rejected.
            try:
                cur.execute("INSERT INTO discovery_history (org_id, site_id, discovery_run_id, method) "
                            "VALUES (%s,%s,%s,'arp')", (str(org_id), str(site_id), str(uuid.uuid4())))
                dangling = False
            except pgerr.ForeignKeyViolation:
                dangling = True
            assert dangling, "dangling discovery_run_id accepted"
            # Cross-org run rejected by composite FK.
            runB = new_run("orgB", org=org2_id, site=site2_id)
            try:
                cur.execute("INSERT INTO discovery_history (org_id, site_id, discovery_run_id, method) "
                            "VALUES (%s,%s,%s,'cdp')", (str(org_id), str(site_id), str(runB)))
                xo = False
            except pgerr.ForeignKeyViolation:
                xo = True
            assert xo, "cross-org run reference accepted"

    def t_history_cascade_and_deferred():
        r = new_run("hcascade")
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute("INSERT INTO discovery_history (org_id, site_id, discovery_run_id, method) "
                        "VALUES (%s,%s,%s,'lldp')", (str(org_id), str(site_id), str(r)))
            cur.execute("DELETE FROM discovery_runs WHERE id=%s", (str(r),))
            n = q_one(cur, "SELECT count(*) FROM discovery_history WHERE discovery_run_id=%s", (str(r),))[0]
            assert n == 0, "run delete did not cascade discovery_history"
        # DEFERRABLE INITIALLY DEFERRED: history-then-run same txn commits.
        k = uuid.uuid4()
        with psycopg.connect(DBURL) as c, c.cursor() as cur:  # explicit txn
            cur.execute("INSERT INTO discovery_history (org_id, site_id, discovery_run_id, method) "
                        "VALUES (%s,%s,%s,'fdb')", (str(org_id), str(site_id), str(k)))
            cur.execute("INSERT INTO discovery_runs (id, org_id, site_id, status) VALUES (%s,%s,%s,'done')",
                        (str(k), str(org_id), str(site_id)))
            c.commit()

    for name, fn in [
        ("run CHECKs + no DB running-guard", t_run_checks),
        ("run delete cascades hosts+failures", t_run_delete_cascades),
        ("host dedup + promotion pointer", t_host_dedup_and_promotion),
        ("concurrent promotion updates", t_promotion_race),
        ("nosrc guard matrix", t_nosrc_matrix),
        ("interface links + CHECKs + tenant FKs", t_iface_links_and_checks),
        ("confirm flow + link_history", t_confirm_flow_and_history),
        ("device delete cascades links+history", t_device_delete_cascades_links),
        ("arp matrix", t_arp_matrix),
        ("mac matrix (twin minus ip)", t_mac_matrix),
        ("snapshot 30d ctid cleanup", t_snapshot_cleanup),
        ("failures Gate-6 locked + column-list SET NULL", t_failures_locked),
        ("history FK completion", t_history_fk_completion),
        ("history cascade + deferred order-free", t_history_cascade_and_deferred),
    ]:
        check(name, fn)

    # H. grants -----------------------------------------------------------------
    def t_role_grants():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for set_role in ("SET ROLE app_role", "SET ROLE svc_ingest"):
                cur.execute(set_role)
                try:
                    for tbl in TABLES_08:
                        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(tbl)))
                        cur.fetchone()
                finally:
                    cur.execute("RESET ROLE")
        with admin_cursor() as cur:
            provision_org(cur, org_id, (site_id,))
        with tenant_cursor(API_ROLE, org_id) as cur:
            cur.execute("INSERT INTO discovery_runs (org_id, site_id, status) VALUES (%s,%s,'pending')",
                        (str(org_id), str(site_id)))

    check("role grants intact", t_role_grants)

    # I. deferrals -----------------------------------------------------------------
    def t_deferrals_intact():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            assert q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' "
                              "AND tablename='metric_defs'")[0] == 0, "metric_defs placeholder created"
            has10 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='10_ops'")[0] == 1
            for t in ("dlq_entries", "pollers"):
                n10 = q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename=%s",
                            (t,))[0]
                assert (n10 == 1) == has10, f"{t} presence must follow 10 applied={has10}"
            nvw = q_one(cur, "SELECT count(*) FROM pg_views WHERE schemaname='public' "
                             "AND viewname='worker_sites'")[0]
            assert (nvw == 1) == has10, f"worker_sites presence must follow 10 applied={has10}"
            has09 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='09_users_security'")[0] == 1
            for t in ("users", "audit_log"):
                n09 = q_one(cur, "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename=%s",
                            (t,))[0]
                assert (n09 == 1) == has09, f"{t} presence must follow 09 applied={has09}"
            n = q_one(cur, "SELECT count(*) FROM pg_constraint c JOIN pg_attribute a "
                           "ON a.attrelid=c.conrelid AND a.attnum=ANY(c.conkey) "
                           "WHERE c.conrelid='alert_acks'::regclass AND c.contype='f' "
                           "AND a.attname='acked_by'")[0]
            has09 = q_one(cur, "SELECT count(*) FROM schema_migrations WHERE version_num='09_users_security'")[0] == 1
            if has09:
                assert n == 1, "acked_by FK must exist once 09 applied"
            else:
                assert n == 0, "acked_by FK must stay deferred to stage 09"
            n = q_one(cur, "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' "
                           "AND table_name IN ('discovery_runs','discovered_hosts','topology_links','link_history',"
                           "'arp_snapshots','mac_snapshots','discovery_failures') AND data_type='bytea'")[0]
            assert n == 0, "08 tables must hold no secret bytes"
            n = q_one(cur, "SELECT count(*) FROM timescaledb_information.hypertables "
                           "WHERE hypertable_schema='public' AND hypertable_name IN "
                           "('discovery_runs','discovered_hosts','topology_links','link_history',"
                           "'arp_snapshots','mac_snapshots','discovery_failures')")[0]
            assert n == 0, "08 tables must not be hypertables"

    check("deferrals intact", t_deferrals_intact)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
