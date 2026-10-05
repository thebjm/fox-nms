-- NMS migration 06_hypertables.sql (Rev.4 §8 + locked Stage 06 decisions, stages 01-06)
-- Tables: metric_if (Rev.4 §8 verbatim), metric_host, metric_sensor, metric_icmp,
--         log_raw (locked MODEL PROPOSALs) — all TimescaleDB hypertables.
-- SCOPE DECISION (locked): metric_defs remains INTENTIONALLY DEFERRED (see 05).
-- No metric_defs table or placeholder is created here. Aggregates (_v1) belong
-- to stage 12. RLS belongs to stage 11.
-- Forward-only, idempotent. No hypertable FKs (chunks cannot safely reference
-- OLTP parents); tenancy is columnar (org_id/site_id/device_id) plus the
-- stage-05 idempotency-registry gate. No UNIQUE/PK without time.
-- Order per both designs: table -> create_hypertable (1 day) -> indexes ->
-- compression config -> compression policy (7d) -> retention policy
-- (metrics 14d, logs 30d).
-- Syntax note (verified live on timescale/timescaledb:2.15.3-pg16):
-- add_retention_policy() takes if_not_exists on this minor (Rev.4 §8 wrote
-- if_exists, which is invalid here). Compression uses the pre-2.18 storage
-- parameter API: ALTER TABLE ... SET (timescaledb.compress, ...).
-- TTL cleanup for registries stays scheduler-owned ctid batches (see 05).

-- ---------------------------------------------------------------- guard
-- Fail on pre-existing Stage 06 tables not recorded by this migration.
DO $$
BEGIN
  IF to_regclass('public.schema_migrations') IS NULL THEN
    IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
               AND tablename IN ('metric_if','metric_host','metric_sensor','metric_icmp','log_raw')) THEN
      RAISE EXCEPTION '06_hypertables guard: pre-existing hypertables not managed by migrations';
    END IF;
  ELSIF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
                AND tablename IN ('metric_if','metric_host','metric_sensor','metric_icmp','log_raw'))
        AND NOT EXISTS (SELECT FROM schema_migrations WHERE version_num = '06_hypertables') THEN
    RAISE EXCEPTION '06_hypertables guard: pre-existing hypertables not managed by migrations';
  END IF;
END
$$;

-- ---------------------------------------------------------------- metric_if (Rev.4 §8 verbatim)
CREATE TABLE IF NOT EXISTS metric_if(
  time TIMESTAMPTZ NOT NULL,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  interface_id UUID NOT NULL,
  ifindex_snapshot INT NOT NULL,
  metric TEXT NOT NULL,
  value DOUBLE PRECISION NOT NULL,
  sys_uptime BIGINT,
  counter_bits SMALLINT CHECK (counter_bits IS NULL OR counter_bits IN (32, 64))
);

-- ---------------------------------------------------------------- metric_host (locked proposal, device grain)
CREATE TABLE IF NOT EXISTS metric_host(
  time TIMESTAMPTZ NOT NULL,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  metric TEXT NOT NULL,
  value DOUBLE PRECISION NOT NULL,
  label TEXT,
  sys_uptime BIGINT
);

-- ---------------------------------------------------------------- metric_sensor (locked proposal, sensor grain)
CREATE TABLE IF NOT EXISTS metric_sensor(
  time TIMESTAMPTZ NOT NULL,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  sensor_name TEXT NOT NULL,
  metric TEXT NOT NULL,
  value DOUBLE PRECISION NOT NULL,
  unit TEXT
);

-- ---------------------------------------------------------------- metric_icmp (locked proposal, probe grain)
CREATE TABLE IF NOT EXISTS metric_icmp(
  time TIMESTAMPTZ NOT NULL,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  metric TEXT NOT NULL,
  value DOUBLE PRECISION NOT NULL,
  target INET
);

-- ---------------------------------------------------------------- log_raw (locked proposal + tsvector search)
CREATE TABLE IF NOT EXISTS log_raw(
  time TIMESTAMPTZ NOT NULL,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  source_ip INET,
  hostname TEXT,
  facility TEXT,
  severity TEXT,
  trap_oid TEXT,
  message TEXT NOT NULL,
  message_tsv TSVECTOR,
  detail JSONB NOT NULL DEFAULT '{}'
);

-- ---------------------------------------------------------------- hypertables (1-day chunks)
SELECT create_hypertable('metric_if', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
SELECT create_hypertable('metric_host', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
SELECT create_hypertable('metric_sensor', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
SELECT create_hypertable('metric_icmp', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
SELECT create_hypertable('log_raw', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);

-- ---------------------------------------------------------------- indexes
CREATE INDEX IF NOT EXISTS metric_if_lookup_idx ON metric_if (device_id, interface_id, metric, time DESC);
CREATE INDEX IF NOT EXISTS metric_host_lookup_idx ON metric_host (device_id, metric, time DESC);
CREATE INDEX IF NOT EXISTS metric_sensor_lookup_idx ON metric_sensor (device_id, sensor_name, metric, time DESC);
CREATE INDEX IF NOT EXISTS metric_icmp_lookup_idx ON metric_icmp (device_id, metric, time DESC);
CREATE INDEX IF NOT EXISTS log_raw_tsv_gin ON log_raw USING GIN (message_tsv);
CREATE INDEX IF NOT EXISTS log_raw_lookup_idx ON log_raw (org_id, site_id, time DESC);

-- ---------------------------------------------------------------- log_raw tsvector trigger (unrestricted firing)
-- message_tsv is always database-maintained: firing on every UPDATE (not just
-- OF message) means a directly written inconsistent/NULL value is recomputed
-- from message before the row is stored. Trigger, not GENERATED (F3 rule:
-- generation requires IMMUTABLE expressions).
CREATE OR REPLACE FUNCTION set_log_raw_tsv() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.message_tsv := to_tsvector('english', coalesce(NEW.message, ''));
  RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS trg_log_raw_tsv ON log_raw;
CREATE TRIGGER trg_log_raw_tsv BEFORE INSERT OR UPDATE ON log_raw
  FOR EACH ROW EXECUTE FUNCTION set_log_raw_tsv();

-- ---------------------------------------------------------------- compression config (pre-2.18 storage-parameter API)
ALTER TABLE metric_if SET (
  timescaledb.compress,
  timescaledb.compress_segmentby = 'device_id',
  timescaledb.compress_orderby = 'time DESC'
);
ALTER TABLE metric_host SET (
  timescaledb.compress,
  timescaledb.compress_segmentby = 'device_id',
  timescaledb.compress_orderby = 'time DESC'
);
ALTER TABLE metric_sensor SET (
  timescaledb.compress,
  timescaledb.compress_segmentby = 'device_id',
  timescaledb.compress_orderby = 'time DESC'
);
ALTER TABLE metric_icmp SET (
  timescaledb.compress,
  timescaledb.compress_segmentby = 'device_id',
  timescaledb.compress_orderby = 'time DESC'
);
ALTER TABLE log_raw SET (
  timescaledb.compress,
  timescaledb.compress_segmentby = 'org_id,site_id',
  timescaledb.compress_orderby = 'time DESC'
);

-- ---------------------------------------------------------------- compression + retention policies (7d / 14d metrics / 30d logs)
SELECT add_compression_policy('metric_if', INTERVAL '7 days', if_not_exists => TRUE);
SELECT add_compression_policy('metric_host', INTERVAL '7 days', if_not_exists => TRUE);
SELECT add_compression_policy('metric_sensor', INTERVAL '7 days', if_not_exists => TRUE);
SELECT add_compression_policy('metric_icmp', INTERVAL '7 days', if_not_exists => TRUE);
SELECT add_compression_policy('log_raw', INTERVAL '7 days', if_not_exists => TRUE);
SELECT add_retention_policy('metric_if', INTERVAL '14 days', if_not_exists => TRUE);
SELECT add_retention_policy('metric_host', INTERVAL '14 days', if_not_exists => TRUE);
SELECT add_retention_policy('metric_sensor', INTERVAL '14 days', if_not_exists => TRUE);
SELECT add_retention_policy('metric_icmp', INTERVAL '14 days', if_not_exists => TRUE);
SELECT add_retention_policy('log_raw', INTERVAL '30 days', if_not_exists => TRUE);

-- ---------------------------------------------------------------- grants (stages 01-06: RLS deferred to stage 11)
GRANT SELECT, INSERT, UPDATE, DELETE ON metric_if TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON metric_host TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON metric_sensor TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON metric_icmp TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON log_raw TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification (fail on unexpected pre-existing defs)
DO $$
DECLARE
  v_count INT;
  v_total INT;
BEGIN
  -- Column-count checks (reject extra/missing columns).
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='metric_if';
  IF v_total <> 10 THEN
    RAISE EXCEPTION '06 verification: metric_if has % columns (expected 10)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='metric_if'
    AND column_name IN ('time','org_id','site_id','device_id','interface_id','ifindex_snapshot','metric','value','sys_uptime','counter_bits');
  IF v_count <> 10 THEN
    RAISE EXCEPTION '06 verification: metric_if has % of 10 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='metric_host';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '06 verification: metric_host has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='metric_sensor';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '06 verification: metric_sensor has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='metric_icmp';
  IF v_total <> 7 THEN
    RAISE EXCEPTION '06 verification: metric_icmp has % columns (expected 7)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='log_raw';
  IF v_total <> 11 THEN
    RAISE EXCEPTION '06 verification: log_raw has % columns (expected 11)', v_total;
  END IF;
  -- All five must be hypertables with 1-day chunks.
  SELECT count(*) INTO v_count FROM timescaledb_information.hypertables
  WHERE hypertable_schema = 'public'
    AND hypertable_name IN ('metric_if','metric_host','metric_sensor','metric_icmp','log_raw');
  IF v_count <> 5 THEN
    RAISE EXCEPTION '06 verification: % of 5 hypertables registered', v_count;
  END IF;
  SELECT count(*) INTO v_count FROM timescaledb_information.dimensions
  WHERE hypertable_name IN ('metric_if','metric_host','metric_sensor','metric_icmp','log_raw')
    AND time_interval = INTERVAL '1 day';
  IF v_count <> 5 THEN
    RAISE EXCEPTION '06 verification: % of 5 hypertables have 1-day chunks', v_count;
  END IF;
  -- Compression must be enabled with the locked segmentby/orderby per table
  -- (hypertable_compression_settings aggregates segmentby/orderby as text).
  SELECT count(*) INTO v_count FROM timescaledb_information.hypertable_compression_settings
  WHERE hypertable = 'public.metric_if'::regclass AND segmentby = 'device_id' AND orderby LIKE '%time%DESC%';
  IF v_count <> 1 THEN
    RAISE EXCEPTION '06 verification: metric_if compression config wrong';
  END IF;
  SELECT count(*) INTO v_count FROM timescaledb_information.hypertable_compression_settings
  WHERE hypertable IN ('public.metric_host'::regclass,'public.metric_sensor'::regclass,'public.metric_icmp'::regclass)
    AND segmentby = 'device_id' AND orderby LIKE '%time%DESC%';
  IF v_count <> 3 THEN
    RAISE EXCEPTION '06 verification: metric compression config wrong';
  END IF;
  SELECT count(*) INTO v_count FROM timescaledb_information.hypertable_compression_settings
  WHERE hypertable = 'public.log_raw'::regclass AND segmentby = 'org_id,site_id' AND orderby LIKE '%time%DESC%';
  IF v_count <> 1 THEN
    RAISE EXCEPTION '06 verification: log_raw compression config wrong';
  END IF;
  -- Lookup + GIN indexes must exist.
  SELECT count(*) INTO v_count FROM pg_indexes
  WHERE schemaname = 'public'
    AND indexname IN ('metric_if_lookup_idx','metric_host_lookup_idx','metric_sensor_lookup_idx',
                      'metric_icmp_lookup_idx','log_raw_lookup_idx','log_raw_tsv_gin');
  IF v_count <> 6 THEN
    RAISE EXCEPTION '06 verification: % of 6 indexes present', v_count;
  END IF;
  -- tsvector trigger must exist with unrestricted (INSERT OR UPDATE, no column list) firing.
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_log_raw_tsv' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '06 verification: trg_log_raw_tsv missing';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_trigger WHERE tgname = 'trg_log_raw_tsv' AND NOT tgisinternal
      AND pg_get_triggerdef(oid) LIKE '% OF message%'
  ) THEN
    RAISE EXCEPTION '06 verification: trg_log_raw_tsv must fire on every UPDATE (no column list)';
  END IF;
  -- metric_defs remains deferred (Decision 5): absence is expected.
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = 'metric_defs') THEN
    RAISE EXCEPTION '06 verification: metric_defs must remain deferred (no placeholder table)';
  END IF;
END
$$;
