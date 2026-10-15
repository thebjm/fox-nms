-- NMS migration 10_ops.sql (Rev.4 sec.7 + Stage 10 Decision Record, stages 01-10)
-- Tables: pollers, dlq_entries (+worker_sites view, dlq_by_stream view).
-- Labels: [A] = authoritative Rev.4/Rev.5/ARCH (verbatim or section-0 convention).
--         [D] = derived requirement (forced by [A], no new facts).
--         [O] = OWNER-APPROVED decision (docs/STAGE_10_DECISION_RECORD.md).
--   * File/table/view list, sites-registers-pollers relationship,
--     worker_sites(worker_id,org_id,site_id) arity for set_tenant,
--     dlq redacted-only, tenant composite-FK + CASCADE convention,
--     OLTP PK id UUID + created_at conventions: [A].
--   * Composite tenant FK targets, jsonb_build_object allow-lists,
--     revoke-first least-privilege shape: [D].
--   * Stream literals, no-CHECK stream, UNIQUE(stream,source_id),
--     reason always NULL + CHECK, exact payload key sets, passthrough
--     dlq_by_stream, privilege split, global UNIQUE(worker_id),
--     CASCADE DLQ retention trade-off, backfill scope: [O] locked.
-- C1 [O]: stream TEXT NOT NULL without CHECK; literals only
--   notification_outbox / poll_jobs (owner vocabulary); source_id UUID
--   NOT NULL; UNIQUE(stream, source_id).
-- C2-B [O]: reason always NULL via CHECK (reason IS NULL); never copy
--   notification_outbox.last_error or poll_jobs.result_summary into any
--   DLQ field; allow-list-only payloads via jsonb_build_object.
-- C3-A [O]: Stage 07 FAIL_SQL preserved byte-for-byte by the application;
--   this migration does not redefine retry semantics. DLQ insert for the
--   outbox stream happens in the same application transaction only when
--   the resulting outbox row is failed, ON CONFLICT (stream, source_id)
--   DO NOTHING.
-- C4-A [O]: poll_jobs transitions to dlq only from queued/leased, status
--   only, lease token/sequence preserved; DLQ insert in the same
--   application transaction, ON CONFLICT (stream, source_id) DO NOTHING.
-- Worker lifecycle is an application contract (ARCH sec.12 enrollment /
--   CSR / rotation / JWT / revocation via sites.revoked + blocklist/CRL);
--   this migration creates no enrollment, rotation, or auth behavior.
-- Deferrals (intentional): RLS/policies/set_tenant are stage 11;
--   aggregates are stage 12; no cleanup/retention job in stage 10
--   (DLQ retention deferred by owner decision); metric_defs still
--   deferred (Decision 5, see 05/06).
-- Canonical writer transactions (app-level, tested as contract
--   conformance in test_10_ops.py; NOT implemented here):
--   * outbox: FAIL_SQL UPDATE ... WHERE id=:o (existing bytes) +
--     conditional INSERT INTO dlq_entries(stream='notification_outbox',
--     source_id=:o, ...) ON CONFLICT DO NOTHING, same txn, only if
--     resulting status='failed'.
--   * jobs: UPDATE poll_jobs SET status='dlq'
--     WHERE job_id=:j AND status IN ('queued','leased') +
--     INSERT INTO dlq_entries(stream='poll_jobs', source_id=:j, ...)
--     ON CONFLICT DO NOTHING, same txn; failure rolls back both.
-- Forward-only, idempotent. No hypertables. No triggers. No functions.
-- No RLS/policies. Runner owns BEGIN/COMMIT and schema_migrations
-- recording: this file issues no COMMIT/ROLLBACK and never writes the
-- migration ledger.

-- ---------------------------------------------------------------- guard
-- Fail on pre-existing Stage 10 objects not recorded by this migration.
-- Views live in pg_class/pg_views (not pg_tables), so check pg_class to
-- cover tables AND views; IF NOT EXISTS alone must never silently adopt
-- foreign definitions.
DO $$
BEGIN
  IF to_regclass('public.schema_migrations') IS NULL THEN
    IF EXISTS (SELECT FROM pg_class WHERE relnamespace = 'public'::regnamespace
               AND relname IN ('pollers','dlq_entries','worker_sites','dlq_by_stream')) THEN
      RAISE EXCEPTION '10_ops guard: pre-existing ops/DLQ objects not managed by migrations';
    END IF;
  ELSIF EXISTS (SELECT FROM pg_class WHERE relnamespace = 'public'::regnamespace
                 AND relname IN ('pollers','dlq_entries','worker_sites','dlq_by_stream'))
        AND NOT EXISTS (SELECT FROM schema_migrations WHERE version_num = '10_ops') THEN
    RAISE EXCEPTION '10_ops guard: pre-existing ops/DLQ objects not managed by migrations';
  END IF;
END
$$;

-- ---------------------------------------------------------------- pollers ([A] registry + [O] minimal columns)
-- worker_id is a TEXT cert-fingerprint/worker identity (cf. 04
-- credential_leases.worker_id, 09 audit_log.worker_id, ARCH
-- CN=worker:{site_id}:{worker_uuid}); it carries no FK, consistent
-- with all existing worker_id columns. Global UNIQUE(worker_id) is
-- owner-approved defense-in-depth [O]; duplicates fail, never reassigned.
-- Redundant UNIQUE(org_id,site_id,id) intentionally omitted: id PK
-- suffices and zero REFERENCES pollers exist in the repository.
CREATE TABLE IF NOT EXISTS pollers (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  worker_id TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  CONSTRAINT pollers_worker_id_uniq UNIQUE (worker_id)
);

-- ---------------------------------------------------------------- dlq_entries ([O] C1 + C2-B)
-- stream has no CHECK per owner decision; application owns literal
-- correctness. reason is always NULL, enforced declaratively.
CREATE TABLE IF NOT EXISTS dlq_entries (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  stream TEXT NOT NULL,
  source_id UUID NOT NULL,
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  reason TEXT,
  payload JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  CONSTRAINT dlq_entries_stream_source_uniq UNIQUE (stream, source_id),
  CONSTRAINT dlq_entries_reason_null CHECK (reason IS NULL)
);

-- ---------------------------------------------------------------- worker_sites ([A] arity + [O] body)
-- Ordinary view backing stage-11 set_tenant allow-list joins.
CREATE OR REPLACE VIEW worker_sites AS
  SELECT worker_id, org_id, site_id FROM pollers;

-- ---------------------------------------------------------------- dlq_by_stream ([O] passthrough, not aggregate)
-- Ordinary row-level triage view; counts remain derivable via GROUP BY.
-- Aggregates stay deferred to stage 12.
CREATE OR REPLACE VIEW dlq_by_stream AS
  SELECT stream, source_id, org_id, site_id, reason, payload, created_at
  FROM dlq_entries;

-- ---------------------------------------------------------------- backfills ([O] scope + allow-lists)
-- All pre-existing notification_outbox rows with status='failed' and all
-- pre-existing poll_jobs rows with status='dlq'. reason=NULL, exact
-- allow-list payloads, idempotent on (stream, source_id). No other
-- statuses or streams.
INSERT INTO dlq_entries (stream, source_id, org_id, site_id, reason, payload)
SELECT 'notification_outbox', id, org_id, site_id, NULL,
  jsonb_build_object(
    'org_id', org_id, 'site_id', site_id, 'outbox_id', id,
    'alert_id', alert_id, 'channel_id', channel_id,
    'transition_seq', transition_seq, 'idempotency_key', idempotency_key,
    'status', status, 'attempts', attempts)
FROM notification_outbox WHERE status = 'failed'
ON CONFLICT (stream, source_id) DO NOTHING;

INSERT INTO dlq_entries (stream, source_id, org_id, site_id, reason, payload)
SELECT 'poll_jobs', job_id, org_id, site_id, NULL,
  jsonb_build_object(
    'org_id', org_id, 'site_id', site_id, 'job_id', job_id,
    'device_id', device_id, 'idempotency_key', idempotency_key,
    'status', status, 'attempts', attempts, 'cycle_at', cycle_at)
FROM poll_jobs WHERE status = 'dlq'
ON CONFLICT (stream, source_id) DO NOTHING;

-- ---------------------------------------------------------------- grants (stages 01-10: RLS deferred to stage 11)
-- Revoke-first least privilege, 04/09 precedent. Owner = migrator.
REVOKE ALL ON pollers FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON pollers TO app_role;
GRANT SELECT ON pollers TO svc_ingest;
REVOKE ALL ON dlq_entries FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT, INSERT ON dlq_entries TO app_role, svc_ingest;
REVOKE ALL ON worker_sites FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT ON worker_sites TO app_role, svc_ingest;
REVOKE ALL ON dlq_by_stream FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT ON dlq_by_stream TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification (fail on unexpected pre-existing defs)
DO $$
DECLARE
  v_count INT;
  v_total INT;
BEGIN
  -- pollers shape: exactly 5 columns.
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = 'pollers';
  IF v_total <> 5 THEN
    RAISE EXCEPTION '10 verification: pollers has % columns (expected 5)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = 'pollers'
    AND column_name IN ('id','org_id','site_id','worker_id','created_at');
  IF v_count <> 5 THEN
    RAISE EXCEPTION '10 verification: pollers has % of 5 expected columns', v_count;
  END IF;
  -- dlq_entries shape: exactly 8 columns.
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = 'dlq_entries';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '10 verification: dlq_entries has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = 'dlq_entries'
    AND column_name IN ('id','stream','source_id','org_id','site_id','reason','payload','created_at');
  IF v_count <> 8 THEN
    RAISE EXCEPTION '10 verification: dlq_entries has % of 8 expected columns', v_count;
  END IF;
  -- Uniqueness: global worker identity + DLQ idempotency.
  IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'pollers_worker_id_uniq' AND relkind = 'i') THEN
    RAISE EXCEPTION '10 verification: pollers_worker_id_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'dlq_entries_stream_source_uniq' AND relkind = 'i') THEN
    RAISE EXCEPTION '10 verification: dlq_entries_stream_source_uniq missing';
  END IF;
  -- Redundant composite deliberately absent.
  IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'pollers_org_site_id_uniq') THEN
    RAISE EXCEPTION '10 verification: redundant pollers_org_site_id_uniq must not exist';
  END IF;
  -- reason NULL enforcement.
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'dlq_entries_reason_null') THEN
    RAISE EXCEPTION '10 verification: dlq_entries_reason_null missing';
  END IF;
  -- Tenant FKs must exist (composite CASCADE per convention).
  IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
                 WHERE t.relname = 'pollers' AND c.contype = 'f') THEN
    RAISE EXCEPTION '10 verification: pollers tenant FK missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
                 WHERE t.relname = 'dlq_entries' AND c.contype = 'f') THEN
    RAISE EXCEPTION '10 verification: dlq_entries tenant FK missing';
  END IF;
  -- Views exist as ordinary views (relkind v), not tables or materialized views.
  IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'worker_sites' AND relkind = 'v') THEN
    RAISE EXCEPTION '10 verification: worker_sites view missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'dlq_by_stream' AND relkind = 'v') THEN
    RAISE EXCEPTION '10 verification: dlq_by_stream view missing';
  END IF;
  -- No triggers on new tables (scope lock).
  SELECT count(*) INTO v_count FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
  WHERE c.relname IN ('pollers','dlq_entries') AND NOT t.tgisinternal;
  IF v_count <> 0 THEN
    RAISE EXCEPTION '10 verification: no triggers allowed on stage 10 tables (found %)', v_count;
  END IF;
  -- Stage 09 two-trigger invariant preserved.
  SELECT count(*) INTO v_count FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
  WHERE c.relname IN ('users','roles','permissions','role_permissions','user_roles','sessions','api_tokens','audit_log')
    AND NOT t.tgisinternal;
  IF v_count <> 2 THEN
    RAISE EXCEPTION '10 verification: stage 09 two-trigger invariant broken (found %)', v_count;
  END IF;
  -- Deferred stages stay absent; no hypertables here; no RLS yet (stage 11 owns it).
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = 'metric_defs') THEN
    RAISE EXCEPTION '10 verification: metric_defs must remain deferred (no placeholder table)';
  END IF;
  IF EXISTS (SELECT FROM pg_proc WHERE proname = 'set_tenant') THEN
    RAISE EXCEPTION '10 verification: set_tenant must remain stage 11';
  END IF;
  IF EXISTS (SELECT FROM pg_policies WHERE schemaname = 'public') THEN
    RAISE EXCEPTION '10 verification: RLS policies must remain stage 11';
  END IF;
  SELECT count(*) INTO v_count FROM timescaledb_information.hypertables
  WHERE hypertable_schema = 'public' AND hypertable_name IN ('pollers','dlq_entries');
  IF v_count <> 0 THEN
    RAISE EXCEPTION '10 verification: 10 tables must NOT be hypertables';
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name IN ('pollers','dlq_entries')
    AND data_type = 'bytea';
  IF v_count <> 0 THEN
    RAISE EXCEPTION '10 verification: 10 tables must hold no secret bytes (% bytea columns)', v_count;
  END IF;
END
$$;
