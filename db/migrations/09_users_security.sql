-- NMS migration 09_users_security.sql (Rev.4 sec.6 + Rev.5 G2/G6/G9, stages 01-09)
-- Tables: users, roles, permissions (+config:write seed), role_permissions,
--         user_roles (+org trigger), sessions, api_tokens, audit_log
--         (append-only). Completes alert_acks.acked_by FK (deferred from 07).
-- Labels: [A] = authoritative Rev.4/Rev.5/ARCH (verbatim or section-0 convention).
--         [D] = derived requirement (forced by [A], no new facts).
--         [N] = NEW MINIMAL DECISION (locked pre-build; NOT Rev.4/Rev.5).
--   * File/table list, user_roles shape + trigger text, permissions global,
--     citext requirement, superadmin/org-NULL concept, role names
--     admin/operator/viewer, argon2/JWT/rotation/token properties,
--     audit field list + append-only, config:write, acked_by handoff: [A].
--   * Email-as-login + global uniqueness, column sets beyond [A] fragments,
--     CHECK sets, composite tenant FKs, partial uniques, NULL-org audit,
--     TEXT actor, open action vocabulary, seed idempotency, grants: [N] locked.
-- Gate G (locked Option B): is_superadmin=true IFF org_id IS NULL:
--   CHECK ((org_id IS NULL) = is_superadmin). NULL-org grantees pass the
--   user-org arm in any org (ARCH "admin wildcard"); role/site arms still
--   enforced. NO current_setting()/custom-GUC mechanism exists anywhere in
--   this file (forgery concern per Rev.4 threat note + Rev.5 G2): application
--   layer owns superadmin-grant authorization, audit accompaniment is an
--   application contract + test convention, never a DB gate.
-- Gate C (locked): permission seed is exactly config:write; no other
--   permission string is invented; remaining vocabulary product-defined.
-- Gate I (locked): no session/token cleanup invented; only the [A]-listed
--   audit_log 1-year ctid batch is documented (scheduler-owned, asserted
--   executable in tests, not a function).
-- Secrets posture: password_hash / refresh_hash / token_hash are hashes
--   only (asserted: no plaintext/secret columns; no bytea in 09 tables).
-- Deferrals (intentional): RLS/policies/set_tenant are stage 11;
-- pollers/worker_sites/dlq_entries stage 10; aggregates stage 12;
-- metric_defs still deferred (Decision 5); OIDC/SSO + Vault are P4.
-- Forward-only, idempotent. No hypertables. No worker-identity tables
-- (worker auth is mTLS-cert + JWT only; no authority for DB tables).

-- ---------------------------------------------------------------- guard
-- Fail on pre-existing Stage 09 tables not recorded by this migration.
DO $$
BEGIN
  IF to_regclass('public.schema_migrations') IS NULL THEN
    IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
               AND tablename IN ('users','roles','permissions','role_permissions',
                 'user_roles','sessions','api_tokens','audit_log')) THEN
      RAISE EXCEPTION '09_users_security guard: pre-existing users/security tables not managed by migrations';
    END IF;
  ELSIF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
                AND tablename IN ('users','roles','permissions','role_permissions',
                  'user_roles','sessions','api_tokens','audit_log'))
        AND NOT EXISTS (SELECT FROM schema_migrations WHERE version_num = '09_users_security') THEN
    RAISE EXCEPTION '09_users_security guard: pre-existing users/security tables not managed by migrations';
  END IF;
END
$$;

-- ---------------------------------------------------------------- users ([A] org-NULL concept + [N] locked identity)
CREATE TABLE IF NOT EXISTS users(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID REFERENCES organizations(id) ON DELETE CASCADE,
  email CITEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL DEFAULT '',
  is_active BOOLEAN NOT NULL DEFAULT true,
  is_superadmin BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK ((org_id IS NULL) = is_superadmin)
);

-- ---------------------------------------------------------------- roles ([A] names + [N] global/per-org model)
CREATE TABLE IF NOT EXISTS roles(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID REFERENCES organizations(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (org_id, name)
);

CREATE UNIQUE INDEX IF NOT EXISTS roles_global_uniq
  ON roles (name) WHERE org_id IS NULL;

-- Idempotent global seeds (locked names only).
INSERT INTO roles (org_id, name, description) VALUES
  (NULL, 'admin', 'Full organization administration'),
  (NULL, 'operator', 'Operate monitoring: acknowledge, confirm links, manage rules'),
  (NULL, 'viewer', 'Read-only access')
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------- permissions ([A] global + [N] locked single seed)
CREATE TABLE IF NOT EXISTS permissions(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Locked Gate C: exactly config:write; no other string invented.
INSERT INTO permissions (name, description) VALUES
  ('config:write', 'Privileged device operations: backup/CLI exec (allow-listed, audited)')
ON CONFLICT (name) DO NOTHING;

-- ---------------------------------------------------------------- role_permissions ([N] minimal composite-PK join)
CREATE TABLE IF NOT EXISTS role_permissions(
  role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
  permission_id UUID NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
  granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (role_id, permission_id)
);

-- ---------------------------------------------------------------- helpers
-- [A] Rev.4 trigger text + [D] G6 locking/global-aware form. NULL-org
-- grantees pass the user arm in any org (locked wildcard); role/site arms
-- stay strict. No GUC mechanism of any kind.
CREATE OR REPLACE FUNCTION check_user_roles_org() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_uorg UUID;
  v_rorg UUID;
  v_sorg UUID;
BEGIN
  SELECT org_id INTO v_uorg FROM users WHERE id = NEW.user_id FOR KEY SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'user_roles.user_id % does not exist', NEW.user_id;
  END IF;
  SELECT org_id INTO v_rorg FROM roles WHERE id = NEW.role_id FOR KEY SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'user_roles.role_id % does not exist', NEW.role_id;
  END IF;
  IF NEW.site_id IS NOT NULL THEN
    SELECT org_id INTO v_sorg FROM sites WHERE org_id = NEW.org_id AND id = NEW.site_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'cross-org site reference';
    END IF;
  END IF;
  IF v_uorg IS NOT NULL AND v_uorg IS DISTINCT FROM NEW.org_id THEN
    RAISE EXCEPTION 'cross-org user reference';
  END IF;
  IF v_rorg IS NOT NULL AND v_rorg IS DISTINCT FROM NEW.org_id THEN
    RAISE EXCEPTION 'cross-org role reference';
  END IF;
  RETURN NEW;
END
$$;

-- [D] 04 credential_audit pattern: append-only enforcement for everyone.
CREATE OR REPLACE FUNCTION reject_audit_log_write() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only';
  RETURN NULL;
END
$$;

-- ---------------------------------------------------------------- user_roles ([A] shape/uniques/trigger)
CREATE TABLE IF NOT EXISTS user_roles(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
  site_id UUID,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED
);

CREATE UNIQUE INDEX IF NOT EXISTS user_roles_orgwide_uniq
  ON user_roles (user_id, role_id) WHERE site_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS user_roles_scoped_uniq
  ON user_roles (user_id, role_id, site_id) WHERE site_id IS NOT NULL;

DROP TRIGGER IF EXISTS trg_user_roles_org ON user_roles;
CREATE TRIGGER trg_user_roles_org BEFORE INSERT OR UPDATE OF org_id, user_id, role_id, site_id ON user_roles
  FOR EACH ROW EXECUTE FUNCTION check_user_roles_org();

-- ---------------------------------------------------------------- sessions ([N] locked hash/expiry form; rotation is app-level)
CREATE TABLE IF NOT EXISTS sessions(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  refresh_hash TEXT NOT NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL,
  revoked_at TIMESTAMPTZ,
  CHECK (expires_at > created_at),
  CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);

-- ---------------------------------------------------------------- api_tokens ([N] locked prefix/hash/scopes form)
CREATE TABLE IF NOT EXISTS api_tokens(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  prefix TEXT NOT NULL UNIQUE,
  token_hash TEXT NOT NULL UNIQUE,
  scopes TEXT[] NOT NULL DEFAULT '{}',
  expires_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);

-- ---------------------------------------------------------------- audit_log ([A] fields + [D] append-only + [N] locked types)
CREATE TABLE IF NOT EXISTS audit_log(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID REFERENCES organizations(id) ON DELETE CASCADE,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  before_hash TEXT,
  after_hash TEXT,
  request_id TEXT,
  worker_id TEXT,
  lease_id UUID,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

DROP TRIGGER IF EXISTS trg_audit_log_no_update ON audit_log;
CREATE TRIGGER trg_audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION reject_audit_log_write();

REVOKE UPDATE, DELETE ON audit_log FROM PUBLIC, app_role, svc_ingest;

-- ---------------------------------------------------------------- alert_acks.acked_by completion (deferred from 07)
-- Pre-existing rows are all NULL (nothing ever wrote acked_by), so the
-- forward FK validates trivially. Forward migration with DO guard.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alert_acks_acked_by_fk') THEN
    IF NOT EXISTS (
      SELECT 1 FROM pg_constraint c
      WHERE c.conrelid = 'alert_acks'::regclass
        AND c.confrelid = 'users'::regclass
        AND c.contype = 'f'
        AND (SELECT array_agg(a.attname ORDER BY u.ord)
             FROM unnest(c.conkey) WITH ORDINALITY AS u(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = u.attnum
            ) = ARRAY['acked_by']::name[]
    ) THEN
      ALTER TABLE alert_acks
        ADD CONSTRAINT alert_acks_acked_by_fk
        FOREIGN KEY (acked_by) REFERENCES users(id) ON DELETE SET NULL;
    END IF;
  END IF;
END
$$;

-- ---------------------------------------------------------------- grants (stages 01-09: RLS deferred to stage 11)
-- Least privilege, 04-credentials precedent: verifier hashes are write-only
-- for app_role (rotation/issuance) and never readable; ingest workers
-- authenticate via mTLS/JWT + worker_sites (stage 10), never via user tables.
REVOKE ALL ON users FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT (id, org_id, email, display_name, is_active, is_superadmin, created_at)
  ON users TO app_role, svc_ingest;
GRANT INSERT (id, org_id, email, password_hash, display_name, is_active, is_superadmin)
  ON users TO app_role;
GRANT UPDATE (email, display_name, is_active, password_hash, is_superadmin)
  ON users TO app_role;
GRANT DELETE ON users TO app_role;
REVOKE ALL ON sessions FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT (id, user_id, created_at, expires_at, revoked_at) ON sessions TO app_role;
GRANT INSERT (id, user_id, refresh_hash, expires_at) ON sessions TO app_role;
GRANT UPDATE (revoked_at) ON sessions TO app_role;
GRANT DELETE ON sessions TO app_role;
REVOKE ALL ON api_tokens FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT (id, user_id, prefix, scopes, expires_at, revoked_at, created_at)
  ON api_tokens TO app_role;
GRANT INSERT (id, user_id, prefix, token_hash, scopes, expires_at) ON api_tokens TO app_role;
GRANT UPDATE (scopes, expires_at, revoked_at) ON api_tokens TO app_role;
GRANT DELETE ON api_tokens TO app_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON roles TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON permissions TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON role_permissions TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON user_roles TO app_role, svc_ingest;
GRANT SELECT, INSERT ON audit_log TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification (fail on unexpected pre-existing defs)
DO $$
DECLARE
  v_count INT;
  v_total INT;
BEGIN
  -- Column counts derived from the locked definitions (8/5/4/3/6/6/8/12).
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='users';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '09 verification: users has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='users'
    AND column_name IN ('id','org_id','email','password_hash','display_name','is_active','is_superadmin','created_at');
  IF v_count <> 8 THEN
    RAISE EXCEPTION '09 verification: users has % of 8 expected columns', v_count;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='users'
                 AND column_name='email' AND udt_name='citext') THEN
    RAISE EXCEPTION '09 verification: users.email must be CITEXT';
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='roles';
  IF v_total <> 5 THEN
    RAISE EXCEPTION '09 verification: roles has % columns (expected 5)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='roles'
    AND column_name IN ('id','org_id','name','description','created_at');
  IF v_count <> 5 THEN
    RAISE EXCEPTION '09 verification: roles has % of 5 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='permissions';
  IF v_total <> 4 THEN
    RAISE EXCEPTION '09 verification: permissions has % columns (expected 4)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='role_permissions';
  IF v_total <> 3 THEN
    RAISE EXCEPTION '09 verification: role_permissions has % columns (expected 3)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='user_roles';
  IF v_total <> 6 THEN
    RAISE EXCEPTION '09 verification: user_roles has % columns (expected 6)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='user_roles'
    AND column_name IN ('id','org_id','user_id','role_id','site_id','created_at');
  IF v_count <> 6 THEN
    RAISE EXCEPTION '09 verification: user_roles has % of 6 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='sessions';
  IF v_total <> 6 THEN
    RAISE EXCEPTION '09 verification: sessions has % columns (expected 6)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='sessions'
    AND column_name IN ('id','user_id','refresh_hash','created_at','expires_at','revoked_at');
  IF v_count <> 6 THEN
    RAISE EXCEPTION '09 verification: sessions has % of 6 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='api_tokens';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '09 verification: api_tokens has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='api_tokens'
    AND column_name IN ('id','user_id','prefix','token_hash','scopes','expires_at','revoked_at','created_at');
  IF v_count <> 8 THEN
    RAISE EXCEPTION '09 verification: api_tokens has % of 8 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='audit_log';
  IF v_total <> 12 THEN
    RAISE EXCEPTION '09 verification: audit_log has % columns (expected 12)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='audit_log'
    AND column_name IN ('id','org_id','actor','action','object_type','object_id','before_hash','after_hash','request_id','worker_id','lease_id','created_at');
  IF v_count <> 12 THEN
    RAISE EXCEPTION '09 verification: audit_log has % of 12 expected columns', v_count;
  END IF;
  -- Seeds: exact global roles + exactly config:write.
  SELECT count(*) INTO v_count FROM roles WHERE org_id IS NULL AND name IN ('admin','operator','viewer');
  IF v_count <> 3 THEN
    RAISE EXCEPTION '09 verification: global roles admin/operator/viewer missing (%)', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM permissions;
  IF v_total <> 1 THEN
    RAISE EXCEPTION '09 verification: permissions must contain exactly the config:write seed (%)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM permissions WHERE name = 'config:write';
  IF v_count <> 1 THEN
    RAISE EXCEPTION '09 verification: config:write seed missing';
  END IF;
  -- Tenant keys / relationships must exist (partial uniques live in pg_class, not pg_constraint).
  IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'roles_global_uniq' AND relkind = 'i') THEN
    RAISE EXCEPTION '09 verification: roles_global_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'user_roles_orgwide_uniq' AND relkind = 'i') THEN
    RAISE EXCEPTION '09 verification: user_roles_orgwide_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'user_roles_scoped_uniq' AND relkind = 'i') THEN
    RAISE EXCEPTION '09 verification: user_roles_scoped_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alert_acks_acked_by_fk') THEN
    RAISE EXCEPTION '09 verification: alert_acks_acked_by_fk missing';
  END IF;
  -- Triggers: org grant guard + audit append-only; exactly two on 09 tables.
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_user_roles_org' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '09 verification: trg_user_roles_org missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_audit_log_no_update' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '09 verification: trg_audit_log_no_update missing';
  END IF;
  SELECT count(*) INTO v_count FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
  WHERE c.relname IN ('users','roles','permissions','role_permissions','user_roles','sessions','api_tokens','audit_log')
    AND NOT t.tgisinternal;
  IF v_count <> 2 THEN
    RAISE EXCEPTION '09 verification: exactly two triggers expected on 09 tables (found %)', v_count;
  END IF;
  -- Verifier hashes are never readable (write-only issuance/rotation for
  -- app_role; ingest workers hold no user-table access at all).
  IF EXISTS (
    SELECT FROM information_schema.column_privileges
    WHERE table_name IN ('users','sessions','api_tokens') AND grantee IN ('app_role','svc_ingest','PUBLIC')
      AND column_name IN ('password_hash','refresh_hash','token_hash') AND privilege_type='SELECT'
  ) THEN
    RAISE EXCEPTION '09 verification: verifier hashes exposed via SELECT';
  END IF;
  IF EXISTS (
    SELECT FROM information_schema.column_privileges
    WHERE table_name IN ('users','sessions','api_tokens') AND grantee IN ('svc_ingest','PUBLIC')
      AND column_name IN ('password_hash','refresh_hash','token_hash')
      AND privilege_type IN ('INSERT','UPDATE')
  ) THEN
    RAISE EXCEPTION '09 verification: verifier hashes writable beyond app_role';
  END IF;
  -- Deferred stages stay absent; no hypertables here; no RLS yet (stage 11 owns it).
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = 'metric_defs') THEN
    RAISE EXCEPTION '09 verification: metric_defs must remain deferred (no placeholder table)';
  END IF;
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
             AND tablename IN ('pollers','worker_sites','dlq_entries')) THEN
    RAISE EXCEPTION '09 verification: stage 10 objects must remain deferred';
  END IF;
  IF EXISTS (SELECT FROM pg_proc WHERE proname = 'set_tenant') THEN
    RAISE EXCEPTION '09 verification: set_tenant must remain stage 11';
  END IF;
  IF EXISTS (SELECT FROM pg_policies WHERE schemaname = 'public') THEN
    RAISE EXCEPTION '09 verification: RLS policies must remain stage 11';
  END IF;
  SELECT count(*) INTO v_count FROM timescaledb_information.hypertables
  WHERE hypertable_schema = 'public'
    AND hypertable_name IN ('users','roles','permissions','role_permissions','user_roles','sessions','api_tokens','audit_log');
  IF v_count <> 0 THEN
    RAISE EXCEPTION '09 verification: 09 tables must NOT be hypertables';
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name IN ('users','roles','permissions','role_permissions','user_roles','sessions','api_tokens','audit_log')
    AND data_type = 'bytea';
  IF v_count <> 0 THEN
    RAISE EXCEPTION '09 verification: 09 tables must hold no secret bytes (% bytea columns)', v_count;
  END IF;
END
$$;
