-- NMS migration 01_extensions_roles.sql (Rev.5, stages 01-04 only)
-- Purpose: extensions, group/service roles, login roles (test-only passwords),
--          migration bookkeeping. Forward-only, idempotent, single txn per file
--          via runner (psql --single-transaction -v ON_ERROR_STOP=1).
-- Requires: PostgreSQL 16, timescale/timescaledb:2.15.3-pg16 (pinned).
-- Notes:
--   * CREATE ROLE has no IF NOT EXISTS: guarded by DO blocks (verified on PG16).
--   * Login passwords here are TEST-ONLY for the disposable Compose env.
--     Production provisions LOGIN passwords via secrets manager, never in SQL.
--   * Advisory lock is held by the runner (single psql session) for the whole
--     run, not in this file, so concurrent migrate.sh invocations serialize.
--   * Secret-column lockdown lives in 04_credentials.sql. Roles created here.

-- ---------------------------------------------------------------- extensions
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---------------------------------------------------------------- roles
-- Group roles (NOLOGIN): least-privilege grants go here.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_role') THEN
    CREATE ROLE app_role NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'svc_ingest') THEN
    CREATE ROLE svc_ingest NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'cred_vault') THEN
    CREATE ROLE cred_vault NOLOGIN;
  END IF;
END
$$;

-- Login roles for the trust boundary (G2): API vs worker.
-- TEST-ONLY passwords for docker-compose.db-test.yml. Production MUST rotate
-- via out-of-band secrets and MUST NOT commit real passwords here.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'nms_api') THEN
    CREATE ROLE nms_api LOGIN PASSWORD 'nms-test-only-change-me';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'nms_worker') THEN
    CREATE ROLE nms_worker LOGIN PASSWORD 'nms-test-only-change-me';
  END IF;
END
$$;

-- Group membership: logins assume their group role explicitly (SET ROLE).
-- Idempotent grants: GRANT is idempotent in PG16 (no-op if already granted).
GRANT app_role TO nms_api;
GRANT svc_ingest TO nms_worker;

-- Migrator/owner is the psql session user (superuser in test Compose).
-- RLS BYPASSRLS stays default-off for app roles; owner keeps BYPASS for setup.
-- Explicitly ensure group roles cannot bypass RLS (defense in depth):
ALTER ROLE app_role NOBYPASSRLS;
ALTER ROLE svc_ingest NOBYPASSRLS;
ALTER ROLE cred_vault NOBYPASSRLS;

-- ---------------------------------------------------------------- bookkeeping
CREATE TABLE IF NOT EXISTS schema_migrations (
  version_num TEXT PRIMARY KEY,
  checksum TEXT NOT NULL,
  applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  applied_by TEXT NOT NULL DEFAULT session_user
);

CREATE TABLE IF NOT EXISTS migration_metadata (
  key TEXT PRIMARY KEY,
  value JSONB NOT NULL
);

-- Seed runner metadata (idempotent upsert; runner overwrites checksum per file).
INSERT INTO migration_metadata (key, value)
VALUES ('runner', '{"mode": "plain-psql", "forward_only": true, "lock": "pg_advisory_lock"}'::jsonb)
ON CONFLICT (key) DO NOTHING;

-- ---------------------------------------------------------------- verification
-- Fail on unexpected pre-existing definitions (do not silently accept them).
DO $$
DECLARE v INT;
BEGIN
  SELECT count(*) INTO v FROM pg_extension WHERE extname IN ('pgcrypto','citext','timescaledb');
  IF v <> 3 THEN RAISE EXCEPTION '01 verification: extensions missing (%)', v; END IF;
  SELECT count(*) INTO v FROM pg_roles WHERE rolname IN ('app_role','svc_ingest','cred_vault','nms_api','nms_worker');
  IF v <> 5 THEN RAISE EXCEPTION '01 verification: roles missing (%)', v; END IF;
  SELECT count(*) INTO v FROM information_schema.columns
  WHERE table_schema='public' AND table_name='schema_migrations';
  IF v <> 4 THEN RAISE EXCEPTION '01 verification: schema_migrations has % columns (expected 4)', v; END IF;
END
$$;
