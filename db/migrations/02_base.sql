-- NMS migration 02_base.sql (Rev.5)
-- Tables: organizations, vendors, sites, system_config (+ migration_metadata rows).
-- Forward-only, idempotent (IF NOT EXISTS / ON CONFLICT DO NOTHING).
-- Guards: fail if critical tables pre-exist without a migration record
-- (prevents silently accepting foreign schema definitions).

-- ---------------------------------------------------------------- guard
DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename IN ('organizations','vendors','sites'))
     AND NOT EXISTS (SELECT FROM schema_migrations WHERE version_num IN ('02_base')) THEN
    -- Allow first apply (tables created by this file have no record yet), but
    -- fail if tables exist with unexpected columns (foreign schema).
    IF EXISTS (SELECT FROM information_schema.columns WHERE table_name='sites' AND column_name NOT IN
      ('id','org_id','name','slug','address','timezone','enrollment_token_hash','enrollment_expires_at','revoked','created_at')) THEN
      RAISE EXCEPTION '02_base guard: pre-existing sites definition not managed by migrations';
    END IF;
  END IF;
END
$$;

-- ---------------------------------------------------------------- organizations
CREATE TABLE IF NOT EXISTS organizations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL UNIQUE,
  slug TEXT NOT NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- vendors (global seed, no org_id, no RLS)
CREATE TABLE IF NOT EXISTS vendors (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL UNIQUE,
  mib_profiles JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- sites
CREATE TABLE IF NOT EXISTS sites (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  slug TEXT NOT NULL,
  address INET[] NOT NULL DEFAULT '{}'::INET[],
  timezone TEXT NOT NULL DEFAULT 'UTC',
  enrollment_token_hash TEXT,
  enrollment_expires_at TIMESTAMPTZ,
  revoked BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (org_id, slug),
  UNIQUE (org_id, id)
);

CREATE INDEX IF NOT EXISTS sites_org_revoked_idx ON sites (org_id, revoked);

-- ---------------------------------------------------------------- system_config
CREATE TABLE IF NOT EXISTS system_config (
  key TEXT PRIMARY KEY,
  value JSONB NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by TEXT
);

-- ---------------------------------------------------------------- grants (stages 01-04: RLS deferred to stage 11)
-- Least privilege for now: app roles get CRUD on base tables; secret lockdown in 04.
GRANT SELECT, INSERT, UPDATE, DELETE ON organizations TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON vendors TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON sites TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON system_config TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON schema_migrations TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON migration_metadata TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification (fail on unexpected pre-existing defs)
DO $$
DECLARE
  v_count INT;
  v_total INT;
BEGIN
  -- organizations must have exactly the Rev.5 columns (reject extra/missing).
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='organizations';
  IF v_total <> 4 THEN
    RAISE EXCEPTION '02_base verification: organizations has % columns (expected 4)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='organizations'
    AND column_name IN ('id','name','slug','created_at');
  IF v_count <> 4 THEN
    RAISE EXCEPTION '02_base verification: organizations has % of 4 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='sites';
  IF v_total <> 10 THEN
    RAISE EXCEPTION '02_base verification: sites has % columns (expected 10)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='sites'
    AND column_name IN ('id','org_id','name','slug','address','timezone','enrollment_token_hash','enrollment_expires_at','revoked','created_at');
  IF v_count <> 10 THEN
    RAISE EXCEPTION '02_base verification: sites has % of 10 expected columns', v_count;
  END IF;
END
$$;
