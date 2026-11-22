-- Stage 12 continuous-aggregate refresh-policy registration.
-- Executed by stage12-refresh-policies.sh through one psql session, without
-- BEGIN/COMMIT. Each registration statement autocommits separately. The
-- wrapper supplies every interval through psql variables; there are no
-- approved default schedules or windows in this file.
--
-- Registration is deliberately non-atomic because the approved path must run
-- outside a migration transaction. A dedicated nonblocking advisory lock
-- serializes attempts. Before the first policy mutation, all six targets and
-- their pre-existing jobs are validated and recorded. The six add operations
-- use ON_ERROR_STOP off only inside this script so that a failure can be
-- reported explicitly; a failed attempt never deletes, replaces, or
-- reconfigures a job that existed before the attempt.
--
-- Existing jobs are drift-checked before registration. The caller supplies a
-- strictly positive retention margin; the start offset plus margin must stay
-- inside the applicable source-retention boundary (raw 14 days for 5-minute
-- policies, 5-minute 90 days for hourly policies). No margin default exists;
-- the acceptable value remains subject to owner approval. Registration itself
-- runs as app_tenant_cagg_owner, the dedicated LOGIN owner of the aggregate
-- views, so the resulting jobs are owned by that role. The dedicated owner has
-- no membership in app_tenant_owner or tenant roles; the operator/migration
-- role must only be able to SET ROLE to the dedicated owner.

SELECT pg_try_advisory_lock(hashtext('nms-stage12-refresh-policies')) AS stage12_policy_locked
\gset
\if :stage12_policy_locked
\else
DO $$BEGIN RAISE EXCEPTION 'refresh policies: registration lock is held by another run'; END$$;
\endif

CREATE TEMP TABLE _stage12_refresh_expected (
  view_name TEXT PRIMARY KEY,
  start_offset INTERVAL NOT NULL,
  end_offset INTERVAL NOT NULL,
  schedule_interval INTERVAL NOT NULL
);

INSERT INTO _stage12_refresh_expected
  (view_name, start_offset, end_offset, schedule_interval)
VALUES
  ('metric_if_5m_v1',     :'five_start'::interval, :'five_end'::interval, :'five_schedule'::interval),
  ('metric_host_5m_v1',   :'five_start'::interval, :'five_end'::interval, :'five_schedule'::interval),
  ('metric_sensor_5m_v1', :'five_start'::interval, :'five_end'::interval, :'five_schedule'::interval),
  ('metric_if_1h_v1',     :'hour_start'::interval, :'hour_end'::interval, :'hour_schedule'::interval),
  ('metric_host_1h_v1',   :'hour_start'::interval, :'hour_end'::interval, :'hour_schedule'::interval),
  ('metric_sensor_1h_v1', :'hour_start'::interval, :'hour_end'::interval, :'hour_schedule'::interval);

-- Jobs may be keyed by the continuous-aggregate view name or by the
-- materialization hypertable name. Record both catalog representations for
-- every expected view before validating or reporting any job.
CREATE TEMP TABLE _stage12_cagg_targets (
  view_name TEXT PRIMARY KEY,
  view_schema NAME NOT NULL,
  view_relname NAME NOT NULL,
  mat_schema NAME NOT NULL,
  mat_name NAME NOT NULL
);

CREATE TEMP TABLE _stage12_margin (
  margin INTERVAL NOT NULL
);

INSERT INTO _stage12_margin (margin) VALUES (:'retention_margin'::interval);

CREATE TEMP TABLE _stage12_skip_fault (
  view_name TEXT PRIMARY KEY
);

INSERT INTO _stage12_skip_fault (view_name)
SELECT NULLIF(:'fault_view', '')
WHERE NULLIF(:'fault_view', '') IS NOT NULL;

CREATE TEMP TABLE _stage12_preexisting_views (
  view_name TEXT PRIMARY KEY
);

DO $$
DECLARE
  r RECORD;
  v_jobs INT;
  v_start INTERVAL;
  v_end INTERVAL;
  v_schedule INTERVAL;
  v_owner NAME;
  v_margin INTERVAL;
  v_role RECORD;
BEGIN
  SELECT * INTO v_role FROM pg_roles WHERE rolname = 'app_tenant_cagg_owner';
  IF NOT FOUND OR NOT (
    v_role.rolcanlogin
    AND NOT v_role.rolsuper
    AND NOT v_role.rolcreatedb
    AND NOT v_role.rolcreaterole
    AND NOT v_role.rolreplication
    AND NOT v_role.rolbypassrls
    AND NOT v_role.rolinherit
    AND v_role.rolconnlimit = 0
  ) THEN
    RAISE EXCEPTION 'refresh policies: app_tenant_cagg_owner is missing or unsafe';
  END IF;
  IF EXISTS (
    SELECT FROM pg_auth_members
    WHERE member = v_role.oid OR roleid = v_role.oid
  ) THEN
    RAISE EXCEPTION 'refresh policies: app_tenant_cagg_owner has role memberships';
  END IF;
  IF EXISTS (
    SELECT FROM pg_roles
    WHERE rolname = 'app_tenant_owner' AND rolcanlogin
  ) THEN
    RAISE EXCEPTION 'refresh policies: app_tenant_owner unexpectedly has LOGIN';
  END IF;

  SELECT count(*) INTO v_jobs FROM _stage12_refresh_expected;
  IF v_jobs <> 6 THEN
    RAISE EXCEPTION 'refresh policies: expected six views, found %', v_jobs;
  END IF;

  IF EXISTS (
    SELECT FROM _stage12_skip_fault
    WHERE view_name NOT IN (SELECT view_name FROM _stage12_refresh_expected)
  ) THEN
    RAISE EXCEPTION 'refresh policies: fault target is not one of the six expected views';
  END IF;

  SELECT count(*) INTO v_jobs
  FROM timescaledb_information.continuous_aggregates ca
  WHERE ca.view_schema = 'public'
    AND ca.view_name::text IN (SELECT view_name FROM _stage12_refresh_expected)
    AND ca.materialization_hypertable_schema IS NOT NULL
    AND ca.materialization_hypertable_name IS NOT NULL;
  IF v_jobs <> 6 THEN
    RAISE EXCEPTION 'refresh policies: expected six continuous aggregates, found %', v_jobs;
  END IF;

  INSERT INTO _stage12_cagg_targets
    (view_name, view_schema, view_relname, mat_schema, mat_name)
  SELECT e.view_name,
         ca.view_schema,
         ca.view_name,
         ca.materialization_hypertable_schema,
         ca.materialization_hypertable_name
  FROM _stage12_refresh_expected e
  JOIN timescaledb_information.continuous_aggregates ca
    ON ca.view_schema = 'public' AND ca.view_name::text = e.view_name
  WHERE ca.materialization_hypertable_schema IS NOT NULL
    AND ca.materialization_hypertable_name IS NOT NULL;

  SELECT count(*) INTO v_jobs FROM _stage12_cagg_targets;
  IF v_jobs <> 6 THEN
    RAISE EXCEPTION 'refresh policies: expected six catalog job targets, found %', v_jobs;
  END IF;

  SELECT count(*) INTO v_jobs
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relname::text IN (SELECT view_name FROM _stage12_refresh_expected)
    AND c.relowner = v_role.oid;
  IF v_jobs <> 6 THEN
    RAISE EXCEPTION 'refresh policies: expected six views owned by app_tenant_cagg_owner, found %', v_jobs;
  END IF;

  SELECT count(*) INTO v_jobs
  FROM timescaledb_information.continuous_aggregates ca
  WHERE ca.view_schema = 'public'
    AND ca.view_name::text IN (SELECT view_name FROM _stage12_refresh_expected)
    AND ca.materialized_only;
  IF v_jobs <> 6 THEN
    RAISE EXCEPTION 'refresh policies: expected six materialized_only views, found %', v_jobs;
  END IF;

  SELECT margin INTO v_margin FROM _stage12_margin;
  IF v_margin IS NULL OR v_margin <= interval '0' THEN
    RAISE EXCEPTION 'refresh policies: retention margin must be strictly positive';
  END IF;

  IF EXISTS (
    SELECT FROM _stage12_refresh_expected
    WHERE start_offset <= end_offset
       OR start_offset < interval '0'
       OR end_offset < interval '0'
       OR schedule_interval <= interval '0'
  ) THEN
    RAISE EXCEPTION 'refresh policies: windows/schedules are not bounded and positive';
  END IF;

  IF EXISTS (
    SELECT FROM _stage12_refresh_expected
    WHERE (
        view_name IN ('metric_if_5m_v1','metric_host_5m_v1','metric_sensor_5m_v1')
        AND (
          v_margin >= interval '14 days'
          OR start_offset + v_margin > interval '14 days'
        )
      )
      OR (
        view_name IN ('metric_if_1h_v1','metric_host_1h_v1','metric_sensor_1h_v1')
        AND (
          v_margin >= interval '90 days'
          OR start_offset + v_margin > interval '90 days'
        )
      )
  ) THEN
    RAISE EXCEPTION 'refresh policies: window start crosses the approved retention boundary after margin';
  END IF;

  FOR r IN SELECT * FROM _stage12_refresh_expected LOOP
    SELECT count(*) INTO v_jobs
    FROM timescaledb_information.jobs j
    JOIN _stage12_cagg_targets t ON t.view_name = r.view_name
    WHERE j.proc_name = 'policy_refresh_continuous_aggregate'
      AND (
        (
          j.hypertable_schema = t.view_schema
          AND j.hypertable_name::text = t.view_relname::text
        )
        OR (
          j.hypertable_schema = t.mat_schema
          AND j.hypertable_name::text = t.mat_name::text
        )
      );

    IF v_jobs > 1 THEN
      RAISE EXCEPTION 'refresh policies: duplicate jobs for %', r.view_name;
    ELSIF v_jobs = 1 THEN
      SELECT (j.config->>'start_offset')::interval,
             (j.config->>'end_offset')::interval,
             j.schedule_interval,
             j.owner
        INTO v_start, v_end, v_schedule, v_owner
      FROM timescaledb_information.jobs j
      JOIN _stage12_cagg_targets t ON t.view_name = r.view_name
      WHERE j.proc_name = 'policy_refresh_continuous_aggregate'
        AND (
          (
            j.hypertable_schema = t.view_schema
            AND j.hypertable_name::text = t.view_relname::text
          )
          OR (
            j.hypertable_schema = t.mat_schema
            AND j.hypertable_name::text = t.mat_name::text
          )
        );

      IF v_start IS DISTINCT FROM r.start_offset
         OR v_end IS DISTINCT FROM r.end_offset
         OR v_schedule IS DISTINCT FROM r.schedule_interval
         OR v_owner IS DISTINCT FROM 'app_tenant_cagg_owner'::name THEN
        RAISE EXCEPTION 'refresh policies: drift for %', r.view_name;
      END IF;

      INSERT INTO _stage12_preexisting_views (view_name) VALUES (r.view_name);
    END IF;
  END LOOP;
END
$$;

SELECT (:'fault_view' = 'metric_if_5m_v1')     AS stage12_skip_metric_if_5m_v1,
       (:'fault_view' = 'metric_host_5m_v1')   AS stage12_skip_metric_host_5m_v1,
       (:'fault_view' = 'metric_sensor_5m_v1') AS stage12_skip_metric_sensor_5m_v1,
       (:'fault_view' = 'metric_if_1h_v1')     AS stage12_skip_metric_if_1h_v1,
       (:'fault_view' = 'metric_host_1h_v1')   AS stage12_skip_metric_host_1h_v1,
       (:'fault_view' = 'metric_sensor_1h_v1') AS stage12_skip_metric_sensor_1h_v1
\gset

SET ROLE app_tenant_cagg_owner;
\set ON_ERROR_STOP off
\set stage12_ok_metric_if_5m_v1 false
\set stage12_ok_metric_host_5m_v1 false
\set stage12_ok_metric_sensor_5m_v1 false
\set stage12_ok_metric_if_1h_v1 false
\set stage12_ok_metric_host_1h_v1 false
\set stage12_ok_metric_sensor_1h_v1 false

\if :stage12_skip_metric_if_5m_v1
DO $$BEGIN RAISE EXCEPTION 'test-only injected refresh-policy failure'; END$$;
\set stage12_ok_metric_if_5m_v1 false
\else
SELECT add_continuous_aggregate_policy(
  'public.metric_if_5m_v1',
  start_offset => :'five_start'::interval,
  end_offset => :'five_end'::interval,
  schedule_interval => :'five_schedule'::interval,
  if_not_exists => TRUE
);
\if :ERROR
\set stage12_ok_metric_if_5m_v1 false
\else
\set stage12_ok_metric_if_5m_v1 true
\endif
\endif

\if :stage12_skip_metric_host_5m_v1
DO $$BEGIN RAISE EXCEPTION 'test-only injected refresh-policy failure'; END$$;
\set stage12_ok_metric_host_5m_v1 false
\else
SELECT add_continuous_aggregate_policy(
  'public.metric_host_5m_v1',
  start_offset => :'five_start'::interval,
  end_offset => :'five_end'::interval,
  schedule_interval => :'five_schedule'::interval,
  if_not_exists => TRUE
);
\if :ERROR
\set stage12_ok_metric_host_5m_v1 false
\else
\set stage12_ok_metric_host_5m_v1 true
\endif
\endif

\if :stage12_skip_metric_sensor_5m_v1
DO $$BEGIN RAISE EXCEPTION 'test-only injected refresh-policy failure'; END$$;
\set stage12_ok_metric_sensor_5m_v1 false
\else
SELECT add_continuous_aggregate_policy(
  'public.metric_sensor_5m_v1',
  start_offset => :'five_start'::interval,
  end_offset => :'five_end'::interval,
  schedule_interval => :'five_schedule'::interval,
  if_not_exists => TRUE
);
\if :ERROR
\set stage12_ok_metric_sensor_5m_v1 false
\else
\set stage12_ok_metric_sensor_5m_v1 true
\endif
\endif

\if :stage12_skip_metric_if_1h_v1
DO $$BEGIN RAISE EXCEPTION 'test-only injected refresh-policy failure'; END$$;
\set stage12_ok_metric_if_1h_v1 false
\else
SELECT add_continuous_aggregate_policy(
  'public.metric_if_1h_v1',
  start_offset => :'hour_start'::interval,
  end_offset => :'hour_end'::interval,
  schedule_interval => :'hour_schedule'::interval,
  if_not_exists => TRUE
);
\if :ERROR
\set stage12_ok_metric_if_1h_v1 false
\else
\set stage12_ok_metric_if_1h_v1 true
\endif
\endif

\if :stage12_skip_metric_host_1h_v1
DO $$BEGIN RAISE EXCEPTION 'test-only injected refresh-policy failure'; END$$;
\set stage12_ok_metric_host_1h_v1 false
\else
SELECT add_continuous_aggregate_policy(
  'public.metric_host_1h_v1',
  start_offset => :'hour_start'::interval,
  end_offset => :'hour_end'::interval,
  schedule_interval => :'hour_schedule'::interval,
  if_not_exists => TRUE
);
\if :ERROR
\set stage12_ok_metric_host_1h_v1 false
\else
\set stage12_ok_metric_host_1h_v1 true
\endif
\endif

\if :stage12_skip_metric_sensor_1h_v1
DO $$BEGIN RAISE EXCEPTION 'test-only injected refresh-policy failure'; END$$;
\set stage12_ok_metric_sensor_1h_v1 false
\else
SELECT add_continuous_aggregate_policy(
  'public.metric_sensor_1h_v1',
  start_offset => :'hour_start'::interval,
  end_offset => :'hour_end'::interval,
  schedule_interval => :'hour_schedule'::interval,
  if_not_exists => TRUE
);
\if :ERROR
\set stage12_ok_metric_sensor_1h_v1 false
\else
\set stage12_ok_metric_sensor_1h_v1 true
\endif
\endif

\set ON_ERROR_STOP on
RESET ROLE;

CREATE TEMP TABLE _stage12_registration_attempts (
  view_name TEXT PRIMARY KEY,
  operation_ok BOOLEAN NOT NULL
);

INSERT INTO _stage12_registration_attempts (view_name, operation_ok) VALUES
  ('metric_if_5m_v1',     :'stage12_ok_metric_if_5m_v1'::boolean),
  ('metric_host_5m_v1',   :'stage12_ok_metric_host_5m_v1'::boolean),
  ('metric_sensor_5m_v1', :'stage12_ok_metric_sensor_5m_v1'::boolean),
  ('metric_if_1h_v1',     :'stage12_ok_metric_if_1h_v1'::boolean),
  ('metric_host_1h_v1',   :'stage12_ok_metric_host_1h_v1'::boolean),
  ('metric_sensor_1h_v1', :'stage12_ok_metric_sensor_1h_v1'::boolean);

CREATE TEMP TABLE _stage12_registration_report AS
SELECT r.view_name,
       (p.view_name IS NOT NULL) AS preexisting,
       a.operation_ok,
       (
         SELECT count(*)
         FROM timescaledb_information.jobs j
         JOIN _stage12_cagg_targets t ON t.view_name = r.view_name
         WHERE j.proc_name = 'policy_refresh_continuous_aggregate'
           AND (
             (
               j.hypertable_schema = t.view_schema
               AND j.hypertable_name::text = t.view_relname::text
             )
             OR (
               j.hypertable_schema = t.mat_schema
               AND j.hypertable_name::text = t.mat_name::text
             )
           )
       ) AS job_count,
       (
         SELECT count(*)
         FROM timescaledb_information.jobs j
         JOIN _stage12_cagg_targets t ON t.view_name = r.view_name
         WHERE j.proc_name = 'policy_refresh_continuous_aggregate'
           AND (
             (
               j.hypertable_schema = t.view_schema
               AND j.hypertable_name::text = t.view_relname::text
             )
             OR (
               j.hypertable_schema = t.mat_schema
               AND j.hypertable_name::text = t.mat_name::text
             )
           )
           AND j.owner::text = 'app_tenant_cagg_owner'
           AND (j.config->>'start_offset')::interval IS NOT DISTINCT FROM r.start_offset
           AND (j.config->>'end_offset')::interval IS NOT DISTINCT FROM r.end_offset
           AND j.schedule_interval IS NOT DISTINCT FROM r.schedule_interval
       ) AS matching_count
FROM _stage12_refresh_expected r
LEFT JOIN _stage12_preexisting_views p USING (view_name)
LEFT JOIN _stage12_registration_attempts a USING (view_name);

CREATE TEMP TABLE _stage12_registration_status AS
SELECT view_name,
       preexisting,
       operation_ok,
       job_count,
       matching_count,
       CASE
         WHEN job_count = 0 THEN 'missing'
         WHEN job_count > 1 THEN 'duplicate'
         WHEN matching_count <> 1 THEN 'mismatched'
         WHEN NOT operation_ok THEN 'attempt-failed'
         WHEN preexisting THEN 'preexisting-ok'
         ELSE 'created-ok'
       END AS status
FROM _stage12_registration_report;

SELECT pg_advisory_unlock(hashtext('nms-stage12-refresh-policies')) AS stage12_policy_unlocked
\gset

DO $$
DECLARE
  v_problem TEXT;
  v_summary TEXT;
BEGIN
  SELECT string_agg(
           format('%s=%s (preexisting=%s, jobs=%s, matching=%s)',
                  view_name, status, preexisting, job_count, matching_count),
           '; ' ORDER BY view_name)
    INTO v_problem
  FROM _stage12_registration_status
  WHERE status NOT IN ('preexisting-ok','created-ok');

  SELECT string_agg(format('%s=%s', view_name, status), ', ' ORDER BY view_name)
    INTO v_summary
  FROM _stage12_registration_status;

  IF v_problem IS NOT NULL THEN
    RAISE EXCEPTION 'refresh policies: partial registration (operator recovery required; pre-existing jobs were not modified): %', v_problem;
  END IF;

  RAISE NOTICE 'refresh policies: %', v_summary;
END
$$;

DROP TABLE _stage12_registration_status;
DROP TABLE _stage12_registration_report;
DROP TABLE _stage12_registration_attempts;
DROP TABLE _stage12_preexisting_views;
DROP TABLE _stage12_skip_fault;
DROP TABLE _stage12_margin;
DROP TABLE _stage12_cagg_targets;
DROP TABLE _stage12_refresh_expected;
