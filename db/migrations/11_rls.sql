-- NMS migration 11_rls.sql (Stage 11)
-- Purpose: tenant isolation — RLS + Model B HMAC context, auth hardening,
--          least-privilege grants, and chunk-ACL enforcement.
-- Forward-only. Runner wraps each file in a single transaction
-- (psql --single-transaction -v ON_ERROR_STOP=1). Re-runnable via guards.
--
-- Ratified register (see docs/STAGE_11_DECISION_RECORD.md):
--   * Schemas/owners: app_tenant/app_auth/app_crypto; app_tenant_owner/
--     app_auth_owner/app_crypto_owner (NOLOGIN, NOBYPASSRLS); nms_auth.
--   * Context GUCs: app.tenant.{key_id,org_id,site_id,time_window,pid,signature};
--     set_tenant() validates session_user shape, live 5-minute window,
--     pg_backend_pid(), active key + HMAC-SHA256 over the canonical bytes from
--     the vendored test integration (94-byte vector, 0x1f separators incl.
--     trailing, NULL site = empty). Clear-first on every failure: fail-closed.
--   * Policy names: {table}_{cmd}_{app|worker}. Role-explicit policies.
--   * app_role keeps CRUD (except sites/global catalogs); svc_ingest loses
--     DELETE everywhere, and INSERT/UPDATE on management tables; global
--     catalogs are SELECT-only for both tenant roles; user_roles worker gets
--     site-scoped SELECT without NULL-site visibility (N2); alert_rules,
--     notification_channels, maintenance_windows worker reads may include
--     NULL-site (org-wide) rows but writes are site-bound (N1).
--   * audit_log: SELECT/INSERT require non-NULL validated context + org match;
--     INSERT additionally requires actor = session_user. ENABLE + FORCE RLS;
--     NULL-org rows are reachable only by superuser/BYPASSRLS. Actor records
--     the DB login, not the human operator (accepted trade-off).
--   * Auth: users/sessions/api_tokens ENABLE + FORCE RLS; context-free
--     USING(true) SELECT exclusively for app_auth_owner; nms_auth gets EXECUTE
--     only on the three lookups; six write functions are defined but withheld
--     (no EXECUTE for any role), activation deferred.
--   * notification_outbox_recover() remains revoked/unactivated (Stage 12).
--
-- PLATFORM AMENDMENT (pinned timescale/timescaledb:2.15.3-pg16, verified
-- empirically in the isolated environment):
--   1. ENABLE ROW LEVEL SECURITY is rejected on compression-enabled
--      hypertables ("operation not supported on hypertables that have
--      compression enabled"). Therefore 11 (a) decompresses any existing
--      chunks, (b) disables timescaledb.compress, (c) removes compression
--      policies on metric_if/metric_host/metric_sensor/metric_icmp/log_raw
--      before enabling RLS. This supersedes the compression configuration
--      from 06 (owner-approved trade-off, recorded in the decision record).
--   2. Row policies on hypertables are NOT propagated to chunks and chunks
--      inherit/copy hypertable grants, so direct chunk access bypasses RLS.
--      Mitigation: a synchronous AFTER INSERT statement trigger on each
--      hypertable revokes tenant/PUBLIC ACL entries from every chunk of that
--      hypertable in the same transaction that created it, plus a sweep at
--      migration time. Event triggers do not fire for internal chunk creation
--      (verified), so statement triggers are used.
--   3. Schema-USAGE revocation on _timescaledb_internal is NOT viable (breaks
--      normal parent queries; verified). Per-chunk REVOKE is the only
--      supported isolation surface on this version.

-- ================================================================ 0. roles
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_tenant_owner') THEN
    CREATE ROLE app_tenant_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_auth_owner') THEN
    CREATE ROLE app_auth_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_crypto_owner') THEN
    CREATE ROLE app_crypto_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'nms_auth') THEN
    CREATE ROLE nms_auth NOLOGIN;
  END IF;
END
$$;

ALTER ROLE app_tenant_owner NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE app_auth_owner   NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE app_crypto_owner NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE nms_auth         NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;

-- ================================================================ 1. schemas
CREATE SCHEMA IF NOT EXISTS app_tenant;
CREATE SCHEMA IF NOT EXISTS app_auth;
CREATE SCHEMA IF NOT EXISTS app_crypto;

ALTER SCHEMA app_tenant OWNER TO app_tenant_owner;
ALTER SCHEMA app_auth   OWNER TO app_auth_owner;
ALTER SCHEMA app_crypto OWNER TO app_crypto_owner;

REVOKE ALL ON SCHEMA app_tenant FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON SCHEMA app_auth   FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON SCHEMA app_crypto FROM PUBLIC, app_role, svc_ingest, nms_auth;
GRANT USAGE ON SCHEMA app_tenant TO app_role, svc_ingest;
GRANT USAGE ON SCHEMA app_auth   TO nms_auth;
-- validate_context()/set_tenant() (owned by app_tenant_owner) read
-- app_crypto.signing_keys; the owner needs USAGE on the schema.
GRANT USAGE ON SCHEMA app_crypto TO app_tenant_owner;

-- ==================================================== 2. app_crypto.signing_keys
-- Raw 32-byte HMAC secrets. Test provisioning happens only in the disposable
-- Stage 11 test DB via the harness; no key material in migration SQL.
CREATE TABLE IF NOT EXISTS app_crypto.signing_keys (
  key_id      TEXT PRIMARY KEY,
  org_id      UUID NOT NULL REFERENCES public.organizations(id) ON DELETE CASCADE,
  secret      BYTEA NOT NULL CHECK (octet_length(secret) = 32),
  status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
  valid_from  TIMESTAMPTZ NOT NULL DEFAULT now(),
  valid_until TIMESTAMPTZ,
  revoked_at  TIMESTAMPTZ,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (valid_until IS NULL OR valid_until > valid_from),
  CHECK ((status = 'revoked') = (revoked_at IS NOT NULL))
);

ALTER TABLE app_crypto.signing_keys OWNER TO app_crypto_owner;
REVOKE ALL ON app_crypto.signing_keys FROM PUBLIC, app_role, svc_ingest, nms_auth;
GRANT SELECT (key_id, org_id, secret, status, valid_from, valid_until)
  ON app_crypto.signing_keys TO app_tenant_owner;

-- ============================================== 3. context functions (app_tenant)
-- Canonical byte layout (UTF-8, 94 bytes for the static test vector):
--   key_id 0x1f org_id 0x1f site_id 0x1f time_window 0x1f pid 0x1f reserved 0x1f
-- UUIDs use their canonical lowercase text; NULL site = empty field.
-- Canonical text for the HMAC. Deliberately NOT STRICT: a NULL site_id (the
-- api shape) must still produce the canonical text with an empty site
-- segment. STRICT would return NULL for that input and a NULL comparison
-- would silently skip signature verification (fail-open).
CREATE OR REPLACE FUNCTION app_tenant.build_canonical(
  p_key_id      TEXT,
  p_org_id      UUID,
  p_site_id     UUID,
  p_time_window INTEGER,
  p_pid         INTEGER
) RETURNS TEXT
LANGUAGE sql IMMUTABLE
AS $$
  SELECT p_key_id || E'\x1f'
      || p_org_id::text || E'\x1f'
      || COALESCE(p_site_id::text, '') || E'\x1f'
      || p_time_window::text || E'\x1f'
      || p_pid::text || E'\x1f'
      || '' || E'\x1f'
$$;

-- Re-validates on every call (no caching of the verdict). SECURITY DEFINER
-- because signing_keys has no tenant-role grants; hardened search_path.
CREATE OR REPLACE FUNCTION app_tenant.validate_context() RETURNS BOOLEAN
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_key_id  TEXT;
  v_org     UUID;
  v_site    UUID;
  v_window  INTEGER;
  v_pid     INTEGER;
  v_sig     TEXT;
  v_secret  BYTEA;
  v_key_org UUID;
  v_now     TIMESTAMPTZ := clock_timestamp();
BEGIN
  v_key_id := nullif(current_setting('app.tenant.key_id', true), '');
  IF v_key_id IS NULL THEN RETURN false; END IF;

  BEGIN
    v_org := nullif(current_setting('app.tenant.org_id', true), '')::uuid;
  EXCEPTION WHEN others THEN RETURN false; END;
  IF v_org IS NULL THEN RETURN false; END IF;

  BEGIN
    v_site := nullif(current_setting('app.tenant.site_id', true), '')::uuid;
  EXCEPTION WHEN others THEN RETURN false; END;

  BEGIN
    v_window := nullif(current_setting('app.tenant.time_window', true), '')::integer;
  EXCEPTION WHEN others THEN RETURN false; END;
  IF v_window IS NULL THEN RETURN false; END IF;

  BEGIN
    v_pid := nullif(current_setting('app.tenant.pid', true), '')::integer;
  EXCEPTION WHEN others THEN RETURN false; END;
  IF v_pid IS NULL OR v_pid <> pg_backend_pid() THEN RETURN false; END IF;

  v_sig := nullif(current_setting('app.tenant.signature', true), '');
  IF v_sig IS NULL OR v_sig !~ '^[0-9a-f]{64}$' THEN RETURN false; END IF;

  IF v_window <> floor(extract(epoch FROM v_now) / 300)::integer THEN
    RETURN false;
  END IF;

  IF session_user = 'nms_api' THEN
    IF v_site IS NOT NULL THEN RETURN false; END IF;
  ELSIF session_user = 'nms_worker' THEN
    IF v_site IS NULL THEN RETURN false; END IF;
  ELSE
    RETURN false;
  END IF;

  SELECT sk.secret, sk.org_id INTO v_secret, v_key_org
  FROM app_crypto.signing_keys sk
  WHERE sk.key_id = v_key_id
    AND sk.status = 'active'
    AND sk.valid_from <= v_now
    AND (sk.valid_until IS NULL OR v_now < sk.valid_until);

  IF NOT FOUND OR v_key_org IS DISTINCT FROM v_org THEN RETURN false; END IF;

  IF encode(public.hmac(pg_catalog.convert_to(
           app_tenant.build_canonical(v_key_id, v_org, v_site, v_window, v_pid),
           'UTF8'), v_secret, 'sha256'), 'hex') IS DISTINCT FROM lower(v_sig) THEN
    RETURN false;
  END IF;

  RETURN true;
END
$$;

CREATE OR REPLACE FUNCTION app_tenant.current_org_id() RETURNS UUID
LANGUAGE sql STABLE
AS $$
  SELECT CASE
    WHEN app_tenant.validate_context()
    THEN nullif(current_setting('app.tenant.org_id', true), '')::uuid
  END
$$;

CREATE OR REPLACE FUNCTION app_tenant.current_site_id() RETURNS UUID
LANGUAGE sql STABLE
AS $$
  SELECT CASE
    WHEN app_tenant.validate_context()
    THEN nullif(current_setting('app.tenant.site_id', true), '')::uuid
  END
$$;

-- Clear-first: all six GUCs are wiped before any validation; on success they
-- are set transaction-locally. Returns false (never raises) on any failure.
CREATE OR REPLACE FUNCTION app_tenant.set_tenant(
  p_key_id      TEXT,
  p_org_id      UUID,
  p_site_id     UUID,
  p_time_window INTEGER,
  p_signature   TEXT
) RETURNS BOOLEAN
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_now     TIMESTAMPTZ := clock_timestamp();
  v_window  INTEGER := floor(extract(epoch FROM v_now) / 300)::integer;
  v_secret  BYTEA;
  v_key_org UUID;
BEGIN
  PERFORM set_config('app.tenant.key_id', '', true);
  PERFORM set_config('app.tenant.org_id', '', true);
  PERFORM set_config('app.tenant.site_id', '', true);
  PERFORM set_config('app.tenant.time_window', '', true);
  PERFORM set_config('app.tenant.pid', '', true);
  PERFORM set_config('app.tenant.signature', '', true);

  IF p_key_id IS NULL OR p_org_id IS NULL OR p_time_window IS NULL
     OR p_signature IS NULL THEN
    RETURN false;
  END IF;

  IF session_user = 'nms_api' THEN
    IF p_site_id IS NOT NULL THEN RETURN false; END IF;
  ELSIF session_user = 'nms_worker' THEN
    IF p_site_id IS NULL THEN RETURN false; END IF;
  ELSE
    RETURN false;
  END IF;

  IF p_time_window <> v_window THEN RETURN false; END IF;
  IF p_signature !~* '^[0-9a-f]{64}$' THEN RETURN false; END IF;

  SELECT sk.secret, sk.org_id INTO v_secret, v_key_org
  FROM app_crypto.signing_keys sk
  WHERE sk.key_id = p_key_id
    AND sk.status = 'active'
    AND sk.valid_from <= v_now
    AND (sk.valid_until IS NULL OR v_now < sk.valid_until);

  IF NOT FOUND OR v_key_org IS DISTINCT FROM p_org_id THEN RETURN false; END IF;

  IF encode(public.hmac(pg_catalog.convert_to(
           app_tenant.build_canonical(p_key_id, p_org_id, p_site_id,
                                      p_time_window, pg_backend_pid()),
           'UTF8'), v_secret, 'sha256'), 'hex') IS DISTINCT FROM lower(p_signature) THEN
    RETURN false;
  END IF;

  PERFORM set_config('app.tenant.key_id', p_key_id, true);
  PERFORM set_config('app.tenant.org_id', p_org_id::text, true);
  PERFORM set_config('app.tenant.site_id', COALESCE(p_site_id::text, ''), true);
  PERFORM set_config('app.tenant.time_window', p_time_window::text, true);
  PERFORM set_config('app.tenant.pid', pg_backend_pid()::text, true);
  PERFORM set_config('app.tenant.signature', lower(p_signature), true);
  RETURN true;
END
$$;

ALTER FUNCTION app_tenant.build_canonical(TEXT, UUID, UUID, INTEGER, INTEGER)
  OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.validate_context() OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.current_org_id() OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.current_site_id() OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.set_tenant(TEXT, UUID, UUID, INTEGER, TEXT)
  OWNER TO app_tenant_owner;

REVOKE ALL ON FUNCTION app_tenant.build_canonical(TEXT, UUID, UUID, INTEGER, INTEGER)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_tenant.validate_context() FROM PUBLIC;
REVOKE ALL ON FUNCTION app_tenant.current_org_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION app_tenant.current_site_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION app_tenant.set_tenant(TEXT, UUID, UUID, INTEGER, TEXT)
  FROM PUBLIC;

GRANT EXECUTE ON FUNCTION app_tenant.validate_context() TO app_role, svc_ingest;
GRANT EXECUTE ON FUNCTION app_tenant.current_org_id() TO app_role, svc_ingest;
GRANT EXECUTE ON FUNCTION app_tenant.current_site_id() TO app_role, svc_ingest;
GRANT EXECUTE ON FUNCTION app_tenant.set_tenant(TEXT, UUID, UUID, INTEGER, TEXT)
  TO app_role, svc_ingest;

-- ==================================================== 4. authentication functions
-- Three lookups are the only auth surface for nms_auth. Lookup results expose
-- restricted columns; stored secret material (hashes) is never returned.
CREATE OR REPLACE FUNCTION app_auth.lookup_identity(p_email public.citext)
RETURNS TABLE (
  id UUID, org_id UUID, email public.citext,
  display_name TEXT, is_active BOOLEAN, is_superadmin BOOLEAN
)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT u.id, u.org_id, u.email, u.display_name, u.is_active, u.is_superadmin
  FROM public.users u
  WHERE u.email = p_email
$$;

CREATE OR REPLACE FUNCTION app_auth.lookup_session(p_refresh_hash TEXT)
RETURNS TABLE (
  id UUID, user_id UUID, org_id UUID,
  expires_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ
)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT s.id, s.user_id, u.org_id, s.expires_at, s.revoked_at
  FROM public.sessions s
  JOIN public.users u ON u.id = s.user_id
  WHERE s.refresh_hash = p_refresh_hash
$$;

CREATE OR REPLACE FUNCTION app_auth.lookup_api_token(p_token_hash TEXT)
RETURNS TABLE (
  id UUID, user_id UUID, org_id UUID,
  scopes TEXT[], expires_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ
)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT t.id, t.user_id, u.org_id, t.scopes, t.expires_at, t.revoked_at
  FROM public.api_tokens t
  JOIN public.users u ON u.id = t.user_id
  WHERE t.token_hash = p_token_hash
$$;

-- Six write functions: defined for forward-compatible activation, withheld
-- from every role (no EXECUTE). Activation is a later ratified stage and must
-- add the corresponding owner write policies.
CREATE OR REPLACE FUNCTION app_auth.create_user(
  p_org_id UUID, p_email public.citext, p_password_hash TEXT,
  p_display_name TEXT, p_is_superadmin BOOLEAN DEFAULT false
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE v_id UUID;
BEGIN
  IF p_is_superadmin THEN
    RAISE EXCEPTION 'superadmin creation is not permitted through this function';
  END IF;
  INSERT INTO public.users (org_id, email, password_hash, display_name, is_superadmin)
  VALUES (p_org_id, p_email, p_password_hash, COALESCE(p_display_name, ''), false)
  RETURNING id INTO v_id;
  RETURN v_id;
END
$$;

CREATE OR REPLACE FUNCTION app_auth.update_user(
  p_user_id UUID, p_email public.citext,
  p_display_name TEXT, p_is_active BOOLEAN
) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  UPDATE public.users
     SET email = COALESCE(p_email, email),
         display_name = COALESCE(p_display_name, display_name),
         is_active = COALESCE(p_is_active, is_active)
   WHERE id = p_user_id AND is_superadmin = false;
  RETURN FOUND;
END
$$;

CREATE OR REPLACE FUNCTION app_auth.create_session(
  p_user_id UUID, p_refresh_hash TEXT, p_expires_at TIMESTAMPTZ
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE v_id UUID;
BEGIN
  INSERT INTO public.sessions (user_id, refresh_hash, expires_at)
  VALUES (p_user_id, p_refresh_hash, p_expires_at)
  RETURNING id INTO v_id;
  RETURN v_id;
END
$$;

CREATE OR REPLACE FUNCTION app_auth.revoke_session(p_session_id UUID)
RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  UPDATE public.sessions SET revoked_at = now()
   WHERE id = p_session_id AND revoked_at IS NULL;
  RETURN FOUND;
END
$$;

CREATE OR REPLACE FUNCTION app_auth.create_api_token(
  p_user_id UUID, p_prefix TEXT, p_token_hash TEXT,
  p_scopes TEXT[], p_expires_at TIMESTAMPTZ
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE v_id UUID;
BEGIN
  INSERT INTO public.api_tokens (user_id, prefix, token_hash, scopes, expires_at)
  VALUES (p_user_id, p_prefix, p_token_hash, COALESCE(p_scopes, '{}'), p_expires_at)
  RETURNING id INTO v_id;
  RETURN v_id;
END
$$;

CREATE OR REPLACE FUNCTION app_auth.revoke_api_token(p_token_id UUID)
RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  UPDATE public.api_tokens SET revoked_at = now()
   WHERE id = p_token_id AND revoked_at IS NULL;
  RETURN FOUND;
END
$$;

ALTER FUNCTION app_auth.lookup_identity(public.citext) OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.lookup_session(TEXT) OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.lookup_api_token(TEXT) OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.create_user(UUID, public.citext, TEXT, TEXT, BOOLEAN)
  OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.update_user(UUID, public.citext, TEXT, BOOLEAN)
  OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.create_session(UUID, TEXT, TIMESTAMPTZ)
  OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.revoke_session(UUID) OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.create_api_token(UUID, TEXT, TEXT, TEXT[], TIMESTAMPTZ)
  OWNER TO app_auth_owner;
ALTER FUNCTION app_auth.revoke_api_token(UUID) OWNER TO app_auth_owner;

REVOKE ALL ON FUNCTION app_auth.lookup_identity(public.citext)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.lookup_session(TEXT)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.lookup_api_token(TEXT)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.create_user(UUID, public.citext, TEXT, TEXT, BOOLEAN)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.update_user(UUID, public.citext, TEXT, BOOLEAN)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.create_session(UUID, TEXT, TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.revoke_session(UUID)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.create_api_token(UUID, TEXT, TEXT, TEXT[], TIMESTAMPTZ)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_auth.revoke_api_token(UUID)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;

GRANT EXECUTE ON FUNCTION app_auth.lookup_identity(public.citext) TO nms_auth;
GRANT EXECUTE ON FUNCTION app_auth.lookup_session(TEXT) TO nms_auth;
GRANT EXECUTE ON FUNCTION app_auth.lookup_api_token(TEXT) TO nms_auth;

-- ==================================================== 5. object ownership transfer
DO $$
DECLARE
  t TEXT;
  a_tenant_tables TEXT[] := ARRAY[
    'organizations','sites','vendors','system_config',
    'monitoring_profiles','device_models','devices','interfaces',
    'interface_ifindex_history','discovery_history','device_configs',
    'credentials','device_credentials','credential_leases','credential_audit',
    'poll_schedules','poll_jobs','poll_results','ingest_idempotency',
    'log_ingest_keys',
    'metric_if','metric_host','metric_sensor','metric_icmp','log_raw',
    'events','alert_rules','alerts','alert_events','alert_transitions',
    'alert_acks','notification_channels','notification_outbox',
    'maintenance_windows',
    'discovery_runs','discovered_hosts','topology_links','link_history',
    'arp_snapshots','mac_snapshots','discovery_failures',
    'roles','permissions','role_permissions','user_roles','audit_log',
    'pollers','dlq_entries'];
  a_auth_tables TEXT[] := ARRAY['users','sessions','api_tokens'];
BEGIN
  FOREACH t IN ARRAY a_tenant_tables LOOP
    EXECUTE format('ALTER TABLE public.%I OWNER TO app_tenant_owner', t);
  END LOOP;
  FOREACH t IN ARRAY a_auth_tables LOOP
    EXECUTE format('ALTER TABLE public.%I OWNER TO app_auth_owner', t);
  END LOOP;
  ALTER VIEW public.worker_sites OWNER TO app_tenant_owner;
  ALTER VIEW public.dlq_by_stream OWNER TO app_tenant_owner;
END
$$;

-- ================================== 6. hypertables: compression -> RLS (amendment)
DO $$
DECLARE
  t TEXT;
  ch REGCLASS;
  a_hypertables TEXT[] := ARRAY[
    'metric_if','metric_host','metric_sensor','metric_icmp','log_raw'];
BEGIN
  -- (a) decompress any existing chunks before touching the compression flag
  FOREACH t IN ARRAY a_hypertables LOOP
    FOR ch IN SELECT show_chunks(t::regclass) LOOP
      PERFORM decompress_chunk(ch, true);
    END LOOP;
  END LOOP;
  -- (b) disable compression configuration and (c) drop compression policies
  FOREACH t IN ARRAY a_hypertables LOOP
    EXECUTE format('ALTER TABLE public.%I SET (timescaledb.compress = false)', t);
    PERFORM remove_compression_policy(t::regclass, if_exists => true);
  END LOOP;
END
$$;

-- ==================================================== 7. RLS + policies
DO $$
DECLARE
  t TEXT;
  v_org   CONSTANT TEXT := '(SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id())';
  v_site  CONSTANT TEXT := '(SELECT app_tenant.current_org_id()) IS NOT NULL AND (SELECT app_tenant.current_site_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()) AND site_id = (SELECT app_tenant.current_site_id())';
  v_mread  CONSTANT TEXT := '(SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()) AND (site_id IS NULL OR site_id = (SELECT app_tenant.current_site_id()))';
  v_mwrite CONSTANT TEXT := '(SELECT app_tenant.current_org_id()) IS NOT NULL AND (SELECT app_tenant.current_site_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()) AND site_id = (SELECT app_tenant.current_site_id())';
  a_strict TEXT[] := ARRAY[
    'metric_if','metric_host','metric_sensor','metric_icmp','log_raw',
    'devices','interfaces','interface_ifindex_history','discovery_history',
    'device_configs','credentials','device_credentials','credential_leases',
    'poll_schedules','poll_jobs','poll_results','ingest_idempotency',
    'events','alerts','alert_transitions','alert_acks','notification_outbox',
    'discovery_runs','discovered_hosts','topology_links','link_history',
    'arp_snapshots','mac_snapshots','discovery_failures',
    'pollers','dlq_entries'];
  a_mixed  TEXT[] := ARRAY['alert_rules','notification_channels','maintenance_windows'];
BEGIN
  FOREACH t IN ARRAY a_strict LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);

    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_select_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO app_role USING (%s)', t||'_select_app', t, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_insert_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR INSERT TO app_role WITH CHECK (%s)', t||'_insert_app', t, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_update_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR UPDATE TO app_role USING (%s) WITH CHECK (%s)', t||'_update_app', t, v_org, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_delete_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR DELETE TO app_role USING (%s)', t||'_delete_app', t, v_org);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_select_worker') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO svc_ingest USING (%s)', t||'_select_worker', t, v_site);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_insert_worker') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR INSERT TO svc_ingest WITH CHECK (%s)', t||'_insert_worker', t, v_site);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_update_worker') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR UPDATE TO svc_ingest USING (%s) WITH CHECK (%s)', t||'_update_worker', t, v_site, v_site);
    END IF;
  END LOOP;

  -- N1: NULL-site (org-wide) rows are worker-readable; writes are site-bound.
  FOREACH t IN ARRAY a_mixed LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);

    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_select_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO app_role USING (%s)', t||'_select_app', t, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_insert_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR INSERT TO app_role WITH CHECK (%s)', t||'_insert_app', t, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_update_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR UPDATE TO app_role USING (%s) WITH CHECK (%s)', t||'_update_app', t, v_org, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_delete_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR DELETE TO app_role USING (%s)', t||'_delete_app', t, v_org);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_select_worker') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO svc_ingest USING (%s)', t||'_select_worker', t, v_mread);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_insert_worker') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR INSERT TO svc_ingest WITH CHECK (%s)', t||'_insert_worker', t, v_mwrite);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_update_worker') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR UPDATE TO svc_ingest USING (%s) WITH CHECK (%s)', t||'_update_worker', t, v_mwrite, v_mwrite);
    END IF;
  END LOOP;
END
$$;

-- device_models: org rows + global NULL-org reads; tenant writes org rows only.
ALTER TABLE public.device_models ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='device_models' AND policyname='device_models_select_app') THEN
    CREATE POLICY device_models_select_app ON public.device_models FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND (org_id IS NULL OR org_id = (SELECT app_tenant.current_org_id())));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='device_models' AND policyname='device_models_insert_app') THEN
    CREATE POLICY device_models_insert_app ON public.device_models FOR INSERT TO app_role
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='device_models' AND policyname='device_models_update_app') THEN
    CREATE POLICY device_models_update_app ON public.device_models FOR UPDATE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()))
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='device_models' AND policyname='device_models_delete_app') THEN
    CREATE POLICY device_models_delete_app ON public.device_models FOR DELETE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='device_models' AND policyname='device_models_select_worker') THEN
    CREATE POLICY device_models_select_worker ON public.device_models FOR SELECT TO svc_ingest
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND (org_id IS NULL OR org_id = (SELECT app_tenant.current_org_id())));
  END IF;
END
$$;

-- user_roles (N2): worker sees only site-bound rows; no NULL-site visibility.
ALTER TABLE public.user_roles ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='user_roles' AND policyname='user_roles_select_app') THEN
    CREATE POLICY user_roles_select_app ON public.user_roles FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='user_roles' AND policyname='user_roles_insert_app') THEN
    CREATE POLICY user_roles_insert_app ON public.user_roles FOR INSERT TO app_role
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='user_roles' AND policyname='user_roles_update_app') THEN
    CREATE POLICY user_roles_update_app ON public.user_roles FOR UPDATE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()))
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='user_roles' AND policyname='user_roles_delete_app') THEN
    CREATE POLICY user_roles_delete_app ON public.user_roles FOR DELETE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='user_roles' AND policyname='user_roles_select_worker') THEN
    CREATE POLICY user_roles_select_worker ON public.user_roles FOR SELECT TO svc_ingest
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND (SELECT app_tenant.current_site_id()) IS NOT NULL
             AND org_id = (SELECT app_tenant.current_org_id())
             AND site_id = (SELECT app_tenant.current_site_id()));
  END IF;
END
$$;

-- Org-only tables (no site column).
DO $$
DECLARE
  t TEXT;
  v_org CONSTANT TEXT := '(SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id())';
  a_orgonly TEXT[] := ARRAY['monitoring_profiles','credential_audit'];
BEGIN
  FOREACH t IN ARRAY a_orgonly LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_select_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO app_role USING (%s)', t||'_select_app', t, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_insert_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR INSERT TO app_role WITH CHECK (%s)', t||'_insert_app', t, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_update_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR UPDATE TO app_role USING (%s) WITH CHECK (%s)', t||'_update_app', t, v_org, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_delete_app') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR DELETE TO app_role USING (%s)', t||'_delete_app', t, v_org);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_select_worker') THEN
      EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO svc_ingest USING (%s)', t||'_select_worker', t, v_org);
    END IF;
    IF t = 'credential_audit' THEN
      IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=t||'_insert_worker') THEN
        EXECUTE format('CREATE POLICY %I ON public.%I FOR INSERT TO svc_ingest WITH CHECK (%s)', t||'_insert_worker', t, v_org);
      END IF;
    END IF;
  END LOOP;
END
$$;

-- organizations (id-scoped), sites (SELECT-only).
ALTER TABLE public.organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sites ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='organizations' AND policyname='organizations_select_app') THEN
    CREATE POLICY organizations_select_app ON public.organizations FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='organizations' AND policyname='organizations_insert_app') THEN
    CREATE POLICY organizations_insert_app ON public.organizations FOR INSERT TO app_role
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='organizations' AND policyname='organizations_update_app') THEN
    CREATE POLICY organizations_update_app ON public.organizations FOR UPDATE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND id = (SELECT app_tenant.current_org_id()))
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='organizations' AND policyname='organizations_delete_app') THEN
    CREATE POLICY organizations_delete_app ON public.organizations FOR DELETE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='organizations' AND policyname='organizations_select_worker') THEN
    CREATE POLICY organizations_select_worker ON public.organizations FOR SELECT TO svc_ingest
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND id = (SELECT app_tenant.current_org_id()));
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='sites' AND policyname='sites_select_app') THEN
    CREATE POLICY sites_select_app ON public.sites FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='sites' AND policyname='sites_select_worker') THEN
    CREATE POLICY sites_select_worker ON public.sites FOR SELECT TO svc_ingest
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND (SELECT app_tenant.current_site_id()) IS NOT NULL
             AND org_id = (SELECT app_tenant.current_org_id())
             AND id = (SELECT app_tenant.current_site_id()));
  END IF;
END
$$;

-- Auth tables: ENABLE + FORCE; context-free SELECT only for app_auth_owner;
-- tenant access is org-scoped through users.
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users FORCE ROW LEVEL SECURITY;
ALTER TABLE public.sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sessions FORCE ROW LEVEL SECURITY;
ALTER TABLE public.api_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.api_tokens FORCE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='users' AND policyname='users_select_auth_owner') THEN
    CREATE POLICY users_select_auth_owner ON public.users FOR SELECT TO app_auth_owner USING (true);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='users' AND policyname='users_select_app') THEN
    CREATE POLICY users_select_app ON public.users FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='users' AND policyname='users_insert_app') THEN
    CREATE POLICY users_insert_app ON public.users FOR INSERT TO app_role
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='users' AND policyname='users_update_app') THEN
    CREATE POLICY users_update_app ON public.users FOR UPDATE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()))
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='users' AND policyname='users_delete_app') THEN
    CREATE POLICY users_delete_app ON public.users FOR DELETE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='sessions' AND policyname='sessions_select_auth_owner') THEN
    CREATE POLICY sessions_select_auth_owner ON public.sessions FOR SELECT TO app_auth_owner USING (true);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='sessions' AND policyname='sessions_select_app') THEN
    CREATE POLICY sessions_select_app ON public.sessions FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = sessions.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='sessions' AND policyname='sessions_insert_app') THEN
    CREATE POLICY sessions_insert_app ON public.sessions FOR INSERT TO app_role
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = sessions.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='sessions' AND policyname='sessions_update_app') THEN
    CREATE POLICY sessions_update_app ON public.sessions FOR UPDATE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = sessions.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())))
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = sessions.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='sessions' AND policyname='sessions_delete_app') THEN
    CREATE POLICY sessions_delete_app ON public.sessions FOR DELETE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = sessions.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='api_tokens' AND policyname='api_tokens_select_auth_owner') THEN
    CREATE POLICY api_tokens_select_auth_owner ON public.api_tokens FOR SELECT TO app_auth_owner USING (true);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='api_tokens' AND policyname='api_tokens_select_app') THEN
    CREATE POLICY api_tokens_select_app ON public.api_tokens FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = api_tokens.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='api_tokens' AND policyname='api_tokens_insert_app') THEN
    CREATE POLICY api_tokens_insert_app ON public.api_tokens FOR INSERT TO app_role
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = api_tokens.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='api_tokens' AND policyname='api_tokens_update_app') THEN
    CREATE POLICY api_tokens_update_app ON public.api_tokens FOR UPDATE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = api_tokens.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())))
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = api_tokens.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='api_tokens' AND policyname='api_tokens_delete_app') THEN
    CREATE POLICY api_tokens_delete_app ON public.api_tokens FOR DELETE TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL
             AND EXISTS (SELECT 1 FROM public.users u
                         WHERE u.id = api_tokens.user_id
                           AND u.org_id = (SELECT app_tenant.current_org_id())));
  END IF;
END
$$;

-- audit_log (P4 corrected): non-NULL context + org match for select/insert;
-- inserts must carry actor = session_user. ENABLE + FORCE so even the table
-- owner is subject to policies; NULL-org rows are reachable only by
-- superuser/BYPASSRLS sessions.
ALTER TABLE public.audit_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.audit_log FORCE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='audit_log' AND policyname='audit_log_select_app') THEN
    CREATE POLICY audit_log_select_app ON public.audit_log FOR SELECT TO app_role
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='audit_log' AND policyname='audit_log_insert_app') THEN
    CREATE POLICY audit_log_insert_app ON public.audit_log FOR INSERT TO app_role
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL
                  AND org_id = (SELECT app_tenant.current_org_id())
                  AND actor = session_user);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='audit_log' AND policyname='audit_log_select_worker') THEN
    CREATE POLICY audit_log_select_worker ON public.audit_log FOR SELECT TO svc_ingest
      USING ((SELECT app_tenant.current_org_id()) IS NOT NULL AND org_id = (SELECT app_tenant.current_org_id()));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='audit_log' AND policyname='audit_log_insert_worker') THEN
    CREATE POLICY audit_log_insert_worker ON public.audit_log FOR INSERT TO svc_ingest
      WITH CHECK ((SELECT app_tenant.current_org_id()) IS NOT NULL
                  AND org_id = (SELECT app_tenant.current_org_id())
                  AND actor = session_user);
  END IF;
END
$$;

-- ==================================================== 8. grants / revokes
-- Worker: no DELETE anywhere; no INSERT/UPDATE on management tables.
REVOKE DELETE ON ALL TABLES IN SCHEMA public FROM svc_ingest;
REVOKE INSERT, UPDATE ON
  organizations, sites, monitoring_profiles, device_models, devices,
  interfaces, device_credentials, poll_schedules, alert_rules,
  notification_channels, maintenance_windows, user_roles
  FROM svc_ingest;

-- Global/unscoped catalogs: SELECT-only for tenant roles (supersedes 09).
REVOKE INSERT, UPDATE, DELETE ON
  vendors, system_config, roles, permissions, role_permissions
  FROM app_role, svc_ingest;

-- sites: SELECT-only for tenant roles (DML withheld).
REVOKE INSERT, UPDATE, DELETE ON sites FROM app_role, svc_ingest;

-- log_ingest_keys: registry is append/update-only for tenant roles.
REVOKE DELETE ON log_ingest_keys FROM app_role, svc_ingest;

-- Migration bookkeeping: migrator-only.
REVOKE ALL ON schema_migrations, migration_metadata
  FROM PUBLIC, app_role, svc_ingest, nms_auth;

-- Auth tables: only app_role column grants exist (09); nms_auth is
-- function-only; svc_ingest/PUBLIC stay locked out.
REVOKE ALL ON users, sessions, api_tokens
  FROM PUBLIC, svc_ingest, nms_auth;

-- B1: outbox recovery stays unactivated.
REVOKE EXECUTE ON FUNCTION public.notification_outbox_recover()
  FROM PUBLIC, app_role, svc_ingest;

REVOKE ALL ON public.worker_sites, public.dlq_by_stream
  FROM PUBLIC;
GRANT SELECT ON public.worker_sites, public.dlq_by_stream
  TO app_role, svc_ingest;
ALTER VIEW public.worker_sites SET (security_invoker = true);
ALTER VIEW public.dlq_by_stream SET (security_invoker = true);

-- ==================================================== 9. chunk ACL enforcement
CREATE OR REPLACE FUNCTION app_tenant.enforce_chunk_acls(p_hypertable REGCLASS)
RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  r RECORD;
  v_count INTEGER := 0;
BEGIN
  FOR r IN
    SELECT ch AS chunk_oid, c.relacl
    FROM public.show_chunks(p_hypertable) AS ch
    JOIN pg_class c ON c.oid = ch::oid
    WHERE c.relacl IS NOT NULL
      AND EXISTS (
        SELECT 1 FROM aclexplode(c.relacl) a
        WHERE a.grantee = 0
           OR a.grantee IN (SELECT oid FROM pg_roles
                            WHERE rolname IN ('app_role', 'svc_ingest'))
      )
  LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC, app_role, svc_ingest',
                   r.chunk_oid::regclass);
    v_count := v_count + 1;
  END LOOP;
  RETURN v_count;
END
$$;

CREATE OR REPLACE FUNCTION app_tenant.enforce_chunk_acls_trigger()
RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  PERFORM app_tenant.enforce_chunk_acls(TG_RELID::regclass);
  RETURN NULL;
END
$$;

ALTER FUNCTION app_tenant.enforce_chunk_acls(REGCLASS) OWNER TO app_tenant_owner;
ALTER FUNCTION app_tenant.enforce_chunk_acls_trigger() OWNER TO app_tenant_owner;
REVOKE ALL ON FUNCTION app_tenant.enforce_chunk_acls(REGCLASS)
  FROM PUBLIC, app_role, svc_ingest, nms_auth;
REVOKE ALL ON FUNCTION app_tenant.enforce_chunk_acls_trigger()
  FROM PUBLIC, app_role, svc_ingest, nms_auth;

DO $$
DECLARE
  t TEXT;
  a_hypertables TEXT[] := ARRAY[
    'metric_if','metric_host','metric_sensor','metric_icmp','log_raw'];
BEGIN
  FOREACH t IN ARRAY a_hypertables LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);

    IF NOT EXISTS (SELECT 1 FROM pg_trigger
                   WHERE tgname = format('trg_%s_chunk_acl', t)) THEN
      EXECUTE format(
        'CREATE TRIGGER %I AFTER INSERT ON public.%I FOR EACH STATEMENT '
        'EXECUTE FUNCTION app_tenant.enforce_chunk_acls_trigger()',
        format('trg_%s_chunk_acl', t), t);
    END IF;

    PERFORM app_tenant.enforce_chunk_acls(t::regclass);
  END LOOP;
END
$$;

-- ==================================================== 10. verification
DO $$
DECLARE
  v INT;
  v_expected INT;
  t TEXT;
  a_strict TEXT[] := ARRAY[
    'metric_if','metric_host','metric_sensor','metric_icmp','log_raw',
    'devices','interfaces','interface_ifindex_history','discovery_history',
    'device_configs','credentials','device_credentials','credential_leases',
    'poll_schedules','poll_jobs','poll_results','ingest_idempotency',
    'events','alerts','alert_transitions','alert_acks','notification_outbox',
    'discovery_runs','discovered_hosts','topology_links','link_history',
    'arp_snapshots','mac_snapshots','discovery_failures',
    'pollers','dlq_entries'];
  a_hypertables TEXT[] := ARRAY[
    'metric_if','metric_host','metric_sensor','metric_icmp','log_raw'];
BEGIN
  -- owners exist with safe attributes
  SELECT count(*) INTO v FROM pg_roles
  WHERE rolname IN ('app_tenant_owner','app_auth_owner','app_crypto_owner','nms_auth')
    AND NOT rolbypassrls AND NOT rolsuper AND NOT rolcanlogin;
  IF v <> 4 THEN RAISE EXCEPTION '11 verification: owner roles wrong (%)', v; END IF;

  -- schemas owned correctly
  SELECT count(*) INTO v FROM pg_namespace
  WHERE (nspname='app_tenant' AND nspowner=(SELECT oid FROM pg_roles WHERE rolname='app_tenant_owner'))
     OR (nspname='app_auth'   AND nspowner=(SELECT oid FROM pg_roles WHERE rolname='app_auth_owner'))
     OR (nspname='app_crypto' AND nspowner=(SELECT oid FROM pg_roles WHERE rolname='app_crypto_owner'));
  IF v <> 3 THEN RAISE EXCEPTION '11 verification: schemas/owners wrong (%)', v; END IF;

  -- signing key material not exposed to tenant roles
  IF EXISTS (
    SELECT FROM information_schema.column_privileges
    WHERE table_schema='app_crypto' AND table_name='signing_keys'
      AND column_name='secret' AND privilege_type='SELECT'
      AND grantee IN ('PUBLIC','app_role','svc_ingest','nms_auth')) THEN
    RAISE EXCEPTION '11 verification: signing key secret exposed';
  END IF;

  -- compression disabled + policies removed on the five hypertables
  SELECT count(*) INTO v FROM timescaledb_information.hypertables
  WHERE hypertable_name = ANY (a_hypertables) AND compression_enabled = false;
  IF v <> 5 THEN RAISE EXCEPTION '11 verification: compression still enabled (%)', v; END IF;
  SELECT count(*) INTO v FROM timescaledb_information.jobs
  WHERE proc_name = 'policy_compression' AND hypertable_name = ANY (a_hypertables);
  IF v <> 0 THEN RAISE EXCEPTION '11 verification: compression policies remain (%)', v; END IF;

  -- every strict table has RLS enabled
  SELECT count(*) INTO v FROM pg_class c
  JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE n.nspname='public' AND c.relname = ANY (a_strict) AND c.relrowsecurity;
  IF v <> array_length(a_strict, 1) THEN
    RAISE EXCEPTION '11 verification: strict RLS enabled on % of %',
      v, array_length(a_strict, 1);
  END IF;

  -- auth tables + audit_log forced
  SELECT count(*) INTO v FROM pg_class c
  JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE n.nspname='public' AND c.relname IN ('users','sessions','api_tokens','audit_log')
    AND c.relrowsecurity AND c.relforcerowsecurity;
  IF v <> 4 THEN RAISE EXCEPTION '11 verification: forced RLS (users/sessions/api_tokens/audit_log) (%)', v; END IF;

  -- chunk enforcement triggers present
  SELECT count(*) INTO v FROM pg_trigger
  WHERE NOT tgisinternal AND tgname LIKE 'trg_%_chunk_acl';
  IF v <> 5 THEN RAISE EXCEPTION '11 verification: chunk ACL triggers (%)', v; END IF;

  -- six write functions uncallable; three lookups only for nms_auth
  SELECT count(*) INTO v FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
  WHERE n.nspname='app_auth' AND p.proname IN (
    'create_user','update_user','create_session','revoke_session',
    'create_api_token','revoke_api_token')
    AND (has_function_privilege('app_role', p.oid, 'EXECUTE')
      OR has_function_privilege('svc_ingest', p.oid, 'EXECUTE')
      OR has_function_privilege('nms_auth', p.oid, 'EXECUTE')
      OR EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
                 WHERE a.grantee = 0 AND a.privilege_type='EXECUTE'));
  IF v <> 0 THEN RAISE EXCEPTION '11 verification: write functions callable (%)', v; END IF;

  SELECT count(*) INTO v FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
  WHERE n.nspname='app_auth' AND p.proname IN (
    'lookup_identity','lookup_session','lookup_api_token')
    AND has_function_privilege('nms_auth', p.oid, 'EXECUTE')
    AND NOT has_function_privilege('app_role', p.oid, 'EXECUTE')
    AND NOT has_function_privilege('svc_ingest', p.oid, 'EXECUTE');
  IF v <> 3 THEN RAISE EXCEPTION '11 verification: lookups wrong (%)', v; END IF;

  -- bookkeeping + global catalogs locked down
  IF has_table_privilege('app_role','schema_migrations','SELECT')
     OR has_table_privilege('svc_ingest','schema_migrations','SELECT')
     OR has_table_privilege('app_role','migration_metadata','SELECT')
     OR has_table_privilege('svc_ingest','migration_metadata','SELECT') THEN
    RAISE EXCEPTION '11 verification: bookkeeping readable by tenant roles';
  END IF;

  SELECT count(*) INTO v FROM (VALUES
      ('app_role','vendors'),('svc_ingest','vendors'),
      ('app_role','system_config'),('svc_ingest','system_config'),
      ('app_role','roles'),('svc_ingest','roles'),
      ('app_role','permissions'),('svc_ingest','permissions'),
      ('app_role','role_permissions'),('svc_ingest','role_permissions'))
      AS x(r, tbl)
  WHERE has_table_privilege(x.r, 'public.'||x.tbl, 'INSERT')
     OR has_table_privilege(x.r, 'public.'||x.tbl, 'UPDATE')
     OR has_table_privilege(x.r, 'public.'||x.tbl, 'DELETE');
  IF v <> 0 THEN RAISE EXCEPTION '11 verification: global catalogs writable (%)', v; END IF;

  -- security definer functions hardened
  SELECT count(*) INTO v FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
  WHERE n.nspname IN ('app_tenant','app_auth') AND p.prosecdef
    AND NOT EXISTS (SELECT 1 FROM unnest(p.proconfig) c WHERE c LIKE 'search_path=%');
  IF v <> 0 THEN
    RAISE EXCEPTION '11 verification: definer functions missing search_path (%)', v;
  END IF;

  -- views run as invoker
  SELECT count(*) INTO v FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE n.nspname='public' AND c.relname IN ('worker_sites','dlq_by_stream')
    AND COALESCE(c.reloptions, '{}') @> ARRAY['security_invoker=true'];
  IF v <> 2 THEN RAISE EXCEPTION '11 verification: views not security_invoker (%)', v; END IF;

  -- fail-closed spot check: context helpers exist and are callable by tenants
  SELECT count(*) INTO v FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
  WHERE n.nspname='app_tenant'
    AND p.proname IN ('set_tenant','current_org_id','current_site_id','validate_context')
    AND has_function_privilege('app_role', p.oid, 'EXECUTE')
    AND has_function_privilege('svc_ingest', p.oid, 'EXECUTE');
  IF v <> 4 THEN RAISE EXCEPTION '11 verification: context helpers (%)', v; END IF;

  -- canonical text must be produced for the NULL-site (api) shape; a NULL or
  -- wrong canonical would make the HMAC comparison vacuous (fail-open)
  IF app_tenant.build_canonical('k', '00000000-0000-0000-0000-000000000000', NULL, 1, 2)
     IS DISTINCT FROM ('k' || chr(31) || '00000000-0000-0000-0000-000000000000'
                       || chr(31) || '' || chr(31) || '1' || chr(31) || '2'
                       || chr(31) || '' || chr(31)) THEN
    RAISE EXCEPTION '11 verification: canonical text for NULL site is invalid';
  END IF;

  -- definer-function prerequisites: owner schema usage required by the
  -- context functions (app_crypto) and the lookups' base tables (public)
  IF NOT has_schema_privilege('app_tenant_owner', 'app_crypto', 'USAGE') THEN
    RAISE EXCEPTION '11 verification: app_tenant_owner lacks app_crypto USAGE';
  END IF;
  IF NOT has_schema_privilege('app_auth_owner', 'public', 'USAGE') THEN
    RAISE EXCEPTION '11 verification: app_auth_owner lacks public USAGE';
  END IF;
END
$$;
