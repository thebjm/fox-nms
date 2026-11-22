-- NMS migration 12_aggregates.sql (Stage 12)
-- Purpose: six versioned metric continuous aggregates, tenant query functions,
--          aggregate-owner privileges, retention policies, durable backfill
--          checkpoints, the approved wrap-safe counter-rate helper, and its
--          tenant-scoped aggregate caller.
--
-- Scope is the owner-approved Stage 12 Decision Record and Verification Plan:
--   * metric_{if,host,sensor}_{5m,1h}_v1 (the Decision Record's abbreviated
--     names are documented aliases, not SQL identifiers); the hourly tier reads
--     the 5-minute continuous aggregate, never the raw hypertable.
--   * All aggregates are created WITH NO DATA inside the migration transaction.
--     Initial population and all refreshes happen outside this transaction.
--   * RLS is temporarily disabled on the three affected raw hypertables only
--     for the duration of the 5-minute aggregate creation and restored before
--     the transaction completes.
--   * Tenant access is only through SECURITY DEFINER functions with explicit
--     organization/site predicates, validate_context(), and a pinned
--     search_path. Tenant roles receive no direct aggregate grants.
--   * A dedicated login-capable aggregate owner owns the Stage 12 caggs so
--     TimescaleDB background jobs satisfy its LOGIN-owner rule. app_tenant_owner
--     remains NOLOGIN and retains Stage 11 raw/function ownership; it receives
--     only SELECT on the aggregate views. The dedicated owner gets no
--     tenant/security-role membership and no interactive credential;
--     CONNECTION LIMIT 0 is an unverified login barrier.
--   * Retention targets: raw 14 days (already in 06), 5-minute 90 days,
--     hourly 1 year. Refresh-policy registration and every refresh happen
--     outside this migration; verification plan sections 5.1 and 5.2 prohibit
--     registering or executing a refresh inside the migration transaction.
--   * Backfill checkpoints are durable rows keyed by aggregate and range; a
--     completed range can only be recorded atomically.
--   * Counter-rate classification follows Verification Plan section 6.2. No
--     octet conversion or speed capping is implemented here (C3), and no
--     reboot/uptime-wrap claim is made (C8/C10).
--
-- Forward-only. The runner owns BEGIN/COMMIT and the schema_migrations row.
-- This file issues no COMMIT/ROLLBACK. Migrations 01-11 are untouched.

-- ---------------------------------------------------------------- guard
-- Fail on pre-existing Stage 12 objects that are not recorded by this
-- migration. A manual rerun after the runner recorded 12 may proceed
-- idempotently.
DO $$
BEGIN
  IF EXISTS (
    SELECT FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname IN (
        'metric_if_5m_v1','metric_if_1h_v1',
        'metric_host_5m_v1','metric_host_1h_v1',
        'metric_sensor_5m_v1','metric_sensor_1h_v1',
        'metric_aggregate_checkpoints'
      )
  ) AND NOT EXISTS (
    SELECT FROM schema_migrations WHERE version_num = '12_aggregates'
  ) THEN
    RAISE EXCEPTION '12_aggregates guard: pre-existing Stage 12 objects not managed by migrations';
  END IF;
END
$$;

-- ---------------------------------------------------------------- aggregate owner
-- TimescaleDB 2.15.3 validates the relation owner as the background-job owner
-- and requires that role to have LOGIN. The Stage 11 app_tenant_owner is
-- intentionally NOLOGIN and owns broad raw/security objects, so it is not made
-- LOGIN. This role owns only the Stage 12 aggregates/materializations and can
-- read the three raw metric sources for refresh/backfill.
--
-- CONNECTION LIMIT 0 is a proposed interactive-login barrier. It is not yet
-- proven compatible with TimescaleDB background workers: the disposable test
-- plan must prove both job startup and direct-login refusal. If it is
-- incompatible, stop for owner direction; do not silently remove it.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_tenant_cagg_owner') THEN
    CREATE ROLE app_tenant_cagg_owner
      LOGIN
      NOSUPERUSER
      NOCREATEDB
      NOCREATEROLE
      NOREPLICATION
      NOBYPASSRLS
      NOINHERIT
      CONNECTION LIMIT 0
      PASSWORD NULL;
  END IF;
END
$$;

ALTER ROLE app_tenant_cagg_owner
  LOGIN
  NOSUPERUSER
  NOCREATEDB
  NOCREATEROLE
  NOREPLICATION
  NOBYPASSRLS
  NOINHERIT
  CONNECTION LIMIT 0
  PASSWORD NULL;

REVOKE app_tenant_owner, app_role, svc_ingest, nms_auth, nms_api, nms_worker
  FROM app_tenant_cagg_owner;

-- ---------------------------------------------------------------- ownership prerequisite
-- ALTER ... OWNER TO requires the new owner to hold CREATE on the schema. The
-- aggregate owner also needs USAGE to resolve the cagg/source relations.
GRANT USAGE, CREATE ON SCHEMA public TO app_tenant_cagg_owner;
GRANT USAGE ON SCHEMA _timescaledb_internal TO app_tenant_cagg_owner;

-- ---------------------------------------------------------------- 5-minute aggregates
-- RLS must be disabled while a continuous aggregate is created on an
-- RLS-enabled raw hypertable. The state is restored immediately after the
-- three 5-minute views exist; any failure rolls the whole transaction back.
ALTER TABLE public.metric_if     DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.metric_host   DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.metric_sensor DISABLE ROW LEVEL SECURITY;

CREATE MATERIALIZED VIEW IF NOT EXISTS public.metric_if_5m_v1
WITH (timescaledb.continuous) AS
SELECT
  time_bucket(INTERVAL '5 minutes', time) AS bucket,
  org_id,
  site_id,
  device_id,
  interface_id,
  metric,
  counter_bits,
  count(*)::BIGINT AS sample_count,
  sum(value) AS sum_value,
  min(value) AS min_value,
  max(value) AS max_value,
  first(value, time) AS first_value,
  first(time, time) AS first_time,
  last(value, time) AS last_value,
  last(time, time) AS last_time,
  first(sys_uptime, time) AS first_sys_uptime,
  last(sys_uptime, time) AS last_sys_uptime
FROM public.metric_if
GROUP BY 1, org_id, site_id, device_id, interface_id, metric, counter_bits
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS public.metric_host_5m_v1
WITH (timescaledb.continuous) AS
SELECT
  time_bucket(INTERVAL '5 minutes', time) AS bucket,
  org_id,
  site_id,
  device_id,
  metric,
  count(*)::BIGINT AS sample_count,
  sum(value) AS sum_value,
  min(value) AS min_value,
  max(value) AS max_value,
  first(value, time) AS first_value,
  first(time, time) AS first_time,
  last(value, time) AS last_value,
  last(time, time) AS last_time,
  first(sys_uptime, time) AS first_sys_uptime,
  last(sys_uptime, time) AS last_sys_uptime
FROM public.metric_host
GROUP BY 1, org_id, site_id, device_id, metric
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS public.metric_sensor_5m_v1
WITH (timescaledb.continuous) AS
SELECT
  time_bucket(INTERVAL '5 minutes', time) AS bucket,
  org_id,
  site_id,
  device_id,
  sensor_name,
  metric,
  count(*)::BIGINT AS sample_count,
  sum(value) AS sum_value,
  min(value) AS min_value,
  max(value) AS max_value,
  first(value, time) AS first_value,
  first(time, time) AS first_time,
  last(value, time) AS last_value,
  last(time, time) AS last_time
FROM public.metric_sensor
GROUP BY 1, org_id, site_id, device_id, sensor_name, metric
WITH NO DATA;

ALTER TABLE public.metric_if     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.metric_host   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.metric_sensor ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- hourly aggregates
-- Hierarchical: hourly reads the 5-minute tier, not raw. Sum/count/min/max
-- roll up; first/last are taken from the earliest/latest 5-minute bucket.
CREATE MATERIALIZED VIEW IF NOT EXISTS public.metric_if_1h_v1
WITH (timescaledb.continuous) AS
SELECT
  time_bucket(INTERVAL '1 hour', bucket) AS bucket,
  org_id,
  site_id,
  device_id,
  interface_id,
  metric,
  counter_bits,
  sum(sample_count)::BIGINT AS sample_count,
  sum(sum_value) AS sum_value,
  min(min_value) AS min_value,
  max(max_value) AS max_value,
  first(first_value, first_time) AS first_value,
  min(first_time) AS first_time,
  last(last_value, last_time) AS last_value,
  max(last_time) AS last_time,
  first(first_sys_uptime, first_time) AS first_sys_uptime,
  last(last_sys_uptime, last_time) AS last_sys_uptime
FROM public.metric_if_5m_v1
GROUP BY 1, org_id, site_id, device_id, interface_id, metric, counter_bits
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS public.metric_host_1h_v1
WITH (timescaledb.continuous) AS
SELECT
  time_bucket(INTERVAL '1 hour', bucket) AS bucket,
  org_id,
  site_id,
  device_id,
  metric,
  sum(sample_count)::BIGINT AS sample_count,
  sum(sum_value) AS sum_value,
  min(min_value) AS min_value,
  max(max_value) AS max_value,
  first(first_value, first_time) AS first_value,
  min(first_time) AS first_time,
  last(last_value, last_time) AS last_value,
  max(last_time) AS last_time,
  first(first_sys_uptime, first_time) AS first_sys_uptime,
  last(last_sys_uptime, last_time) AS last_sys_uptime
FROM public.metric_host_5m_v1
GROUP BY 1, org_id, site_id, device_id, metric
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS public.metric_sensor_1h_v1
WITH (timescaledb.continuous) AS
SELECT
  time_bucket(INTERVAL '1 hour', bucket) AS bucket,
  org_id,
  site_id,
  device_id,
  sensor_name,
  metric,
  sum(sample_count)::BIGINT AS sample_count,
  sum(sum_value) AS sum_value,
  min(min_value) AS min_value,
  max(max_value) AS max_value,
  first(first_value, first_time) AS first_value,
  min(first_time) AS first_time,
  last(last_value, last_time) AS last_value,
  max(last_time) AS last_time
FROM public.metric_sensor_5m_v1
GROUP BY 1, org_id, site_id, device_id, sensor_name, metric
WITH NO DATA;

-- Materialized-only is a continuous-aggregate view property, not a
-- registration argument. It is set here, before ownership changes, so all
-- later reads use materialized data and no policy/backfill path can redefine
-- it implicitly. The views remain unpopulated until the approved backfill.
ALTER MATERIALIZED VIEW public.metric_if_5m_v1
  SET (timescaledb.materialized_only = true);
ALTER MATERIALIZED VIEW public.metric_host_5m_v1
  SET (timescaledb.materialized_only = true);
ALTER MATERIALIZED VIEW public.metric_sensor_5m_v1
  SET (timescaledb.materialized_only = true);
ALTER MATERIALIZED VIEW public.metric_if_1h_v1
  SET (timescaledb.materialized_only = true);
ALTER MATERIALIZED VIEW public.metric_host_1h_v1
  SET (timescaledb.materialized_only = true);
ALTER MATERIALIZED VIEW public.metric_sensor_1h_v1
  SET (timescaledb.materialized_only = true);

-- ---------------------------------------------------------------- ownership + direct-access denial
-- TimescaleDB 2.15.3 propagates cagg ownership to the partial/direct views and
-- the materialization hypertable. Do not attempt a direct ALTER of the
-- internal materialization; it is not supported.
ALTER MATERIALIZED VIEW public.metric_if_5m_v1     OWNER TO app_tenant_cagg_owner;
ALTER MATERIALIZED VIEW public.metric_host_5m_v1   OWNER TO app_tenant_cagg_owner;
ALTER MATERIALIZED VIEW public.metric_sensor_5m_v1 OWNER TO app_tenant_cagg_owner;
ALTER MATERIALIZED VIEW public.metric_if_1h_v1     OWNER TO app_tenant_cagg_owner;
ALTER MATERIALIZED VIEW public.metric_host_1h_v1   OWNER TO app_tenant_cagg_owner;
ALTER MATERIALIZED VIEW public.metric_sensor_1h_v1 OWNER TO app_tenant_cagg_owner;

-- CREATE on public was needed only to satisfy the ownership-transfer rule.
-- Neither owner may create public objects.
REVOKE CREATE ON SCHEMA public
  FROM app_tenant_owner, app_tenant_cagg_owner;

REVOKE ALL ON public.metric_if_5m_v1, public.metric_host_5m_v1,
  public.metric_sensor_5m_v1, public.metric_if_1h_v1,
  public.metric_host_1h_v1, public.metric_sensor_1h_v1
  FROM PUBLIC, app_role, svc_ingest, nms_auth, app_tenant_owner;

-- app_tenant_owner remains the NOLOGIN owner of the SECURITY DEFINER query
-- functions; those functions need only SELECT on the aggregate views. It gets
-- no direct materialization/chunk/internal-table privileges.
GRANT SELECT ON
  public.metric_if_5m_v1, public.metric_host_5m_v1,
  public.metric_sensor_5m_v1, public.metric_if_1h_v1,
  public.metric_host_1h_v1, public.metric_sensor_1h_v1
  TO app_tenant_owner;

DO $$
DECLARE
  r RECORD;
  ch REGCLASS;
BEGIN
  FOR r IN
    SELECT view_name,
           materialization_hypertable_schema AS mat_schema,
           materialization_hypertable_name AS mat_name
    FROM timescaledb_information.continuous_aggregates
    WHERE view_schema = 'public'
      AND view_name IN (
        'metric_if_5m_v1','metric_host_5m_v1','metric_sensor_5m_v1',
        'metric_if_1h_v1','metric_host_1h_v1','metric_sensor_1h_v1'
      )
  LOOP
    EXECUTE format('REVOKE ALL ON %I.%I FROM PUBLIC, app_role, svc_ingest, nms_auth, app_tenant_owner',
                   r.mat_schema, r.mat_name);
    PERFORM app_tenant.enforce_chunk_acls(
      format('%I.%I', r.mat_schema, r.mat_name)::regclass
    );
    FOR ch IN SELECT public.show_chunks(format('%I.%I', r.mat_schema, r.mat_name)::regclass)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM PUBLIC, app_role, svc_ingest, nms_auth, app_tenant_owner', ch);
    END LOOP;
  END LOOP;
END
$$;

-- The aggregate owner reads raw metrics only for refresh/backfill. RLS is
-- enabled on these tables, so a role-specific parent-table SELECT policy is
-- required; this is not a tenant membership and does not use BYPASSRLS. Stage
-- 11 does not propagate RLS to chunks, so the trusted owner's inherited
-- raw-chunk SELECT can read chunks directly; tenant roles remain denied by the
-- per-chunk ACLs. The policy is limited to the background aggregate owner.
GRANT SELECT ON public.metric_if, public.metric_host, public.metric_sensor
  TO app_tenant_cagg_owner;

DO $$
DECLARE
  t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY['metric_if','metric_host','metric_sensor']
  LOOP
    IF NOT EXISTS (
      SELECT FROM pg_policies
      WHERE schemaname = 'public'
        AND tablename::text = t
        AND policyname = (t || '_select_cagg_owner')::name
    ) THEN
      EXECUTE format(
        'CREATE POLICY %I ON public.%I FOR SELECT TO app_tenant_cagg_owner USING (true)',
        t || '_select_cagg_owner', t
      );
    END IF;
  END LOOP;
END
$$;

-- Existing raw chunks need explicit SELECT because the parent-table grant is
-- added after they were created. Stage 11 established that new chunks
-- inherit/copy hypertable grants; the disposable test must still confirm a
-- future raw chunk carries this SELECT for the aggregate owner. No default
-- privilege is used here.
DO $$
DECLARE
  t TEXT;
  ch REGCLASS;
BEGIN
  FOREACH t IN ARRAY ARRAY['metric_if','metric_host','metric_sensor']
  LOOP
    FOR ch IN SELECT public.show_chunks(format('public.%I', t)::regclass)
    LOOP
      EXECUTE format('GRANT SELECT ON %s TO app_tenant_cagg_owner', ch);
    END LOOP;
  END LOOP;
END
$$;

-- Future aggregate chunks are created by refresh/backfill sessions running as
-- app_tenant_cagg_owner, so they should be owned by that role. No default
-- privilege is granted to tenant roles, and no role membership is invented
-- here. Whether TimescaleDB also requires the owner to hold CREATE on
-- _timescaledb_internal is not established; the release-blocking future-chunk
-- test must prove it. If CREATE is required, stop for owner direction rather
-- than granting schema-wide CREATE silently.

-- ---------------------------------------------------------------- retention policies
-- Retention: raw 14 days is already registered in 06; add 90 days for the
-- 5-minute tier and 1 year for the hourly tier. Refresh-policy registration is
-- deliberately absent: sections 5.1/5.2 of the approved verification plan
-- require it to be tested and registered outside the migration transaction.
SELECT add_retention_policy('public.metric_if_5m_v1', INTERVAL '90 days', if_not_exists => TRUE);
SELECT add_retention_policy('public.metric_host_5m_v1', INTERVAL '90 days', if_not_exists => TRUE);
SELECT add_retention_policy('public.metric_sensor_5m_v1', INTERVAL '90 days', if_not_exists => TRUE);
SELECT add_retention_policy('public.metric_if_1h_v1', INTERVAL '1 year', if_not_exists => TRUE);
SELECT add_retention_policy('public.metric_host_1h_v1', INTERVAL '1 year', if_not_exists => TRUE);
SELECT add_retention_policy('public.metric_sensor_1h_v1', INTERVAL '1 year', if_not_exists => TRUE);

-- ---------------------------------------------------------------- tenant query functions
-- Six SECURITY DEFINER functions. Each revalidates the signed tenant context
-- on every call and applies explicit org/site predicates. app_role is the only
-- tenant role granted EXECUTE; svc_ingest remains denied (probe-verified).
CREATE OR REPLACE FUNCTION app_tenant.metric_if_5m_query(
  p_device_id UUID,
  p_interface_id UUID,
  p_metric TEXT,
  p_start TIMESTAMPTZ,
  p_end TIMESTAMPTZ
) RETURNS TABLE (
  bucket TIMESTAMPTZ,
  org_id UUID,
  site_id UUID,
  device_id UUID,
  interface_id UUID,
  metric TEXT,
  counter_bits SMALLINT,
  sample_count BIGINT,
  sum_value DOUBLE PRECISION,
  min_value DOUBLE PRECISION,
  max_value DOUBLE PRECISION,
  first_value DOUBLE PRECISION,
  first_time TIMESTAMPTZ,
  last_value DOUBLE PRECISION,
  last_time TIMESTAMPTZ,
  first_sys_uptime BIGINT,
  last_sys_uptime BIGINT
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NOT app_tenant.validate_context() THEN
    RETURN;
  END IF;
  v_org := app_tenant.current_org_id();
  v_site := app_tenant.current_site_id();
  IF v_org IS NULL OR p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.interface_id,
         a.metric, a.counter_bits, a.sample_count, a.sum_value,
         a.min_value, a.max_value, a.first_value, a.first_time,
         a.last_value, a.last_time, a.first_sys_uptime, a.last_sys_uptime
  FROM public.metric_if_5m_v1 a
  WHERE a.org_id = v_org
    AND (v_site IS NULL OR a.site_id = v_site)
    AND a.device_id = p_device_id
    AND a.interface_id = p_interface_id
    AND a.metric = p_metric
    AND a.bucket >= p_start
    AND a.bucket < p_end
  ORDER BY a.bucket;
END
$$;

CREATE OR REPLACE FUNCTION app_tenant.metric_if_1h_query(
  p_device_id UUID,
  p_interface_id UUID,
  p_metric TEXT,
  p_start TIMESTAMPTZ,
  p_end TIMESTAMPTZ
) RETURNS TABLE (
  bucket TIMESTAMPTZ,
  org_id UUID,
  site_id UUID,
  device_id UUID,
  interface_id UUID,
  metric TEXT,
  counter_bits SMALLINT,
  sample_count BIGINT,
  sum_value DOUBLE PRECISION,
  min_value DOUBLE PRECISION,
  max_value DOUBLE PRECISION,
  first_value DOUBLE PRECISION,
  first_time TIMESTAMPTZ,
  last_value DOUBLE PRECISION,
  last_time TIMESTAMPTZ,
  first_sys_uptime BIGINT,
  last_sys_uptime BIGINT
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NOT app_tenant.validate_context() THEN
    RETURN;
  END IF;
  v_org := app_tenant.current_org_id();
  v_site := app_tenant.current_site_id();
  IF v_org IS NULL OR p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.interface_id,
         a.metric, a.counter_bits, a.sample_count, a.sum_value,
         a.min_value, a.max_value, a.first_value, a.first_time,
         a.last_value, a.last_time, a.first_sys_uptime, a.last_sys_uptime
  FROM public.metric_if_1h_v1 a
  WHERE a.org_id = v_org
    AND (v_site IS NULL OR a.site_id = v_site)
    AND a.device_id = p_device_id
    AND a.interface_id = p_interface_id
    AND a.metric = p_metric
    AND a.bucket >= p_start
    AND a.bucket < p_end
  ORDER BY a.bucket;
END
$$;

CREATE OR REPLACE FUNCTION app_tenant.metric_host_5m_query(
  p_device_id UUID,
  p_metric TEXT,
  p_start TIMESTAMPTZ,
  p_end TIMESTAMPTZ
) RETURNS TABLE (
  bucket TIMESTAMPTZ,
  org_id UUID,
  site_id UUID,
  device_id UUID,
  metric TEXT,
  sample_count BIGINT,
  sum_value DOUBLE PRECISION,
  min_value DOUBLE PRECISION,
  max_value DOUBLE PRECISION,
  first_value DOUBLE PRECISION,
  first_time TIMESTAMPTZ,
  last_value DOUBLE PRECISION,
  last_time TIMESTAMPTZ,
  first_sys_uptime BIGINT,
  last_sys_uptime BIGINT
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NOT app_tenant.validate_context() THEN
    RETURN;
  END IF;
  v_org := app_tenant.current_org_id();
  v_site := app_tenant.current_site_id();
  IF v_org IS NULL OR p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.metric,
         a.sample_count, a.sum_value, a.min_value, a.max_value,
         a.first_value, a.first_time, a.last_value, a.last_time,
         a.first_sys_uptime, a.last_sys_uptime
  FROM public.metric_host_5m_v1 a
  WHERE a.org_id = v_org
    AND (v_site IS NULL OR a.site_id = v_site)
    AND a.device_id = p_device_id
    AND a.metric = p_metric
    AND a.bucket >= p_start
    AND a.bucket < p_end
  ORDER BY a.bucket;
END
$$;

CREATE OR REPLACE FUNCTION app_tenant.metric_host_1h_query(
  p_device_id UUID,
  p_metric TEXT,
  p_start TIMESTAMPTZ,
  p_end TIMESTAMPTZ
) RETURNS TABLE (
  bucket TIMESTAMPTZ,
  org_id UUID,
  site_id UUID,
  device_id UUID,
  metric TEXT,
  sample_count BIGINT,
  sum_value DOUBLE PRECISION,
  min_value DOUBLE PRECISION,
  max_value DOUBLE PRECISION,
  first_value DOUBLE PRECISION,
  first_time TIMESTAMPTZ,
  last_value DOUBLE PRECISION,
  last_time TIMESTAMPTZ,
  first_sys_uptime BIGINT,
  last_sys_uptime BIGINT
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NOT app_tenant.validate_context() THEN
    RETURN;
  END IF;
  v_org := app_tenant.current_org_id();
  v_site := app_tenant.current_site_id();
  IF v_org IS NULL OR p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.metric,
         a.sample_count, a.sum_value, a.min_value, a.max_value,
         a.first_value, a.first_time, a.last_value, a.last_time,
         a.first_sys_uptime, a.last_sys_uptime
  FROM public.metric_host_1h_v1 a
  WHERE a.org_id = v_org
    AND (v_site IS NULL OR a.site_id = v_site)
    AND a.device_id = p_device_id
    AND a.metric = p_metric
    AND a.bucket >= p_start
    AND a.bucket < p_end
  ORDER BY a.bucket;
END
$$;

CREATE OR REPLACE FUNCTION app_tenant.metric_sensor_5m_query(
  p_device_id UUID,
  p_sensor_name TEXT,
  p_metric TEXT,
  p_start TIMESTAMPTZ,
  p_end TIMESTAMPTZ
) RETURNS TABLE (
  bucket TIMESTAMPTZ,
  org_id UUID,
  site_id UUID,
  device_id UUID,
  sensor_name TEXT,
  metric TEXT,
  sample_count BIGINT,
  sum_value DOUBLE PRECISION,
  min_value DOUBLE PRECISION,
  max_value DOUBLE PRECISION,
  first_value DOUBLE PRECISION,
  first_time TIMESTAMPTZ,
  last_value DOUBLE PRECISION,
  last_time TIMESTAMPTZ
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NOT app_tenant.validate_context() THEN
    RETURN;
  END IF;
  v_org := app_tenant.current_org_id();
  v_site := app_tenant.current_site_id();
  IF v_org IS NULL OR p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.sensor_name,
         a.metric, a.sample_count, a.sum_value, a.min_value, a.max_value,
         a.first_value, a.first_time, a.last_value, a.last_time
  FROM public.metric_sensor_5m_v1 a
  WHERE a.org_id = v_org
    AND (v_site IS NULL OR a.site_id = v_site)
    AND a.device_id = p_device_id
    AND a.sensor_name = p_sensor_name
    AND a.metric = p_metric
    AND a.bucket >= p_start
    AND a.bucket < p_end
  ORDER BY a.bucket;
END
$$;

CREATE OR REPLACE FUNCTION app_tenant.metric_sensor_1h_query(
  p_device_id UUID,
  p_sensor_name TEXT,
  p_metric TEXT,
  p_start TIMESTAMPTZ,
  p_end TIMESTAMPTZ
) RETURNS TABLE (
  bucket TIMESTAMPTZ,
  org_id UUID,
  site_id UUID,
  device_id UUID,
  sensor_name TEXT,
  metric TEXT,
  sample_count BIGINT,
  sum_value DOUBLE PRECISION,
  min_value DOUBLE PRECISION,
  max_value DOUBLE PRECISION,
  first_value DOUBLE PRECISION,
  first_time TIMESTAMPTZ,
  last_value DOUBLE PRECISION,
  last_time TIMESTAMPTZ
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NOT app_tenant.validate_context() THEN
    RETURN;
  END IF;
  v_org := app_tenant.current_org_id();
  v_site := app_tenant.current_site_id();
  IF v_org IS NULL OR p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.sensor_name,
         a.metric, a.sample_count, a.sum_value, a.min_value, a.max_value,
         a.first_value, a.first_time, a.last_value, a.last_time
  FROM public.metric_sensor_1h_v1 a
  WHERE a.org_id = v_org
    AND (v_site IS NULL OR a.site_id = v_site)
    AND a.device_id = p_device_id
    AND a.sensor_name = p_sensor_name
    AND a.metric = p_metric
    AND a.bucket >= p_start
    AND a.bucket < p_end
  ORDER BY a.bucket;
END
$$;

ALTER FUNCTION app_tenant.metric_if_5m_query(UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.metric_if_1h_query(UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.metric_host_5m_query(UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.metric_host_1h_query(UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.metric_sensor_5m_query(UUID, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.metric_sensor_1h_query(UUID, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  OWNER TO app_tenant_owner;

REVOKE ALL ON FUNCTION app_tenant.metric_if_5m_query(UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_tenant.metric_if_1h_query(UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_tenant.metric_host_5m_query(UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_tenant.metric_host_1h_query(UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_tenant.metric_sensor_5m_query(UUID, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_tenant.metric_sensor_1h_query(UUID, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;

GRANT EXECUTE ON FUNCTION app_tenant.metric_if_5m_query(UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  TO app_role;
GRANT EXECUTE ON FUNCTION app_tenant.metric_if_1h_query(UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  TO app_role;
GRANT EXECUTE ON FUNCTION app_tenant.metric_host_5m_query(UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  TO app_role;
GRANT EXECUTE ON FUNCTION app_tenant.metric_host_1h_query(UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  TO app_role;
GRANT EXECUTE ON FUNCTION app_tenant.metric_sensor_5m_query(UUID, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  TO app_role;
GRANT EXECUTE ON FUNCTION app_tenant.metric_sensor_1h_query(UUID, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
  TO app_role;

-- ---------------------------------------------------------------- backfill checkpoints
-- One row per completed range. The row is inserted only after a successful
-- refresh; a crash leaves the old complete state, never a partial range. The
-- primary key makes repeated completion a no-op.
CREATE TABLE IF NOT EXISTS public.metric_aggregate_checkpoints (
  aggregate_name TEXT NOT NULL CHECK (aggregate_name IN (
    'metric_if_5m_v1','metric_host_5m_v1','metric_sensor_5m_v1',
    'metric_if_1h_v1','metric_host_1h_v1','metric_sensor_1h_v1'
  )),
  range_start TIMESTAMPTZ NOT NULL,
  range_end TIMESTAMPTZ NOT NULL,
  completed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (aggregate_name, range_start),
  CHECK (range_end > range_start)
);

REVOKE ALL ON public.metric_aggregate_checkpoints
  FROM PUBLIC, app_role, svc_ingest, nms_auth;

-- The outside-migration backfill executor runs as app_tenant_cagg_owner and
-- needs only to read completed ranges and record new ones. It must not rewrite
-- or delete checkpoints; ownership remains with the migration role.
GRANT SELECT, INSERT ON public.metric_aggregate_checkpoints
  TO app_tenant_cagg_owner;

-- ---------------------------------------------------------------- counter-rate helper
-- Pure classifier for two consecutive samples. max_bytes is supplied by the
-- caller only where a valid bound exists; no octet conversion or speed cap is
-- performed here (C3). No sys_uptime width/unit assumption is made (C8), and
-- a decrease is reported as uptime_discontinuity, never confirmed_reboot
-- (C10). Gap evidence and wrap ambiguity are independent statuses.
CREATE OR REPLACE FUNCTION public.metric_counter_rate(
  p_first_value DOUBLE PRECISION,
  p_last_value DOUBLE PRECISION,
  p_first_time TIMESTAMPTZ,
  p_last_time TIMESTAMPTZ,
  p_counter_bits SMALLINT,
  p_max_bytes DOUBLE PRECISION DEFAULT NULL,
  p_first_sys_uptime BIGINT DEFAULT NULL,
  p_last_sys_uptime BIGINT DEFAULT NULL,
  p_expected_interval_sec INTEGER DEFAULT NULL,
  p_is_counter BOOLEAN DEFAULT TRUE,
  p_enabled BOOLEAN DEFAULT TRUE
) RETURNS TABLE (
  rate DOUBLE PRECISION,
  rate_status TEXT,
  cap_status TEXT,
  gap_status TEXT,
  uptime_status TEXT
)
LANGUAGE plpgsql IMMUTABLE
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_elapsed DOUBLE PRECISION;
  v_delta DOUBLE PRECISION;
  v_m DOUBLE PRECISION;
  v_additional DOUBLE PRECISION;
  v_rate DOUBLE PRECISION := NULL;
  v_status TEXT := 'unavailable';
  v_cap TEXT := 'cap_unknown';
  v_gap TEXT := 'gap_unknown';
  v_uptime TEXT := 'unknown';
  v_observed_decrease BOOLEAN;
  v_has_bound BOOLEAN;
BEGIN
  IF NOT p_enabled THEN
    RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
    RETURN;
  END IF;

  IF p_first_value IS NULL OR p_last_value IS NULL
     OR p_first_time IS NULL OR p_last_time IS NULL THEN
    RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
    RETURN;
  END IF;

  v_elapsed := extract(epoch FROM (p_last_time - p_first_time));
  IF v_elapsed IS NULL OR v_elapsed <= 0 THEN
    RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
    RETURN;
  END IF;

  IF p_is_counter AND (p_counter_bits IS NULL OR p_counter_bits NOT IN (32, 64)) THEN
    RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
    RETURN;
  END IF;

  v_has_bound := p_max_bytes IS NOT NULL AND p_max_bytes >= 0;
  IF v_has_bound THEN
    v_cap := 'known';
  END IF;

  IF p_expected_interval_sec IS NOT NULL AND p_expected_interval_sec > 0 THEN
    IF v_elapsed > 2.5 * p_expected_interval_sec THEN
      v_gap := 'gap_exceeded';
      v_status := 'gap_exceeded';
      RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
      RETURN;
    END IF;
    v_gap := 'ok';
  END IF;

  IF p_first_sys_uptime IS NOT NULL AND p_last_sys_uptime IS NOT NULL
     AND p_first_sys_uptime > 0 AND p_last_sys_uptime > 0 THEN
    IF p_last_sys_uptime < p_first_sys_uptime THEN
      v_uptime := 'uptime_discontinuity';
      v_status := 'uptime_discontinuity';
      RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
      RETURN;
    END IF;
    v_uptime := 'ok';
  END IF;

  IF NOT p_is_counter THEN
    IF p_last_value < p_first_value THEN
      v_status := 'invalid_delta';
      RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
      RETURN;
    END IF;
    v_rate := (p_last_value - p_first_value) / v_elapsed;
    v_status := 'ok';
    RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
    RETURN;
  END IF;

  v_m := power(2::DOUBLE PRECISION, p_counter_bits);
  v_observed_decrease := p_last_value < p_first_value;

  IF v_observed_decrease THEN
    v_delta := p_last_value - p_first_value + v_m;
  ELSE
    v_delta := p_last_value - p_first_value;
  END IF;

  IF NOT v_has_bound THEN
    -- Neither the 32-bit nor the 64-bit modulus case can rule out additional
    -- wraps without a valid bound (C5; section 6.2).
    v_status := 'ambiguous_wrap';
    RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
    RETURN;
  END IF;

  v_additional := v_delta + v_m;

  IF v_delta > p_max_bytes THEN
    v_status := 'cap_exceeded';
  ELSIF v_additional <= p_max_bytes THEN
    v_status := 'ambiguous_wrap';
  ELSIF v_observed_decrease THEN
    v_status := 'counter_wrap';
    v_rate := v_delta / v_elapsed;
  ELSE
    v_status := 'ok';
    v_rate := v_delta / v_elapsed;
  END IF;

  RETURN QUERY SELECT v_rate, v_status, v_cap, v_gap, v_uptime;
END
$$;

REVOKE ALL ON FUNCTION public.metric_counter_rate(
  DOUBLE PRECISION, DOUBLE PRECISION, TIMESTAMPTZ, TIMESTAMPTZ, SMALLINT,
  DOUBLE PRECISION, BIGINT, BIGINT, INTEGER, BOOLEAN, BOOLEAN
) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.metric_counter_rate(
  DOUBLE PRECISION, DOUBLE PRECISION, TIMESTAMPTZ, TIMESTAMPTZ, SMALLINT,
  DOUBLE PRECISION, BIGINT, BIGINT, INTEGER, BOOLEAN, BOOLEAN
) FROM svc_ingest;
GRANT EXECUTE ON FUNCTION public.metric_counter_rate(
  DOUBLE PRECISION, DOUBLE PRECISION, TIMESTAMPTZ, TIMESTAMPTZ, SMALLINT,
  DOUBLE PRECISION, BIGINT, BIGINT, INTEGER, BOOLEAN, BOOLEAN
) TO app_tenant_owner, app_role;

-- ---------------------------------------------------------------- counter-rate aggregate caller
-- End-to-end tenant caller for the approved counter-rate classification. It
-- reads only the materialized aggregate, joins tenant-owned interface/profile
-- metadata, and calls metric_counter_rate per bucket. No max_bytes bound is
-- supplied until an octet conversion/cap allow-list exists (C3); aggregate
-- endpoints carry no expected interval, so the gap status remains
-- gap_unknown (C9/C10). Reboot/uptime-wrap semantics are not claimed.
CREATE OR REPLACE FUNCTION app_tenant.metric_if_counter_rate_query(
  p_tier TEXT,
  p_device_id UUID,
  p_interface_id UUID,
  p_metric TEXT,
  p_start TIMESTAMPTZ,
  p_end TIMESTAMPTZ
) RETURNS TABLE (
  bucket TIMESTAMPTZ,
  org_id UUID,
  site_id UUID,
  device_id UUID,
  interface_id UUID,
  metric TEXT,
  speed_bps BIGINT,
  interval_sec INTEGER,
  rate DOUBLE PRECISION,
  rate_status TEXT,
  cap_status TEXT,
  gap_status TEXT,
  uptime_status TEXT
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NOT app_tenant.validate_context() THEN
    RETURN;
  END IF;
  v_org := app_tenant.current_org_id();
  v_site := app_tenant.current_site_id();
  IF v_org IS NULL OR p_tier IS NULL OR p_tier NOT IN ('5m', '1h')
     OR p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RETURN;
  END IF;

  IF p_tier = '5m' THEN
    RETURN QUERY
    SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.interface_id,
           a.metric, i.speed_bps, mp.interval_sec,
           r.rate, r.rate_status, r.cap_status, r.gap_status, r.uptime_status
    FROM public.metric_if_5m_v1 a
    JOIN public.interfaces i
      ON i.org_id = a.org_id AND i.site_id = a.site_id
     AND i.device_id = a.device_id AND i.id = a.interface_id
    LEFT JOIN public.devices d
      ON d.org_id = a.org_id AND d.site_id = a.site_id AND d.id = a.device_id
    LEFT JOIN public.monitoring_profiles mp
      ON mp.id = d.monitoring_profile_id AND mp.org_id = a.org_id
    CROSS JOIN LATERAL public.metric_counter_rate(
      a.first_value, a.last_value, a.first_time, a.last_time,
      a.counter_bits, NULL::DOUBLE PRECISION,
      a.first_sys_uptime, a.last_sys_uptime,
      NULL::INTEGER, TRUE, TRUE
    ) r
    WHERE a.org_id = v_org
      AND (v_site IS NULL OR a.site_id = v_site)
      AND a.device_id = p_device_id
      AND a.interface_id = p_interface_id
      AND a.metric = p_metric
      AND a.bucket >= p_start
      AND a.bucket < p_end
    ORDER BY a.bucket;
  ELSE
    RETURN QUERY
    SELECT a.bucket, a.org_id, a.site_id, a.device_id, a.interface_id,
           a.metric, i.speed_bps, mp.interval_sec,
           r.rate, r.rate_status, r.cap_status, r.gap_status, r.uptime_status
    FROM public.metric_if_1h_v1 a
    JOIN public.interfaces i
      ON i.org_id = a.org_id AND i.site_id = a.site_id
     AND i.device_id = a.device_id AND i.id = a.interface_id
    LEFT JOIN public.devices d
      ON d.org_id = a.org_id AND d.site_id = a.site_id AND d.id = a.device_id
    LEFT JOIN public.monitoring_profiles mp
      ON mp.id = d.monitoring_profile_id AND mp.org_id = a.org_id
    CROSS JOIN LATERAL public.metric_counter_rate(
      a.first_value, a.last_value, a.first_time, a.last_time,
      a.counter_bits, NULL::DOUBLE PRECISION,
      a.first_sys_uptime, a.last_sys_uptime,
      NULL::INTEGER, TRUE, TRUE
    ) r
    WHERE a.org_id = v_org
      AND (v_site IS NULL OR a.site_id = v_site)
      AND a.device_id = p_device_id
      AND a.interface_id = p_interface_id
      AND a.metric = p_metric
      AND a.bucket >= p_start
      AND a.bucket < p_end
    ORDER BY a.bucket;
  END IF;
END
$$;

ALTER FUNCTION app_tenant.metric_if_counter_rate_query(
  TEXT, UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ
) OWNER TO app_tenant_owner;

REVOKE ALL ON FUNCTION app_tenant.metric_if_counter_rate_query(
  TEXT, UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ
) FROM PUBLIC, app_role, svc_ingest, nms_auth;

GRANT EXECUTE ON FUNCTION app_tenant.metric_if_counter_rate_query(
  TEXT, UUID, UUID, TEXT, TIMESTAMPTZ, TIMESTAMPTZ
) TO app_role;

-- ---------------------------------------------------------------- verification
DO $$
DECLARE
  v INT;
  v_name TEXT;
  v_role RECORD;
  v_mat REGCLASS;
  v_chunk REGCLASS;
  v_mat_schema NAME;
  v_mat_name NAME;
  v_jobs INT;
  v_owned_jobs INT;
  v_drop_after INTERVAL;
  a_views TEXT[] := ARRAY[
    'metric_if_5m_v1','metric_host_5m_v1','metric_sensor_5m_v1',
    'metric_if_1h_v1','metric_host_1h_v1','metric_sensor_1h_v1'
  ];
  a_raw TEXT[] := ARRAY['metric_if','metric_host','metric_sensor'];
BEGIN
  SELECT count(*) INTO v
  FROM timescaledb_information.continuous_aggregates
  WHERE view_schema = 'public' AND view_name::text = ANY (a_views);
  IF v <> 6 THEN
    RAISE EXCEPTION '12 verification: % of 6 continuous aggregates present', v;
  END IF;

  SELECT count(*) INTO v
  FROM timescaledb_information.continuous_aggregates
  WHERE view_schema = 'public'
    AND view_name::text = ANY (a_views)
    AND materialized_only;
  IF v <> cardinality(a_views) THEN
    RAISE EXCEPTION '12 verification: only % of % aggregates are materialized_only',
      v, cardinality(a_views);
  END IF;

  SELECT * INTO v_role FROM pg_roles WHERE rolname = 'app_tenant_cagg_owner';
  IF NOT FOUND THEN
    RAISE EXCEPTION '12 verification: app_tenant_cagg_owner is missing';
  END IF;
  IF NOT (
    v_role.rolcanlogin
    AND NOT v_role.rolsuper
    AND NOT v_role.rolcreatedb
    AND NOT v_role.rolcreaterole
    AND NOT v_role.rolreplication
    AND NOT v_role.rolbypassrls
    AND NOT v_role.rolinherit
    AND v_role.rolconnlimit = 0
  ) THEN
    RAISE EXCEPTION '12 verification: app_tenant_cagg_owner attributes are unsafe';
  END IF;
  IF EXISTS (
    SELECT FROM pg_auth_members
    WHERE member = v_role.oid OR roleid = v_role.oid
  ) THEN
    RAISE EXCEPTION '12 verification: app_tenant_cagg_owner has role memberships';
  END IF;
  IF EXISTS (
    SELECT FROM pg_roles
    WHERE rolname = 'app_tenant_owner' AND rolcanlogin
  ) THEN
    RAISE EXCEPTION '12 verification: app_tenant_owner unexpectedly has LOGIN';
  END IF;
  IF has_schema_privilege('app_tenant_owner', 'public', 'CREATE') THEN
    RAISE EXCEPTION '12 verification: app_tenant_owner can create public objects';
  END IF;

  FOREACH v_name IN ARRAY a_views LOOP
    IF NOT EXISTS (
      SELECT FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'public' AND c.relname::text = v_name
        AND c.relowner = v_role.oid
    ) THEN
      RAISE EXCEPTION '12 verification: % is not owned by app_tenant_cagg_owner', v_name;
    END IF;
    IF has_table_privilege('app_role', format('public.%I', v_name), 'SELECT')
       OR has_table_privilege('svc_ingest', format('public.%I', v_name), 'SELECT')
       OR has_table_privilege('nms_auth', format('public.%I', v_name), 'SELECT') THEN
      RAISE EXCEPTION '12 verification: tenant role has direct SELECT on %', v_name;
    END IF;
    IF NOT has_table_privilege('app_tenant_owner', format('public.%I', v_name), 'SELECT') THEN
      RAISE EXCEPTION '12 verification: app_tenant_owner cannot read %', v_name;
    END IF;

    SELECT format('%I.%I', ca.materialization_hypertable_schema,
                         ca.materialization_hypertable_name)::regclass
      INTO v_mat
    FROM timescaledb_information.continuous_aggregates ca
    WHERE ca.view_schema = 'public' AND ca.view_name::text = v_name;
    IF v_mat IS NULL THEN
      RAISE EXCEPTION '12 verification: % has no materialization', v_name;
    END IF;
    IF NOT EXISTS (
      SELECT FROM pg_class WHERE oid = v_mat AND relowner = v_role.oid
    ) THEN
      RAISE EXCEPTION '12 verification: % materialization is not owned by app_tenant_cagg_owner', v_name;
    END IF;
    IF has_table_privilege('app_tenant_owner'::name, v_mat::oid, 'SELECT') THEN
      RAISE EXCEPTION '12 verification: app_tenant_owner has direct materialization access on %', v_name;
    END IF;
    FOR v_chunk IN SELECT public.show_chunks(v_mat) LOOP
      IF has_table_privilege('app_tenant_owner'::name, v_chunk::oid, 'SELECT') THEN
        RAISE EXCEPTION '12 verification: app_tenant_owner has direct chunk access on %', v_name;
      END IF;
      IF has_table_privilege('app_role'::name, v_chunk::oid, 'SELECT')
         OR has_table_privilege('svc_ingest'::name, v_chunk::oid, 'SELECT')
         OR has_table_privilege('nms_auth'::name, v_chunk::oid, 'SELECT') THEN
        RAISE EXCEPTION '12 verification: tenant role has direct chunk access on %', v_name;
      END IF;
    END LOOP;
  END LOOP;

  SELECT count(*) INTO v
  FROM pg_policies
  WHERE schemaname = 'public'
    AND tablename::text = ANY (a_raw)
    AND policyname = (tablename::text || '_select_cagg_owner')::name
    AND 'app_tenant_cagg_owner'::name = ANY (roles)
    AND cmd = 'SELECT'
    AND permissive = 'PERMISSIVE'
    AND qual = 'true';
  IF v <> 3 THEN
    RAISE EXCEPTION '12 verification: aggregate-owner raw RLS policies missing (%)', v;
  END IF;

  FOREACH v_name IN ARRAY a_raw LOOP
    IF NOT has_table_privilege(
      'app_tenant_cagg_owner', format('public.%I', v_name), 'SELECT'
    ) THEN
      RAISE EXCEPTION '12 verification: app_tenant_cagg_owner cannot read raw %', v_name;
    END IF;
    IF has_table_privilege(
         'app_tenant_cagg_owner', format('public.%I', v_name), 'INSERT')
       OR has_table_privilege(
         'app_tenant_cagg_owner', format('public.%I', v_name), 'UPDATE')
       OR has_table_privilege(
         'app_tenant_cagg_owner', format('public.%I', v_name), 'DELETE')
       OR has_table_privilege(
         'app_tenant_cagg_owner', format('public.%I', v_name), 'TRUNCATE') THEN
      RAISE EXCEPTION '12 verification: app_tenant_cagg_owner can write raw %', v_name;
    END IF;
    FOR v_chunk IN SELECT public.show_chunks(format('public.%I', v_name)::regclass) LOOP
      IF NOT has_table_privilege('app_tenant_cagg_owner'::name, v_chunk::oid, 'SELECT') THEN
        RAISE EXCEPTION '12 verification: app_tenant_cagg_owner cannot read raw chunk %', v_chunk;
      END IF;
      IF has_table_privilege('app_tenant_cagg_owner'::name, v_chunk::oid, 'INSERT')
         OR has_table_privilege('app_tenant_cagg_owner'::name, v_chunk::oid, 'UPDATE')
         OR has_table_privilege('app_tenant_cagg_owner'::name, v_chunk::oid, 'DELETE')
         OR has_table_privilege('app_tenant_cagg_owner'::name, v_chunk::oid, 'TRUNCATE') THEN
        RAISE EXCEPTION '12 verification: app_tenant_cagg_owner can write raw chunk %', v_chunk;
      END IF;
    END LOOP;
  END LOOP;

  IF NOT has_schema_privilege('app_tenant_cagg_owner', 'public', 'USAGE')
     OR has_schema_privilege('app_tenant_cagg_owner', 'public', 'CREATE')
     OR NOT has_schema_privilege('app_tenant_cagg_owner', '_timescaledb_internal', 'USAGE')
     OR has_schema_privilege('app_tenant_cagg_owner', '_timescaledb_internal', 'CREATE') THEN
    RAISE EXCEPTION '12 verification: app_tenant_cagg_owner schema privileges are unsafe';
  END IF;

  IF has_schema_privilege('app_tenant_cagg_owner', 'app_crypto', 'USAGE')
     OR has_table_privilege('app_tenant_cagg_owner', 'app_crypto.signing_keys', 'SELECT') THEN
    RAISE EXCEPTION '12 verification: app_tenant_cagg_owner can access signing keys';
  END IF;

  IF NOT has_table_privilege(
       'app_tenant_cagg_owner', 'public.metric_aggregate_checkpoints', 'SELECT')
     OR NOT has_table_privilege(
       'app_tenant_cagg_owner', 'public.metric_aggregate_checkpoints', 'INSERT') THEN
    RAISE EXCEPTION '12 verification: app_tenant_cagg_owner lacks checkpoint privileges';
  END IF;
  IF has_table_privilege(
       'app_tenant_cagg_owner', 'public.metric_aggregate_checkpoints', 'UPDATE')
     OR has_table_privilege(
       'app_tenant_cagg_owner', 'public.metric_aggregate_checkpoints', 'DELETE')
     OR has_table_privilege(
       'app_tenant_cagg_owner', 'public.metric_aggregate_checkpoints', 'TRUNCATE') THEN
    RAISE EXCEPTION '12 verification: app_tenant_cagg_owner can rewrite checkpoints';
  END IF;
  IF has_table_privilege(
       'app_tenant_owner', 'public.metric_aggregate_checkpoints', 'SELECT')
     OR has_table_privilege(
       'app_tenant_owner', 'public.metric_aggregate_checkpoints', 'INSERT')
     OR has_table_privilege(
       'app_tenant_owner', 'public.metric_aggregate_checkpoints', 'UPDATE')
     OR has_table_privilege(
       'app_tenant_owner', 'public.metric_aggregate_checkpoints', 'DELETE')
     OR has_table_privilege(
       'app_tenant_owner', 'public.metric_aggregate_checkpoints', 'TRUNCATE') THEN
    RAISE EXCEPTION '12 verification: app_tenant_owner has checkpoint privileges';
  END IF;
  FOREACH v_name IN ARRAY ARRAY['app_role','svc_ingest','nms_auth'] LOOP
    IF has_table_privilege(
         v_name::name, 'public.metric_aggregate_checkpoints', 'SELECT')
       OR has_table_privilege(
         v_name::name, 'public.metric_aggregate_checkpoints', 'INSERT')
       OR has_table_privilege(
         v_name::name, 'public.metric_aggregate_checkpoints', 'UPDATE')
       OR has_table_privilege(
         v_name::name, 'public.metric_aggregate_checkpoints', 'DELETE')
       OR has_table_privilege(
         v_name::name, 'public.metric_aggregate_checkpoints', 'TRUNCATE') THEN
      RAISE EXCEPTION '12 verification: % has checkpoint privileges', v_name;
    END IF;
  END LOOP;

  IF EXISTS (
    SELECT 1
    FROM pg_default_acl d
    JOIN pg_namespace n ON n.oid = d.defaclnamespace
    CROSS JOIN LATERAL aclexplode(d.defaclacl) acl
    WHERE n.nspname = '_timescaledb_internal'
      AND (
        acl.grantee = 0
        OR acl.grantee IN (
          SELECT oid FROM pg_roles
          WHERE rolname IN ('app_role','svc_ingest','nms_auth')
        )
      )
  ) THEN
    RAISE EXCEPTION '12 verification: default privileges expose internal tables to tenant roles';
  END IF;

  SELECT count(*) INTO v
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relname IN ('metric_if','metric_host','metric_sensor')
    AND c.relrowsecurity;
  IF v <> 3 THEN
    RAISE EXCEPTION '12 verification: raw RLS not restored (%)', v;
  END IF;

  SELECT count(*) INTO v
  FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname = 'app_tenant'
    AND p.proname IN ('metric_if_5m_query','metric_if_1h_query',
                      'metric_host_5m_query','metric_host_1h_query',
                      'metric_sensor_5m_query','metric_sensor_1h_query')
    AND p.prosecdef
    AND EXISTS (
      SELECT 1 FROM unnest(p.proconfig) cfg
      WHERE cfg = 'search_path=pg_catalog, pg_temp'
    );
  IF v <> 6 THEN
    RAISE EXCEPTION '12 verification: hardened tenant functions wrong (%)', v;
  END IF;

  IF has_function_privilege('svc_ingest',
       'app_tenant.metric_if_5m_query(uuid,uuid,text,timestamptz,timestamptz)',
       'EXECUTE') THEN
    RAISE EXCEPTION '12 verification: svc_ingest has tenant query EXECUTE';
  END IF;

  IF NOT EXISTS (
    SELECT FROM pg_proc p
    JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'app_tenant'
      AND p.proname = 'metric_if_counter_rate_query'
      AND p.prosecdef
      AND EXISTS (
        SELECT 1 FROM unnest(p.proconfig) cfg
        WHERE cfg = 'search_path=pg_catalog, pg_temp'
      )
  ) THEN
    RAISE EXCEPTION '12 verification: counter-rate caller is missing or not hardened';
  END IF;

  IF NOT has_function_privilege(
       'app_role',
       'app_tenant.metric_if_counter_rate_query(text,uuid,uuid,text,timestamptz,timestamptz)',
       'EXECUTE')
     OR has_function_privilege(
       'svc_ingest',
       'app_tenant.metric_if_counter_rate_query(text,uuid,uuid,text,timestamptz,timestamptz)',
       'EXECUTE') THEN
    RAISE EXCEPTION '12 verification: counter-rate caller privileges wrong';
  END IF;

  IF has_function_privilege(
       'svc_ingest',
       'public.metric_counter_rate(double precision,double precision,timestamptz,timestamptz,smallint,double precision,bigint,bigint,integer,boolean,boolean)',
       'EXECUTE') THEN
    RAISE EXCEPTION '12 verification: svc_ingest can execute counter-rate helper';
  END IF;

  -- TimescaleDB can key a continuous-aggregate job by either the view name or
  -- the materialization hypertable name. Match both catalog representations,
  -- require exactly one retention policy per aggregate, and verify retention
  -- by interval components rather than by text or full-interval equality.
  FOREACH v_name IN ARRAY a_views LOOP
    SELECT ca.materialization_hypertable_schema,
           ca.materialization_hypertable_name
      INTO v_mat_schema, v_mat_name
    FROM timescaledb_information.continuous_aggregates ca
    WHERE ca.view_schema = 'public' AND ca.view_name::text = v_name;

    SELECT count(*),
           count(*) FILTER (WHERE j.owner::text = 'app_tenant_cagg_owner'),
           min((j.config->>'drop_after')::interval)
      INTO v_jobs, v_owned_jobs, v_drop_after
    FROM timescaledb_information.jobs j
    WHERE j.proc_name = 'policy_retention'
      AND (
        (j.hypertable_schema = 'public' AND j.hypertable_name::text = v_name)
        OR (
          j.hypertable_schema = v_mat_schema
          AND j.hypertable_name::text = v_mat_name
        )
      );

    IF v_jobs <> 1 THEN
      RAISE EXCEPTION '12 verification: % retention policies registered for %',
        v_jobs, v_name;
    END IF;
    IF v_owned_jobs <> 1 THEN
      RAISE EXCEPTION '12 verification: % retention policy has the wrong owner',
        v_name;
    END IF;
    IF v_drop_after IS NULL THEN
      RAISE EXCEPTION '12 verification: % retention interval is missing', v_name;
    END IF;

    IF position('_5m_' IN v_name) > 0 THEN
      IF EXTRACT(YEAR FROM v_drop_after) <> 0
         OR EXTRACT(MONTH FROM v_drop_after) <> 0
         OR EXTRACT(DAY FROM v_drop_after) <> 90
         OR EXTRACT(HOUR FROM v_drop_after) <> 0
         OR EXTRACT(MINUTE FROM v_drop_after) <> 0
         OR EXTRACT(SECOND FROM v_drop_after) <> 0 THEN
        RAISE EXCEPTION '12 verification: % 5-minute retention components are wrong: %',
          v_name, v_drop_after;
      END IF;
    ELSE
      IF EXTRACT(YEAR FROM v_drop_after) <> 1
         OR EXTRACT(MONTH FROM v_drop_after) <> 0
         OR EXTRACT(DAY FROM v_drop_after) <> 0
         OR EXTRACT(HOUR FROM v_drop_after) <> 0
         OR EXTRACT(MINUTE FROM v_drop_after) <> 0
         OR EXTRACT(SECOND FROM v_drop_after) <> 0 THEN
        RAISE EXCEPTION '12 verification: % hourly retention components are wrong: %',
          v_name, v_drop_after;
      END IF;
    END IF;
  END LOOP;

  IF EXISTS (
    SELECT
    FROM timescaledb_information.jobs j
    JOIN timescaledb_information.continuous_aggregates ca
      ON (
        (
          j.hypertable_schema = ca.view_schema
          AND j.hypertable_name::text = ca.view_name::text
        )
        OR (
          j.hypertable_schema = ca.materialization_hypertable_schema
          AND j.hypertable_name::text = ca.materialization_hypertable_name::text
        )
      )
    WHERE ca.view_schema = 'public'
      AND ca.view_name::text = ANY (a_views)
      AND j.proc_name = 'policy_refresh_continuous_aggregate'
  ) THEN
    RAISE EXCEPTION '12 verification: refresh policy registered inside migration';
  END IF;
END
$$;
