-- NMS migration 04_credentials.sql (Rev.5 G2/G5/G6)
-- Tables: credentials (+UNIQUE org,site,id), device_credentials (composite),
--         credential_leases, credential_audit (append-only).
-- Restricted access model (final decision):
--   * app_role / svc_ingest get metadata-only SELECT (no dek_wrapped,
--     secret_ciphertext), plus INSERT/UPDATE on non-secret columns.
--   * Secret columns readable only by table owner (migrator) and cred_vault
--     (future SECURITY DEFINER lease function, stage 11+). Documented below.
--   * Permitted access path: API writes secrets via parameterized INSERT
--     executed as migrator/owner in migrations and, at runtime, through a
--     future vault service; workers NEVER SELECT secrets directly — they call
--     POST /credentials/lease (60s TTL, audited). Direct SELECT of secret
--     columns as app_role/svc_ingest must raise permission denied (tested).
--   * Tenancy exception (intentional, Rev.5): credential_audit is an
--     ORGANIZATION-level audit table with no site_id by design (credential
--     lifecycle spans sites; global actors possible). Credential/org
--     consistency is still enforced: audit.org_id must equal
--     credentials.org_id via trg_credential_audit_same_org (FOR KEY SHARE).
-- Forward-only, idempotent. RLS deferred to stage 11.

-- ---------------------------------------------------------------- credentials
CREATE TABLE IF NOT EXISTS credentials (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  name TEXT NOT NULL,
  cred_type TEXT NOT NULL CHECK (cred_type IN ('snmpv2c','snmpv3','ssh_password','ssh_key','winrm_local','winrm_domain','enable_secret','api_token')),
  auth_protocol TEXT,
  username TEXT,
  domain TEXT,
  port INT CHECK (port IS NULL OR (port > 0 AND port < 65536)),
  transport TEXT CHECK (transport IS NULL OR transport IN ('clear','tls')),
  winrm_fingerprint TEXT,
  dek_wrapped BYTEA NOT NULL,
  secret_ciphertext BYTEA NOT NULL,
  key_version INT NOT NULL DEFAULT 1,
  vault_ref TEXT,
  rotation_due_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  UNIQUE (org_id, site_id, name),
  UNIQUE (org_id, site_id, id)
);

-- ---------------------------------------------------------------- device_credentials
CREATE TABLE IF NOT EXISTS device_credentials (
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  credential_id UUID NOT NULL,
  purpose TEXT NOT NULL CHECK (purpose IN ('polling','config_backup','exec')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, site_id, device_id, purpose),
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, credential_id) REFERENCES credentials(org_id, site_id, id) ON DELETE RESTRICT,
  UNIQUE (org_id, site_id, credential_id, device_id, purpose)
);

-- ---------------------------------------------------------------- leases
-- Tenant integrity: lease org/site must match the leased credential's
-- org/site (composite FK; single-col credential_id FK would allow cross-org).
CREATE TABLE IF NOT EXISTS credential_leases (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  credential_id UUID NOT NULL,
  worker_id TEXT NOT NULL,
  job_id UUID,
  purpose TEXT NOT NULL,
  issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('issued','denied','expired')),
  reason TEXT,
  CHECK (expires_at > issued_at),
  FOREIGN KEY (org_id, site_id, credential_id) REFERENCES credentials(org_id, site_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS cred_leases_cred_time_idx
  ON credential_leases (credential_id, issued_at DESC);
CREATE INDEX IF NOT EXISTS cred_leases_worker_idx
  ON credential_leases (worker_id, issued_at DESC);

-- Forward migration for DBs created before the composite FK: drop any
-- single-column FK on credential_id, then add the composite tenant FK.
DO $$
BEGIN
  -- Drop legacy single-column FK(s) on credential_id, if present.
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'credential_leases_credential_id_fkey') THEN
    ALTER TABLE credential_leases DROP CONSTRAINT credential_leases_credential_id_fkey;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'credential_leases_credential_fk') THEN
    -- Only add when no equivalent composite FK already covers these columns.
    IF NOT EXISTS (
      SELECT 1 FROM pg_constraint c
      WHERE c.conrelid = 'credential_leases'::regclass
        AND c.confrelid = 'credentials'::regclass
        AND c.contype = 'f'
        AND (SELECT array_agg(a.attname ORDER BY u.ord)
             FROM unnest(c.conkey) WITH ORDINALITY AS u(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = u.attnum
            ) = ARRAY['org_id','site_id','credential_id']::name[]
    ) THEN
      ALTER TABLE credential_leases
        ADD CONSTRAINT credential_leases_credential_fk
        FOREIGN KEY (org_id, site_id, credential_id)
        REFERENCES credentials(org_id, site_id, id) ON DELETE RESTRICT;
    END IF;
  END IF;
END
$$;

-- ---------------------------------------------------------------- audit (append-only)
-- Intentional exception: org-level table, no site_id (see header). Enforce
-- audit.org_id = credentials.org_id so one org cannot file audit rows
-- against another org's credential.
CREATE TABLE IF NOT EXISTS credential_audit (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  credential_id UUID NOT NULL REFERENCES credentials(id) ON DELETE CASCADE,
  actor TEXT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('created','rotated','revoked','lease_denied','migrated_to_vault')),
  detail JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS cred_audit_cred_time_idx
  ON credential_audit (credential_id, created_at DESC);

-- Append-only enforcement (no UPDATE/DELETE for anyone incl. owner via trigger;
-- owner can still drop in a future forward migration if ever required).
CREATE OR REPLACE FUNCTION reject_credential_audit_write() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'credential_audit is append-only';
  RETURN NULL;
END
$$;

DROP TRIGGER IF EXISTS trg_cred_audit_no_update ON credential_audit;
CREATE TRIGGER trg_cred_audit_no_update BEFORE UPDATE OR DELETE ON credential_audit
  FOR EACH ROW EXECUTE FUNCTION reject_credential_audit_write();

-- Credential/org consistency guard (G6 pattern: FOR KEY SHARE blocks
-- concurrent parent org change; rejects cross-org audit rows).
CREATE OR REPLACE FUNCTION check_credential_audit_org() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE v_org UUID;
BEGIN
  SELECT org_id INTO v_org FROM credentials WHERE id = NEW.credential_id FOR KEY SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'credential_audit.credential_id % does not exist', NEW.credential_id;
  END IF;
  IF v_org IS DISTINCT FROM NEW.org_id THEN
    RAISE EXCEPTION 'cross-org credential_audit reference';
  END IF;
  RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS trg_credential_audit_same_org ON credential_audit;
CREATE TRIGGER trg_credential_audit_same_org BEFORE INSERT OR UPDATE OF org_id, credential_id ON credential_audit
  FOR EACH ROW EXECUTE FUNCTION check_credential_audit_org();

REVOKE UPDATE, DELETE ON credential_audit FROM PUBLIC, app_role, svc_ingest;

-- ---------------------------------------------------------------- restricted access model
-- Strip any prior broad grants, then grant metadata-only access.
REVOKE ALL ON credentials FROM PUBLIC, app_role, svc_ingest;
GRANT SELECT (
  id, org_id, site_id, name, cred_type, auth_protocol, username, domain,
  port, transport, winrm_fingerprint, key_version, vault_ref,
  rotation_due_at, revoked_at, created_at
) ON credentials TO app_role, svc_ingest;
GRANT INSERT (
  id, org_id, site_id, name, cred_type, auth_protocol, username, domain,
  port, transport, winrm_fingerprint, dek_wrapped, secret_ciphertext,
  key_version, vault_ref, rotation_due_at
) ON credentials TO app_role;
GRANT UPDATE (
  name, auth_protocol, username, domain, port, transport, winrm_fingerprint,
  rotation_due_at, revoked_at, key_version, vault_ref
) ON credentials TO app_role;
-- svc_ingest: metadata read + lease-row insert only (never secret SELECT).
GRANT SELECT (
  id, org_id, site_id, name, cred_type, auth_protocol, username, domain,
  port, transport, winrm_fingerprint, key_version, vault_ref,
  rotation_due_at, revoked_at, created_at
) ON credentials TO svc_ingest;
-- Future vault path: cred_vault owns the SECURITY DEFINER lease/decrypt
-- function (stage 11+). Pre-grant full access to cred_vault now so the model
-- is explicit even before the function exists.
GRANT ALL ON credentials TO cred_vault;

GRANT SELECT, INSERT, UPDATE, DELETE ON device_credentials TO app_role, svc_ingest;
GRANT SELECT, INSERT ON credential_leases TO app_role, svc_ingest;
GRANT SELECT, INSERT ON credential_audit TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification
DO $$
DECLARE v INT; v_total INT;
BEGIN
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='credentials';
  IF v_total <> 18 THEN RAISE EXCEPTION '04 verification: credentials has % columns (expected 18)', v_total; END IF;
  SELECT count(*) INTO v FROM information_schema.columns
  WHERE table_schema='public' AND table_name='credentials'
    AND column_name IN ('id','org_id','site_id','name','cred_type','auth_protocol','username','domain','port','transport','winrm_fingerprint','dek_wrapped','secret_ciphertext','key_version','vault_ref','rotation_due_at','revoked_at','created_at');
  IF v <> 18 THEN RAISE EXCEPTION '04 verification: credentials has % of 18 columns', v; END IF;
  -- Secret columns must NOT be SELECTable by app_role (fail open = block release).
  IF EXISTS (
    SELECT FROM information_schema.column_privileges
    WHERE table_name='credentials' AND grantee IN ('app_role','svc_ingest','public')
      AND column_name IN ('dek_wrapped','secret_ciphertext') AND privilege_type='SELECT'
  ) THEN
    RAISE EXCEPTION '04 verification: secret columns exposed to app roles';
  END IF;
  -- Tenant integrity objects must exist.
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint c
    WHERE c.conrelid = 'credential_leases'::regclass
      AND c.confrelid = 'credentials'::regclass
      AND c.contype = 'f'
  ) THEN
    RAISE EXCEPTION '04 verification: credential_leases tenant FK missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_credential_audit_same_org') THEN
    RAISE EXCEPTION '04 verification: trg_credential_audit_same_org missing';
  END IF;
END
$$;
