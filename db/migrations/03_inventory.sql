-- NMS migration 03_inventory.sql (Rev.5, devices-only updated_at scope)
-- Tables: monitoring_profiles, device_models (+global partial uniq), devices,
--         interfaces (mac TEXT, standard validation, NULL allowed),
--         interface_ifindex_history, discovery_history (run FK deferred),
--         device_configs, trigger functions + triggers.
-- Forward-only, idempotent. RLS deferred to stage 11.
-- Decisions applied:
--   * interfaces.mac = TEXT NULL, standard MAC only, no virtual: prefix.
--   * updated_at trigger on devices ONLY (Rev.5 names devices; other tables
--     have no updated_at column — not invented here).
--   * discovery_history.discovery_run_id is UUID NULL without FK (discovery_runs
--     arrives in stage 08). Documented, not silently invented.

-- ---------------------------------------------------------------- helpers
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END
$$;

-- Same-org guard for devices.model_id / monitoring_profile_id.
-- Allows global models (device_models.org_id IS NULL), rejects other-org rows.
-- Uses FOR KEY SHARE to block concurrent parent delete (TOCTOU fix per Rev.5 G6).
CREATE OR REPLACE FUNCTION check_devices_same_org() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_org UUID;
BEGIN
  IF NEW.model_id IS NOT NULL THEN
    SELECT org_id INTO v_org FROM device_models WHERE id = NEW.model_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'devices.model_id % does not exist', NEW.model_id;
    END IF;
    IF v_org IS NOT NULL AND v_org IS DISTINCT FROM NEW.org_id THEN
      RAISE EXCEPTION 'cross-org device_models reference';
    END IF;
  END IF;
  IF NEW.monitoring_profile_id IS NOT NULL THEN
    SELECT org_id INTO v_org FROM monitoring_profiles WHERE id = NEW.monitoring_profile_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'devices.monitoring_profile_id % does not exist', NEW.monitoring_profile_id;
    END IF;
    IF v_org IS DISTINCT FROM NEW.org_id THEN
      RAISE EXCEPTION 'cross-org monitoring_profiles reference';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- ---------------------------------------------------------------- monitoring_profiles
CREATE TABLE IF NOT EXISTS monitoring_profiles (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('snmp_network','linux_ssh','windows_winrm','icmp_only')),
  interval_sec INT NOT NULL CHECK (interval_sec > 0),
  timeout_sec INT NOT NULL DEFAULT 10,
  retries SMALLINT NOT NULL DEFAULT 2,
  metrics TEXT[] NOT NULL DEFAULT '{}'::TEXT[],
  UNIQUE (org_id, name)
);

-- ---------------------------------------------------------------- device_models
CREATE TABLE IF NOT EXISTS device_models (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID REFERENCES organizations(id) ON DELETE CASCADE,
  vendor_id UUID NOT NULL REFERENCES vendors(id) ON DELETE RESTRICT,
  model TEXT NOT NULL,
  sysobjectid TEXT,
  profile_hint JSONB NOT NULL DEFAULT '{}',
  UNIQUE (org_id, vendor_id, model)
);

CREATE UNIQUE INDEX IF NOT EXISTS device_models_global_uniq
  ON device_models (vendor_id, model) WHERE org_id IS NULL;

-- ---------------------------------------------------------------- devices
CREATE TABLE IF NOT EXISTS devices (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  hostname TEXT NOT NULL,
  mgmt_ip INET NOT NULL,
  vendor_id UUID REFERENCES vendors(id) ON DELETE SET NULL,
  model_id UUID REFERENCES device_models(id) ON DELETE SET NULL,
  device_type TEXT NOT NULL CHECK (device_type IN ('network','server_windows','server_linux','hypervisor','vm')),
  snmp_version TEXT NOT NULL DEFAULT 'v2c' CHECK (snmp_version IN ('none','v1','v2c','v3')),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','maintenance','retired')),
  monitoring_profile_id UUID REFERENCES monitoring_profiles(id) ON DELETE SET NULL,
  metadata JSONB NOT NULL DEFAULT '{}',
  last_seen_at TIMESTAMPTZ,
  next_poll_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  UNIQUE (org_id, site_id, mgmt_ip),
  UNIQUE (org_id, site_id, hostname),
  UNIQUE (org_id, site_id, id)
);

CREATE INDEX IF NOT EXISTS devices_sched_idx ON devices (status, next_poll_at);
CREATE INDEX IF NOT EXISTS devices_site_idx ON devices (org_id, site_id, status);
CREATE INDEX IF NOT EXISTS devices_metadata_gin ON devices USING GIN (metadata);

DROP TRIGGER IF EXISTS trg_devices_updated_at ON devices;
CREATE TRIGGER trg_devices_updated_at BEFORE UPDATE ON devices
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_devices_same_org ON devices;
CREATE TRIGGER trg_devices_same_org BEFORE INSERT OR UPDATE OF model_id, monitoring_profile_id, org_id ON devices
  FOR EACH ROW EXECUTE FUNCTION check_devices_same_org();

-- ---------------------------------------------------------------- interfaces
-- mac: TEXT NULL, standard colon-hex only (AA:BB:CC:DD:EE:FF). No virtual: prefix
-- per final decision (no concrete virtual requirement yet).
-- Trade-off: MACADDR would normalize in-DB but rejects VM/tunnel values;
-- TEXT+CHECK keeps those insertable later by widening the regex in a forward
-- migration, at the cost of app-side lowercasing (documented in tests).
CREATE TABLE IF NOT EXISTS interfaces (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  ifname TEXT NOT NULL,
  ifdescr TEXT,
  current_ifindex INT NOT NULL,
  mac TEXT CHECK (mac IS NULL OR mac ~ '^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$'),
  admin_status TEXT,
  oper_status TEXT,
  speed_bps BIGINT CHECK (speed_bps IS NULL OR speed_bps >= 0),
  monitored BOOLEAN NOT NULL DEFAULT true,
  last_change TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  UNIQUE (org_id, site_id, device_id, ifname),
  UNIQUE (org_id, site_id, device_id, id)
);

CREATE INDEX IF NOT EXISTS interfaces_poll_idx ON interfaces (device_id) WHERE monitored;

-- Explicit UNIQUE key for tenant FK target interfaces(org_id, site_id, id).
-- Do NOT rely on UNIQUE(org_id, site_id, device_id, id): a composite FK must
-- reference the exact column list, so this dedicated key is required.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'interfaces_org_site_id_uniq') THEN
    ALTER TABLE interfaces ADD CONSTRAINT interfaces_org_site_id_uniq UNIQUE (org_id, site_id, id);
  END IF;
END
$$;

-- ---------------------------------------------------------------- interface history
-- Tenant integrity: history org/site must match the parent interface's
-- org/site (composite FK to the explicit key above).
CREATE TABLE IF NOT EXISTS interface_ifindex_history (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  interface_id UUID NOT NULL,
  old_ifindex INT,
  new_ifindex INT,
  sys_uptime BIGINT,
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id, interface_id) REFERENCES interfaces(org_id, site_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ifhistory_if_time_idx
  ON interface_ifindex_history (interface_id, observed_at DESC);

-- Forward migration for DBs created before the composite FK: drop any
-- single-column FK on interface_id, then add the composite tenant FK.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'interface_ifindex_history_interface_id_fkey') THEN
    ALTER TABLE interface_ifindex_history DROP CONSTRAINT interface_ifindex_history_interface_id_fkey;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'interface_ifindex_history_interface_fk') THEN
    IF NOT EXISTS (
      SELECT 1 FROM pg_constraint c
      WHERE c.conrelid = 'interface_ifindex_history'::regclass
        AND c.confrelid = 'interfaces'::regclass
        AND c.contype = 'f'
        AND (SELECT array_agg(a.attname ORDER BY u.ord)
             FROM unnest(c.conkey) WITH ORDINALITY AS u(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = u.attnum
            ) = ARRAY['org_id','site_id','interface_id']::name[]
    ) THEN
      ALTER TABLE interface_ifindex_history
        ADD CONSTRAINT interface_ifindex_history_interface_fk
        FOREIGN KEY (org_id, site_id, interface_id)
        REFERENCES interfaces(org_id, site_id, id) ON DELETE CASCADE;
    END IF;
  END IF;
END
$$;

-- ---------------------------------------------------------------- discovery_history (run FK deferred to stage 08)
CREATE TABLE IF NOT EXISTS discovery_history (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID,
  discovery_run_id UUID,
  method TEXT NOT NULL CHECK (method IN ('ping','snmp','arp','fdb','cdp','lldp')),
  detail JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED
);

CREATE INDEX IF NOT EXISTS discovery_history_dev_idx
  ON discovery_history (device_id, created_at DESC);

-- ---------------------------------------------------------------- device_configs
CREATE TABLE IF NOT EXISTS device_configs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  backed_up_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  content_hash TEXT NOT NULL,
  content TEXT NOT NULL,
  normalized_hash TEXT NOT NULL,
  change_detected BOOLEAN NOT NULL DEFAULT false,
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  UNIQUE (device_id, content_hash)
);

CREATE INDEX IF NOT EXISTS device_configs_dev_time_idx
  ON device_configs (device_id, backed_up_at DESC);

-- ---------------------------------------------------------------- grants
GRANT SELECT, INSERT, UPDATE, DELETE ON monitoring_profiles TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON device_models TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON devices TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON interfaces TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON interface_ifindex_history TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON discovery_history TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON device_configs TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification
DO $$
DECLARE v INT; v_total INT;
BEGIN
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='devices';
  IF v_total <> 16 THEN RAISE EXCEPTION '03 verification: devices has % columns (expected 16)', v_total; END IF;
  SELECT count(*) INTO v FROM information_schema.columns
  WHERE table_schema='public' AND table_name='devices'
    AND column_name IN ('id','org_id','site_id','hostname','mgmt_ip','vendor_id','model_id','device_type','snmp_version','status','monitoring_profile_id','metadata','last_seen_at','next_poll_at','created_at','updated_at');
  IF v <> 16 THEN RAISE EXCEPTION '03 verification: devices has % of 16 columns', v; END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='interfaces';
  IF v_total <> 14 THEN RAISE EXCEPTION '03 verification: interfaces has % columns (expected 14)', v_total; END IF;
  SELECT count(*) INTO v FROM information_schema.columns
  WHERE table_schema='public' AND table_name='interfaces'
    AND column_name IN ('id','org_id','site_id','device_id','ifname','ifdescr','current_ifindex','mac','admin_status','oper_status','speed_bps','monitored','last_change','created_at');
  IF v <> 14 THEN RAISE EXCEPTION '03 verification: interfaces has % of 14 columns', v; END IF;
  -- Tenant keys must exist: explicit UNIQUE on interfaces(org,site,id) and
  -- composite FK from history(org,site,interface_id).
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'interfaces_org_site_id_uniq') THEN
    RAISE EXCEPTION '03 verification: interfaces_org_site_id_uniq missing';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint c
    WHERE c.conrelid = 'interface_ifindex_history'::regclass
      AND c.confrelid = 'interfaces'::regclass
      AND c.contype = 'f'
  ) THEN
    RAISE EXCEPTION '03 verification: interface_ifindex_history tenant FK missing';
  END IF;
END
$$;
