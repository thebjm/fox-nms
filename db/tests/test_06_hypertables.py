#!/usr/bin/env python3
"""Automated tests for migration 06_hypertables. Safe practices only:
- DATABASE_URL from env, never committed.
- All value interpolation via psycopg %s params (no f-string SQL).
- Disposable test DB only.
- metric_defs remains deferred (Decision 5): its absence is expected.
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
TABLES_06 = ("metric_if", "metric_host", "metric_sensor", "metric_icmp", "log_raw")

with psycopg.connect(DBURL, autocommit=True) as admin:
    # A. critical objects ------------------------------------------------
    def t_tables():
        cur = admin.cursor()
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN "
            "('metric_if','metric_host','metric_sensor','metric_icmp','log_raw')"
        )
        got = {r[0] for r in cur.fetchall()}
        assert len(got) == 5, f"missing tables: {got}"

    def t_version():
        row = q_one(admin.cursor(), "SELECT count(*) FROM schema_migrations WHERE version_num = '06_hypertables'")
        assert row[0] == 1, "06_hypertables not recorded"

    def t_metric_defs_deferred():
        cur = admin.cursor()
        cur.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename='metric_defs'")
        assert cur.fetchone()[0] == 0, "metric_defs must remain deferred (no placeholder)"

    def t_hypertables():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for tbl in TABLES_06:
                cur.execute(
                    "SELECT count(*) FROM timescaledb_information.hypertables "
                    "WHERE hypertable_schema='public' AND hypertable_name=%s",
                    (tbl,),
                )
                assert cur.fetchone()[0] == 1, f"{tbl} not a hypertable"

    def t_chunks_1day():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for tbl in TABLES_06:
                n = q_one(
                    cur,
                    "SELECT count(*) FROM timescaledb_information.dimensions "
                    "WHERE hypertable_name=%s AND time_interval = INTERVAL '1 day'",
                    (tbl,),
                )[0]
                assert n >= 1, f"{tbl} missing 1-day chunk interval"

    def t_compression_disabled():
        # Stage 11 amendment (owner-approved): compression is disabled on all
        # five hypertables so RLS can be enabled; tests are release-blocking.
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for tbl in TABLES_06:
                row = q_one(
                    cur,
                    "SELECT compression_enabled FROM timescaledb_information.hypertables "
                    "WHERE hypertable_schema='public' AND hypertable_name=%s",
                    (tbl,),
                )
                assert row is not None, f"{tbl} missing from hypertables"
                assert row[0] is False, f"{tbl} compression_enabled={row[0]!r}"

    def t_policy_jobs():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for tbl in TABLES_06:
                n = q_one(
                    cur,
                    "SELECT count(*) FROM timescaledb_information.jobs WHERE hypertable_name=%s",
                    (tbl,),
                )[0]
                assert n == 1, f"{tbl} has {n} policy jobs (expected retention only)"
                has_c = q_one(
                    cur,
                    "SELECT count(*) FROM timescaledb_information.jobs "
                    "WHERE hypertable_name=%s AND proc_name='policy_compression'",
                    (tbl,),
                )[0]
                has_r = q_one(
                    cur,
                    "SELECT count(*) FROM timescaledb_information.jobs "
                    "WHERE hypertable_name=%s AND proc_name='policy_retention'",
                    (tbl,),
                )[0]
                assert has_c == 0 and has_r == 1, f"{tbl} policies misregistered"

    def t_indexes():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for idx in (
                "metric_if_lookup_idx",
                "metric_host_lookup_idx",
                "metric_sensor_lookup_idx",
                "metric_icmp_lookup_idx",
                "log_raw_lookup_idx",
                "log_raw_tsv_gin",
            ):
                n = q_one(cur, "SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname=%s", (idx,))[0]
                assert n == 1, f"{idx} missing"

    def t_tsv_trigger_unrestricted():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            definition = q_one(
                cur,
                "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname='trg_log_raw_tsv' AND NOT tgisinternal",
            )[0]
            assert "INSERT OR UPDATE ON" in definition and "log_raw" in definition, definition
            assert "UPDATE OF" not in definition, f"column-scoped trigger: {definition}"

    check("06 tables exist", t_tables)
    check("06 version recorded", t_version)
    check("metric_defs deferred (absent as decided)", t_metric_defs_deferred)
    check("all 5 are hypertables", t_hypertables)
    check("1-day chunk intervals", t_chunks_1day)
    check("compression disabled (Stage 11 amendment)", t_compression_disabled)
    check("retention jobs registered (no compression jobs)", t_policy_jobs)
    check("lookup + GIN indexes present", t_indexes)
    check("tsv trigger unrestricted", t_tsv_trigger_unrestricted)

    # Seed org/site/device/interface --------------------------------------
    org_id = uuid.uuid4()
    with admin.cursor() as cur:
        cur.execute("INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)", (str(org_id), f"h06-org-{UID}", f"h06-org-{UID}"))
        cur.execute(
            "INSERT INTO sites (org_id, name, slug) VALUES (%s, %s, %s) RETURNING id",
            (str(org_id), f"h06-site-{UID}", f"h06-site-{UID}"),
        )
        site_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO devices (org_id, site_id, hostname, mgmt_ip, device_type) "
            "VALUES (%s, %s, %s, %s::inet, 'network') RETURNING id",
            (str(org_id), str(site_id), f"h06-dev-{UID}", "10.97.0.1"),
        )
        dev_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO interfaces (org_id, site_id, device_id, ifname, current_ifindex) VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (str(org_id), str(site_id), str(dev_id), "Gig0/1", 1),
        )
        iface_id = cur.fetchone()[0]

    # B. writes: plain insert + G3 end-to-end --------------------------------
    def t_plain_insert():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO metric_if (time, org_id, site_id, device_id, interface_id, ifindex_snapshot, metric, value) "
                "VALUES (now(),%s,%s,%s,%s,1,'ifHCInOctets',42.0)",
                (str(org_id), str(site_id), str(dev_id), str(iface_id)),
            )
            cur.execute(
                "INSERT INTO metric_host (time, org_id, site_id, device_id, metric, value, label) "
                "VALUES (now(),%s,%s,%s,'cpu.util',11.0,'avg')",
                (str(org_id), str(site_id), str(dev_id)),
            )
            cur.execute(
                "INSERT INTO metric_sensor (time, org_id, site_id, device_id, sensor_name, metric, value, unit) "
                "VALUES (now(),%s,%s,%s,'temp_cpu0','celsius',55.0,'C')",
                (str(org_id), str(site_id), str(dev_id)),
            )
            cur.execute(
                "INSERT INTO metric_icmp (time, org_id, site_id, device_id, metric, value) "
                "VALUES (now(),%s,%s,%s,'rtt_ms',1.2)",
                (str(org_id), str(site_id), str(dev_id)),
            )

    def t_g3_end_to_end():
        key = f"h06-g3-{UID}"
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "WITH reg AS (INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id) "
                "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING idempotency_key) "
                "INSERT INTO metric_if (time, org_id, site_id, device_id, interface_id, ifindex_snapshot, metric, value) "
                "SELECT now(),%s,%s,%s,%s,1,'ifHCOutOctets',7.0 WHERE EXISTS (SELECT 1 FROM reg)",
                (key, str(org_id), str(site_id), str(org_id), str(site_id), str(dev_id), str(iface_id)),
            )
            assert cur.rowcount == 1, "first gated write must insert"
            cur.execute(
                "WITH reg AS (INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id) "
                "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING idempotency_key) "
                "INSERT INTO metric_if (time, org_id, site_id, device_id, interface_id, ifindex_snapshot, metric, value) "
                "SELECT now(),%s,%s,%s,%s,1,'ifHCOutOctets',7.0 WHERE EXISTS (SELECT 1 FROM reg)",
                (key, str(org_id), str(site_id), str(org_id), str(site_id), str(dev_id), str(iface_id)),
            )
            assert cur.rowcount == 0, "replay must write 0 rows"

    def t_write_rollback():
        with psycopg.connect(DBURL) as c, c.cursor() as cur:  # txn block
            cur.execute(
                "INSERT INTO metric_icmp (time, org_id, site_id, device_id, metric, value) "
                "VALUES (now(),%s,%s,%s,'rtt_ms',9.9)",
                (str(org_id), str(site_id), str(dev_id)),
            )
            try:
                cur.execute("THIS_IS_NOT_SQL")
            except psycopg.errors.SyntaxError:
                pass
            c.rollback()
        with psycopg.connect(DBURL, autocommit=True) as c2, c2.cursor() as cur2:
            n = q_one(cur2, "SELECT count(*) FROM metric_icmp WHERE value=9.9 AND device_id=%s", (str(dev_id),))[0]
            assert n == 0, "partial metric row survived rollback"

    def t_killed_write_rolls_back():
        import threading

        key = f"h06-kill-{UID}"
        started = threading.Event()
        pid_holder = {}

        def victim():
            with psycopg.connect(DBURL, autocommit=False) as c, c.cursor() as cur:
                pid_holder["pid"] = q_one(cur, "SELECT pg_backend_pid()")[0]
                started.set()
                cur.execute(
                    "INSERT INTO ingest_idempotency (idempotency_key, org_id, site_id) VALUES (%s,%s,%s)",
                    (key, str(org_id), str(site_id)),
                )
                cur.execute(
                    "INSERT INTO metric_host (time, org_id, site_id, device_id, metric, value) "
                    "VALUES (now(),%s,%s,%s,'mem.used_pct',66.0)",
                    (str(org_id), str(site_id), str(dev_id)),
                )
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
            n = q_one(cur2, "SELECT count(*) FROM metric_host WHERE metric='mem.used_pct' AND device_id=%s", (str(dev_id),))[0]
            assert n == 0, "killed-txn metric row survived"
            m = q_one(cur2, "SELECT count(*) FROM ingest_idempotency WHERE idempotency_key=%s", (key,))[0]
            assert m == 0, "killed-txn registry row survived"

    # C. log_raw search ---------------------------------------------------------
    def t_tsv_on_insert():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                "INSERT INTO log_raw (time, org_id, site_id, source_ip, hostname, facility, severity, message) "
                "VALUES (now(),%s,%s,'10.97.0.9'::inet,%s,'daemon','critical',%s)",
                (str(org_id), str(site_id), f"h06-dev-{UID}", f"link down on uplink-{UID}"),
            )
            n = q_one(
                cur,
                "SELECT count(*) FROM log_raw WHERE message_tsv @@ to_tsquery('english',%s)",
                ("uplink",),
            )[0]
            assert n >= 1, "tsvector @@ query found nothing"

    def t_tsv_on_message_update():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            rid = q_one(
                cur,
                "INSERT INTO log_raw (time, org_id, site_id, message) VALUES (now(),%s,%s,%s) RETURNING message_tsv",
                (str(org_id), str(site_id), f"original wording-{UID}"),
            )[0]
            assert rid is not None
            cur.execute(
                "UPDATE log_raw SET message=%s WHERE message=%s",
                (f"rewritten wording-{UID}", f"original wording-{UID}"),
            )
            n = q_one(cur, "SELECT count(*) FROM log_raw WHERE message_tsv @@ to_tsquery('english',%s)", ("rewritten",))[0]
            assert n >= 1, "tsv not recomputed on message UPDATE"

    def t_tsv_direct_write_overridden():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            msg = f"authentic event-{UID}"
            cur.execute(
                "INSERT INTO log_raw (time, org_id, site_id, message) VALUES (now(),%s,%s,%s)",
                (str(org_id), str(site_id), msg),
            )
            cur.execute(
                "UPDATE log_raw SET message_tsv = to_tsvector('english','fabricated') WHERE message=%s",
                (msg,),
            )
            n_fab = q_one(cur, "SELECT count(*) FROM log_raw WHERE message_tsv @@ to_tsquery('english',%s)", ("fabricated",))[0]
            assert n_fab == 0, "fabricated tsvector persisted"
            n_real = q_one(cur, "SELECT count(*) FROM log_raw WHERE message=%s AND message_tsv @@ to_tsquery('english',%s)", (msg, "authentic"))[0]
            assert n_real >= 1, "authentic tsvector lost"
            cur.execute("UPDATE log_raw SET message_tsv = NULL WHERE message=%s", (msg,))
            n_null = q_one(cur, "SELECT count(*) FROM log_raw WHERE message=%s AND message_tsv IS NULL", (msg,))[0]
            assert n_null == 0, "NULL tsvector persisted"

    def t_tenant_columns():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            row = q_one(
                cur,
                "SELECT org_id, site_id, device_id FROM metric_if WHERE device_id=%s LIMIT 1",
                (str(dev_id),),
            )
            assert row is not None and str(row[0]) == str(org_id) and str(row[1]) == str(site_id), row

    # D. negatives -----------------------------------------------------------------
    def t_hypertable_unique_fails():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("CREATE UNIQUE INDEX h06_neg_uniq ON metric_if (device_id, metric)")
            except psycopg.errors.DatabaseError as e:
                msg = str(e).lower()
                assert "unique index" in msg or "hypertable" in msg, str(e)
            else:
                raise AssertionError("UNIQUE on hypertable accepted")

    def t_volatile_partial_index_fails():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            try:
                cur.execute("CREATE INDEX h06_neg_vol ON metric_if (device_id) WHERE time > now() - INTERVAL '1 day'")
            except psycopg.errors.InvalidObjectDefinition:
                pass
            else:
                raise AssertionError("volatile partial predicate accepted")

    # E. grants ------------------------------------------------------------------------
    def t_role_grants():
        with psycopg.connect(DBURL, autocommit=True) as c, c.cursor() as cur:
            for set_role in ("SET ROLE app_role", "SET ROLE svc_ingest"):
                cur.execute(set_role)
                try:
                    for tbl in ("metric_if", "metric_host", "metric_sensor", "metric_icmp", "log_raw"):
                        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(tbl)))
                        cur.fetchone()
                finally:
                    cur.execute("RESET ROLE")

    for name, fn in [
        ("plain inserts all metric tables", t_plain_insert),
        ("G3 gated write + replay 0 rows", t_g3_end_to_end),
        ("metric write rollback", t_write_rollback),
        ("killed write rolls back", t_killed_write_rolls_back),
        ("tsv maintained on insert", t_tsv_on_insert),
        ("tsv recomputed on message update", t_tsv_on_message_update),
        ("direct tsv write overridden", t_tsv_direct_write_overridden),
        ("tenant columns stored", t_tenant_columns),
        ("UNIQUE on hypertable rejected", t_hypertable_unique_fails),
        ("volatile partial index rejected", t_volatile_partial_index_fails),
        ("role grants intact", t_role_grants),
    ]:
        check(name, fn)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
