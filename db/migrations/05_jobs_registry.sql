-- NMS migration 05_jobs_registry.sql (Rev.4 + Rev.5 G1/G3/G4, stages 01-05)
-- Tables: poll_schedules, poll_jobs (+lease_token/lease_seq), poll_results,
--         ingest_idempotency (BRIN), log_ingest_keys.
-- SCOPE DECISION (locked): metric_defs is INTENTIONALLY DEFERRED.
-- Rev.4 specifies metric_defs only as "seed, no RLS" with no columns, types,
-- constraints, or indexes; Rev.5 refers back to Rev.4 and adds nothing.
-- No metric_defs table or placeholder is created here. Its absence is
-- expected (asserted in verification + tests). It is a standalone design
-- blocker for whichever later stage requires metric definitions; it is NOT
-- automatically part of stage 06.
-- Forward-only, idempotent. RLS deferred to stage 11. No hypertables
-- (stage 06), no dlq_entries writes (stage 10), no app code.
--
-- Job lifecycle (Rev.4 F8 + Rev.5 G4):
--   claim (single statement, one worker wins):
--     UPDATE poll_jobs SET status='leased', lease_token=gen_random_uuid(),
--       lease_seq=lease_seq+1, leased_by=:w, leased_at=now(), attempts=attempts+1
--       WHERE job_id=:j AND status='queued' RETURNING lease_token, lease_seq;
--   reclaim stale:
--     UPDATE poll_jobs SET status='queued', leased_by=NULL, leased_at=NULL
--       WHERE status='leased' AND leased_at < now() - INTERVAL '5 minutes';
--   complete (4-part fencing, both token AND seq required):
--     UPDATE poll_jobs SET status='done'
--       WHERE job_id=:j AND status='leased' AND lease_token=:tok AND lease_seq=:seq;
--     0 rows = stale/superseded -> app-level 409 + DLQ (dlq_entries is stage 10,
--     so this migration never writes it; tests assert the 0-row outcome only).
--   attempts>3 -> dlq transition is app/sweeper logic (same deferral).
--   Terminal done/failed/dlq rows are immutable except result_summary
--   write-once (NULL -> value, all other columns unchanged).
-- Idempotency (Rev.5 G3 atomic-registry pattern):
--   WITH reg AS (INSERT INTO ingest_idempotency(idempotency_key, org_id, site_id, job_id)
--     VALUES (:key,:org,:site,:job) ON CONFLICT DO NOTHING RETURNING idempotency_key)
--     INSERT INTO <target>(...) SELECT ... WHERE EXISTS (SELECT 1 FROM reg);
--   conflict -> 0 target rows, COMMIT as duplicate; pre-COMMIT error ->
--   ROLLBACK removes registry -> safe retry.
-- Cleanup (Rev.5 G1 ctid batches, scheduler-owned, documented only):
--   DELETE FROM ingest_idempotency WHERE ctid IN
--     (SELECT ctid FROM ingest_idempotency WHERE first_seen < now() - INTERVAL '16 days' LIMIT 10000);
--   Same pattern for log_ingest_keys with a 31-day TTL.
-- log_ingest_keys: hash = sha256(org|site|source_ip|trunc(time,sec)|facility|trap_oid|message).

-- ---------------------------------------------------------------- guard
-- Fail on pre-existing jobs/registry tables not recorded by this migration.
DO $$
BEGIN
  IF to_regclass('public.schema_migrations') IS NULL THEN
    IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
               AND tablename IN ('poll_schedules','poll_jobs','poll_results','ingest_idempotency','log_ingest_keys')) THEN
      RAISE EXCEPTION '05_jobs_registry guard: pre-existing jobs/registry tables not managed by migrations';
    END IF;
  ELSIF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
                AND tablename IN ('poll_schedules','poll_jobs','poll_results','ingest_idempotency','log_ingest_keys'))
        AND NOT EXISTS (SELECT FROM schema_migrations WHERE version_num = '05_jobs_registry') THEN
    RAISE EXCEPTION '05_jobs_registry guard: pre-existing jobs/registry tables not managed by migrations';
  END IF;
END
$$;

-- ---------------------------------------------------------------- helpers
-- Same-org guard for poll_jobs.profile_id (Rev.4 section 6 names
-- poll_jobs.profile_id; G6 pattern with FOR KEY SHARE against TOCTOU).
-- device_id tenancy is enforced declaratively by the composite FK below.
CREATE OR REPLACE FUNCTION check_poll_jobs_same_org() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_org UUID;
BEGIN
  IF NEW.profile_id IS NOT NULL THEN
    SELECT org_id INTO v_org FROM monitoring_profiles WHERE id = NEW.profile_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'poll_jobs.profile_id % does not exist', NEW.profile_id;
    END IF;
    IF v_org IS DISTINCT FROM NEW.org_id THEN
      RAISE EXCEPTION 'cross-org monitoring_profiles reference';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- Terminal-state guard: done/failed/dlq rows are immutable except a single
-- result_summary write (NULL -> non-NULL with every other column unchanged).
CREATE OR REPLACE FUNCTION guard_poll_jobs_terminal() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status IN ('done','failed','dlq') THEN
    IF TG_OP = 'DELETE' THEN
      RAISE EXCEPTION 'poll_jobs % terminal row immutable', OLD.job_id;
    END IF;
    IF NOT (OLD.result_summary IS NULL AND NEW.result_summary IS NOT NULL
            AND (NEW.job_id, NEW.org_id, NEW.site_id, NEW.device_id, NEW.profile_id,
                 NEW.cycle_at, NEW.idempotency_key, NEW.status, NEW.attempts,
                 NEW.leased_by, NEW.leased_at, NEW.lease_token, NEW.lease_seq,
                 NEW.created_at)
                IS NOT DISTINCT FROM
                (OLD.job_id, OLD.org_id, OLD.site_id, OLD.device_id, OLD.profile_id,
                 OLD.cycle_at, OLD.idempotency_key, OLD.status, OLD.attempts,
                 OLD.leased_by, OLD.leased_at, OLD.lease_token, OLD.lease_seq,
                 OLD.created_at)) THEN
      RAISE EXCEPTION 'poll_jobs % terminal row immutable (result_summary write-once only)', OLD.job_id;
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- ---------------------------------------------------------------- poll_schedules (Rev.4 names)
-- Tenant-safe composite device FK only; no device_id-only FK.
CREATE TABLE IF NOT EXISTS poll_schedules (
  device_id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  next_poll_at TIMESTAMPTZ,
  interval_sec INT NOT NULL CHECK (interval_sec > 0),
  jitter_sec INT CHECK (jitter_sec IS NULL OR jitter_sec >= 0),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  CONSTRAINT poll_schedules_device_tenant_fk
    FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS poll_schedules_next_idx ON poll_schedules (next_poll_at);

-- ---------------------------------------------------------------- poll_jobs (Rev.4 names + Rev.5 G4 lease columns)
CREATE TABLE IF NOT EXISTS poll_jobs (
  job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID,
  profile_id UUID REFERENCES monitoring_profiles(id) ON DELETE SET NULL,
  cycle_at TIMESTAMPTZ NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','leased','done','failed','dlq')),
  attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  leased_by TEXT,
  leased_at TIMESTAMPTZ,
  lease_token UUID,
  lease_seq BIGINT NOT NULL DEFAULT 0 CHECK (lease_seq >= 0),
  result_summary TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  CONSTRAINT poll_jobs_device_tenant_fk
    FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  CONSTRAINT poll_jobs_org_site_job_uniq UNIQUE (org_id, site_id, job_id)
);

CREATE INDEX IF NOT EXISTS poll_jobs_claim_idx ON poll_jobs (org_id, site_id, status, leased_at);
CREATE INDEX IF NOT EXISTS poll_jobs_device_idx ON poll_jobs (device_id);

DROP TRIGGER IF EXISTS trg_poll_jobs_same_org ON poll_jobs;
CREATE TRIGGER trg_poll_jobs_same_org BEFORE INSERT OR UPDATE OF org_id, profile_id ON poll_jobs
  FOR EACH ROW EXECUTE FUNCTION check_poll_jobs_same_org();

DROP TRIGGER IF EXISTS trg_poll_jobs_terminal_guard ON poll_jobs;
CREATE TRIGGER trg_poll_jobs_terminal_guard BEFORE UPDATE OR DELETE ON poll_jobs
  FOR EACH ROW EXECUTE FUNCTION guard_poll_jobs_terminal();

-- ---------------------------------------------------------------- poll_results (Rev.4 names)
-- Tenant-safe composite job relationship only; one result per job via
-- UNIQUE(org_id, site_id, job_id). No bare job_id-only reliance.
CREATE TABLE IF NOT EXISTS poll_results (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id UUID NOT NULL,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  success BOOLEAN NOT NULL,
  latency_ms INT CHECK (latency_ms IS NULL OR latency_ms >= 0),
  points_written INT CHECK (points_written IS NULL OR points_written >= 0),
  error TEXT,
  finished_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  CONSTRAINT poll_results_job_tenant_fk
    FOREIGN KEY (org_id, site_id, job_id) REFERENCES poll_jobs(org_id, site_id, job_id) ON DELETE CASCADE,
  CONSTRAINT poll_results_org_site_job_uniq UNIQUE (org_id, site_id, job_id)
);

CREATE INDEX IF NOT EXISTS poll_results_job_idx ON poll_results (job_id);

-- ---------------------------------------------------------------- ingest_idempotency (Rev.4 DDL = Rev.5 DDL; G3 writer, G1 cleanup)
-- job_id carries no FK by design: registry keys must be writable independent
-- of job-row lifetime; tenant scoping is via org_id/site_id columns.
CREATE TABLE IF NOT EXISTS ingest_idempotency (
  idempotency_key TEXT PRIMARY KEY,
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  job_id UUID,
  first_seen TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ingest_idem_first_seen_brin ON ingest_idempotency USING BRIN (first_seen);

-- ---------------------------------------------------------------- log_ingest_keys (Rev.4 + Rev.5 sketch)
-- Registry-only table (no tenant columns/FKs in either source); hash formula
-- documented in the file header. TTL/cleanup documented, scheduler-owned.
CREATE TABLE IF NOT EXISTS log_ingest_keys (
  hash TEXT PRIMARY KEY,
  first_seen TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- grants (stages 01-05: RLS deferred to stage 11)
-- Jobs need UPDATE for claim/complete/reclaim paths (unlike append-only audit).
GRANT SELECT, INSERT, UPDATE, DELETE ON poll_schedules TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON poll_jobs TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON poll_results TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON ingest_idempotency TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON log_ingest_keys TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification (fail on unexpected pre-existing defs)
DO $$
DECLARE
  v_count INT;
  v_total INT;
BEGIN
  -- Column-count checks (reject extra/missing columns).
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='poll_schedules';
  IF v_total <> 7 THEN
    RAISE EXCEPTION '05 verification: poll_schedules has % columns (expected 7)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='poll_jobs';
  IF v_total <> 15 THEN
    RAISE EXCEPTION '05 verification: poll_jobs has % columns (expected 15)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='poll_jobs'
    AND column_name IN ('job_id','org_id','site_id','device_id','profile_id','cycle_at','idempotency_key','status','attempts','leased_by','leased_at','lease_token','lease_seq','result_summary','created_at');
  IF v_count <> 15 THEN
    RAISE EXCEPTION '05 verification: poll_jobs has % of 15 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='poll_results';
  IF v_total <> 10 THEN
    RAISE EXCEPTION '05 verification: poll_results has % columns (expected 10)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='ingest_idempotency';
  IF v_total <> 5 THEN
    RAISE EXCEPTION '05 verification: ingest_idempotency has % columns (expected 5)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='log_ingest_keys';
  IF v_total <> 2 THEN
    RAISE EXCEPTION '05 verification: log_ingest_keys has % columns (expected 2)', v_total;
  END IF;
  -- Tenant keys / relationships must exist.
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'poll_jobs_org_site_job_uniq') THEN
    RAISE EXCEPTION '05 verification: poll_jobs_org_site_job_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'poll_jobs_device_tenant_fk') THEN
    RAISE EXCEPTION '05 verification: poll_jobs_device_tenant_fk missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'poll_schedules_device_tenant_fk') THEN
    RAISE EXCEPTION '05 verification: poll_schedules_device_tenant_fk missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'poll_results_job_tenant_fk') THEN
    RAISE EXCEPTION '05 verification: poll_results_job_tenant_fk missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'poll_results_org_site_job_uniq') THEN
    RAISE EXCEPTION '05 verification: poll_results_org_site_job_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_poll_jobs_same_org') THEN
    RAISE EXCEPTION '05 verification: trg_poll_jobs_same_org missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_poll_jobs_terminal_guard') THEN
    RAISE EXCEPTION '05 verification: trg_poll_jobs_terminal_guard missing';
  END IF;
  -- metric_defs is intentionally deferred (Decision 5): its absence is expected.
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = 'metric_defs') THEN
    RAISE EXCEPTION '05 verification: metric_defs must remain deferred (no placeholder table)';
  END IF;
END
$$;
