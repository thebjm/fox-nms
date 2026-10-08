-- NMS migration 08_discovery_topo.sql (Rev.4 sec.5 + Rev.5 G1/G8/G9, stages 01-08)
-- Tables: discovery_runs, discovered_hosts, topology_links (+nosrc guard),
--         link_history, arp_snapshots + BRIN, mac_snapshots + BRIN,
--         discovery_failures. Completes discovery_history.discovery_run_id FK.
-- Labels: [A] = authoritative Rev.4/Rev.5 (verbatim or section-0 convention).
--         [D] = derived requirement (forced by [A], no new facts).
--         [N] = NEW MINIMAL DECISION (locked pre-build; NOT Rev.4/Rev.5).
--   * File/table list, nosrc guard SQL, "composite CASCADE FKs",
--     "arp/mac BRIN + 30d cleanup", method vocabulary source, PRD-119
--     fields (confidence/source/confirm), ARCH runs/confirm API: [A].
--   * runs UNIQUE(org,site,id), links UNIQUE(org,site,id), composite tenant
--     FKs, interface FK targets, nullable MATCH SIMPLE skips, history-table
--     shape, documented-only cleanups, grants: [D].
--   * Table names arp_snapshots/mac_snapshots/discovery_failures; all
--     non-convention columns, CHECK sets, promotion pointer form,
--     design-literal nosrc-only uniqueness, append-only snapshots,
--     service-only running guard, single trigger, zero functions: [N] locked.
-- Gate-6 Option A (locked): discovery_failures.discovery_run_id NOT NULL.
-- Column-list SET NULL (verified live on timescale/timescaledb:2.15.3-pg16):
--   failures.device_id uses composite FK ... ON DELETE SET NULL (device_id),
--   so only device_id is nulled while org_id/site_id stay intact (plain
--   composite SET NULL would violate NOT NULL per F1; single-col FK + trigger
--   would need a second trigger, rejected by Gate 8). Cross-org device refs
--   are still rejected by the composite FK itself -- no trigger required.
-- Deferrals (intentional): metric_defs still deferred (Decision 5, see 05);
-- RLS/policies/set_tenant are stage 11; aggregates stage 12; users/RBAC,
-- sessions, tokens, audit_log (incl. link-confirm actions) stage 09;
-- pollers/worker_sites/dlq_entries stage 10.
-- Canonical flows (app-level): run sweep -> hosts (+failures on error) ->
-- link proposals (status='proposed', confidence set by engine) -> operator
-- :confirm -> status='confirmed'/'rejected' + link_history row, same txn.
-- Snapshots accumulate (30d ctid-batch TTL, scheduler-owned, documented in
-- tests); readers window/DISTINCT over observed_at. One-running-run-per-site
-- is enforced by the scheduler/Redis leader path, never by the database
-- (no partial running-status index by locked decision).
-- Forward-only, idempotent. No hypertables here (snapshots are OLTP + TTL).

-- ---------------------------------------------------------------- guard
-- Fail on pre-existing Stage 08 tables not recorded by this migration.
DO $$
BEGIN
  IF to_regclass('public.schema_migrations') IS NULL THEN
    IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
               AND tablename IN ('discovery_runs','discovered_hosts','topology_links',
                 'link_history','arp_snapshots','mac_snapshots','discovery_failures')) THEN
      RAISE EXCEPTION '08_discovery_topo guard: pre-existing discovery/topo tables not managed by migrations';
    END IF;
  ELSIF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
                AND tablename IN ('discovery_runs','discovered_hosts','topology_links',
                  'link_history','arp_snapshots','mac_snapshots','discovery_failures'))
        AND NOT EXISTS (SELECT FROM schema_migrations WHERE version_num = '08_discovery_topo') THEN
    RAISE EXCEPTION '08_discovery_topo guard: pre-existing discovery/topo tables not managed by migrations';
  END IF;
END
$$;

-- ---------------------------------------------------------------- helpers
-- [N] Gate 8: the single trigger in this stage. Same-org guard for the
-- promoted_device_id single-column reference (F1 events.device_id pattern
-- with FOR KEY SHARE against TOCTOU, per Rev.5 G6).
CREATE OR REPLACE FUNCTION check_discovered_hosts_promotion() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NEW.promoted_device_id IS NOT NULL THEN
    SELECT org_id, site_id INTO v_org, v_site FROM devices WHERE id = NEW.promoted_device_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'discovered_hosts.promoted_device_id % does not exist', NEW.promoted_device_id;
    END IF;
    IF v_org IS DISTINCT FROM NEW.org_id OR v_site IS DISTINCT FROM NEW.site_id THEN
      RAISE EXCEPTION 'cross-org promoted device reference';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- ---------------------------------------------------------------- discovery_runs ([A] list + [D] keys + [N] lifecycle)
CREATE TABLE IF NOT EXISTS discovery_runs(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','running','done','failed','cancelled')),
  progress_pct SMALLINT CHECK (progress_pct IS NULL OR (progress_pct >= 0 AND progress_pct <= 100)),
  targets JSONB NOT NULL DEFAULT '[]',
  method TEXT CHECK (method IS NULL OR method IN ('ping','snmp','arp','fdb','cdp','lldp')),
  started_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  CONSTRAINT discovery_runs_org_site_id_uniq UNIQUE (org_id, site_id, id),
  CHECK (finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at)
);

-- ---------------------------------------------------------------- discovered_hosts ([A] list + [D] keys + [N] minimal)
CREATE TABLE IF NOT EXISTS discovered_hosts(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  discovery_run_id UUID NOT NULL,
  address INET NOT NULL,
  sysobjectid TEXT,
  mac TEXT,
  promoted_device_id UUID,
  detail JSONB NOT NULL DEFAULT '{}',
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, discovery_run_id) REFERENCES discovery_runs(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (promoted_device_id) REFERENCES devices(id) ON DELETE SET NULL,
  CONSTRAINT discovered_hosts_run_addr_uniq UNIQUE (discovery_run_id, address)
);

DROP TRIGGER IF EXISTS trg_discovered_hosts_tenant ON discovered_hosts;
CREATE TRIGGER trg_discovered_hosts_tenant BEFORE INSERT OR UPDATE OF org_id, site_id, promoted_device_id ON discovered_hosts
  FOR EACH ROW EXECUTE FUNCTION check_discovered_hosts_promotion();

-- ---------------------------------------------------------------- topology_links ([A] guard + [D] endpoints + [N] state)
CREATE TABLE IF NOT EXISTS topology_links(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  src_device_id UUID NOT NULL,
  dst_device_id UUID NOT NULL,
  src_interface_id UUID,
  dst_interface_id UUID,
  source TEXT NOT NULL CHECK (source IN ('cdp','lldp','fdb','arp')),
  confidence SMALLINT NOT NULL DEFAULT 0 CHECK (confidence >= 0 AND confidence <= 100),
  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','confirmed','rejected')),
  first_seen_at TIMESTAMPTZ,
  last_seen_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, src_device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, dst_device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, src_interface_id) REFERENCES interfaces(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, dst_interface_id) REFERENCES interfaces(org_id, site_id, id) ON DELETE CASCADE,
  CONSTRAINT topology_links_org_site_id_uniq UNIQUE (org_id, site_id, id)
);

-- [A] Rev.5 sec.5 verbatim: sentinel guard for interface-less links.
CREATE UNIQUE INDEX IF NOT EXISTS topology_links_nosrc_uniq
  ON topology_links(org_id, site_id, src_device_id, dst_device_id, source)
  WHERE src_interface_id IS NULL AND dst_device_id IS NOT NULL;

-- ---------------------------------------------------------------- link_history ([D] shape + [N] minimal, append-only by convention)
CREATE TABLE IF NOT EXISTS link_history(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  link_id UUID NOT NULL,
  change TEXT NOT NULL,
  detail JSONB NOT NULL DEFAULT '{}',
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id, link_id) REFERENCES topology_links(org_id, site_id, id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------- arp_snapshots ([A] BRIN/cleanup + [D]/[N] minimal, append-only)
CREATE TABLE IF NOT EXISTS arp_snapshots(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  interface_id UUID,
  ip INET,
  mac TEXT,
  vlan INT CHECK (vlan IS NULL OR (vlan >= 1 AND vlan <= 4094)),
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, interface_id) REFERENCES interfaces(org_id, site_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS arp_snapshots_observed_brin ON arp_snapshots USING BRIN (observed_at);

-- ---------------------------------------------------------------- mac_snapshots (twin minus ip [N])
CREATE TABLE IF NOT EXISTS mac_snapshots(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  device_id UUID NOT NULL,
  interface_id UUID,
  mac TEXT,
  vlan INT CHECK (vlan IS NULL OR (vlan >= 1 AND vlan <= 4094)),
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, interface_id) REFERENCES interfaces(org_id, site_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS mac_snapshots_observed_brin ON mac_snapshots USING BRIN (observed_at);

-- ---------------------------------------------------------------- discovery_failures ([A] list + Gate-6 Option A locked)
CREATE TABLE IF NOT EXISTS discovery_failures(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  discovery_run_id UUID NOT NULL,
  device_id UUID,
  subject TEXT NOT NULL,
  error TEXT NOT NULL,
  attempted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  detail JSONB NOT NULL DEFAULT '{}',
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, discovery_run_id) REFERENCES discovery_runs(org_id, site_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE SET NULL (device_id)
);

-- ---------------------------------------------------------------- discovery_history run-FK completion (deferred from 03)
-- Forward migration for DBs created by 03 without the run FK. Pre-existing
-- NULL discovery_run_id rows are unaffected (MATCH SIMPLE skips NULL).
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'discovery_history_discovery_run_id_fkey') THEN
    ALTER TABLE discovery_history DROP CONSTRAINT discovery_history_discovery_run_id_fkey;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'discovery_history_run_fk') THEN
    IF NOT EXISTS (
      SELECT 1 FROM pg_constraint c
      WHERE c.conrelid = 'discovery_history'::regclass
        AND c.confrelid = 'discovery_runs'::regclass
        AND c.contype = 'f'
        AND (SELECT array_agg(a.attname ORDER BY u.ord)
             FROM unnest(c.conkey) WITH ORDINALITY AS u(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = u.attnum
            ) = ARRAY['org_id','site_id','discovery_run_id']::name[]
    ) THEN
      ALTER TABLE discovery_history
        ADD CONSTRAINT discovery_history_run_fk
        FOREIGN KEY (org_id, site_id, discovery_run_id)
        REFERENCES discovery_runs(org_id, site_id, id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED;
    END IF;
  END IF;
END
$$;

-- ---------------------------------------------------------------- grants (stages 01-08: RLS deferred to stage 11)
GRANT SELECT, INSERT, UPDATE, DELETE ON discovery_runs TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON discovered_hosts TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON topology_links TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON link_history TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON arp_snapshots TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON mac_snapshots TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON discovery_failures TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification (fail on unexpected pre-existing defs)
DO $$
DECLARE
  v_count INT;
  v_total INT;
  v_def TEXT;
BEGIN
  -- Column counts derived from the locked definitions (10/11/13/7/9/8/9).
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='discovery_runs';
  IF v_total <> 10 THEN
    RAISE EXCEPTION '08 verification: discovery_runs has % columns (expected 10)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='discovery_runs'
    AND column_name IN ('id','org_id','site_id','status','progress_pct','targets','method','started_at','finished_at','created_at');
  IF v_count <> 10 THEN
    RAISE EXCEPTION '08 verification: discovery_runs has % of 10 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='discovered_hosts';
  IF v_total <> 11 THEN
    RAISE EXCEPTION '08 verification: discovered_hosts has % columns (expected 11)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='discovered_hosts'
    AND column_name IN ('id','org_id','site_id','discovery_run_id','address','sysobjectid','mac','promoted_device_id','detail','observed_at','created_at');
  IF v_count <> 11 THEN
    RAISE EXCEPTION '08 verification: discovered_hosts has % of 11 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='topology_links';
  IF v_total <> 13 THEN
    RAISE EXCEPTION '08 verification: topology_links has % columns (expected 13)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='topology_links'
    AND column_name IN ('id','org_id','site_id','src_device_id','dst_device_id','src_interface_id','dst_interface_id','source','confidence','status','first_seen_at','last_seen_at','created_at');
  IF v_count <> 13 THEN
    RAISE EXCEPTION '08 verification: topology_links has % of 13 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='link_history';
  IF v_total <> 7 THEN
    RAISE EXCEPTION '08 verification: link_history has % columns (expected 7)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='link_history'
    AND column_name IN ('id','org_id','site_id','link_id','change','detail','observed_at');
  IF v_count <> 7 THEN
    RAISE EXCEPTION '08 verification: link_history has % of 7 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='arp_snapshots';
  IF v_total <> 9 THEN
    RAISE EXCEPTION '08 verification: arp_snapshots has % columns (expected 9)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='arp_snapshots'
    AND column_name IN ('id','org_id','site_id','device_id','interface_id','ip','mac','vlan','observed_at');
  IF v_count <> 9 THEN
    RAISE EXCEPTION '08 verification: arp_snapshots has % of 9 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='mac_snapshots';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '08 verification: mac_snapshots has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='mac_snapshots'
    AND column_name IN ('id','org_id','site_id','device_id','interface_id','mac','vlan','observed_at');
  IF v_count <> 8 THEN
    RAISE EXCEPTION '08 verification: mac_snapshots has % of 8 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='discovery_failures';
  IF v_total <> 9 THEN
    RAISE EXCEPTION '08 verification: discovery_failures has % columns (expected 9)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='discovery_failures'
    AND column_name IN ('id','org_id','site_id','discovery_run_id','device_id','subject','error','attempted_at','detail');
  IF v_count <> 9 THEN
    RAISE EXCEPTION '08 verification: discovery_failures has % of 9 expected columns', v_count;
  END IF;
  -- discovery_run_id is NOT NULL (locked Gate-6 Option A).
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='discovery_failures'
    AND column_name='discovery_run_id' AND is_nullable='NO';
  IF v_count <> 1 THEN
    RAISE EXCEPTION '08 verification: discovery_failures.discovery_run_id must be NOT NULL (Gate 6A)';
  END IF;
  -- Tenant keys / relationships must exist.
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'discovery_runs_org_site_id_uniq') THEN
    RAISE EXCEPTION '08 verification: discovery_runs_org_site_id_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'discovered_hosts_run_addr_uniq') THEN
    RAISE EXCEPTION '08 verification: discovered_hosts_run_addr_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'topology_links_org_site_id_uniq') THEN
    RAISE EXCEPTION '08 verification: topology_links_org_site_id_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'discovery_history_run_fk') THEN
    RAISE EXCEPTION '08 verification: discovery_history_run_fk missing';
  END IF;
  -- Column-list SET NULL: only device_id nulled, org/site intact.
  -- (pg renders it as ON DELETE SET NULL (device_id); plain composite SET
  -- NULL would violate NOT NULL per F1, single-col+trigger was rejected by
  -- Gate 8.)
  SELECT pg_get_constraintdef(c.oid) INTO v_def FROM pg_constraint c
  WHERE c.conrelid = 'discovery_failures'::regclass
    AND c.confrelid = 'devices'::regclass
    AND c.contype = 'f'
    AND array_length(c.conkey, 1) = 3;
  IF NOT FOUND OR v_def NOT LIKE '%ON DELETE SET NULL (device_id)%' THEN
    RAISE EXCEPTION '08 verification: failures device FK must be column-list SET NULL (device_id)';
  END IF;
  -- The single trigger in this stage must exist; no other 08 triggers/functions.
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_discovered_hosts_tenant' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '08 verification: trg_discovered_hosts_tenant missing';
  END IF;
  SELECT count(*) INTO v_count FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
  WHERE c.relname IN ('discovery_runs','discovered_hosts','topology_links','link_history',
                      'arp_snapshots','mac_snapshots','discovery_failures')
    AND NOT t.tgisinternal;
  IF v_count <> 1 THEN
    RAISE EXCEPTION '08 verification: exactly one trigger expected on 08 tables (found %)', v_count;
  END IF;
  -- Nosrc guard with the exact locked predicate (pg renders ANDed NullTests
  -- wrapped in parentheses, so compare the paren-stripped form).
  IF NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                 WHERE c.relname = 'topology_links_nosrc_uniq'
                   AND replace(replace(pg_get_expr(i.indpred, i.indrelid), '(', ''), ')', '')
                       = 'src_interface_id IS NULL AND dst_device_id IS NOT NULL') THEN
    RAISE EXCEPTION '08 verification: topology_links_nosrc_uniq predicate wrong';
  END IF;
  -- BRIN pair on observed_at.
  SELECT count(*) INTO v_count FROM pg_indexes
  WHERE schemaname = 'public'
    AND indexname IN ('arp_snapshots_observed_brin','mac_snapshots_observed_brin');
  IF v_count <> 2 THEN
    RAISE EXCEPTION '08 verification: % of 2 BRIN indexes present', v_count;
  END IF;
  -- No partial running-status index (Gate-7 service-only decision).
  SELECT count(*) INTO v_count FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
  WHERE i.indrelid = 'discovery_runs'::regclass AND i.indpred IS NOT NULL
    AND pg_get_expr(i.indpred, i.indrelid) LIKE '%running%';
  IF v_count <> 0 THEN
    RAISE EXCEPTION '08 verification: no running-status partial index allowed (Gate 7)';
  END IF;
  -- Deferred stages stay absent; no hypertables here; no secret bytes.
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = 'metric_defs') THEN
    RAISE EXCEPTION '08 verification: metric_defs must remain deferred (no placeholder table)';
  END IF;
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
             AND tablename IN ('users','roles','audit_log','pollers','worker_sites','dlq_entries')) THEN
    RAISE EXCEPTION '08 verification: stage 09/10 objects must remain deferred';
  END IF;
  SELECT count(*) INTO v_count FROM timescaledb_information.hypertables
  WHERE hypertable_schema = 'public'
    AND hypertable_name IN ('discovery_runs','discovered_hosts','topology_links','link_history',
                            'arp_snapshots','mac_snapshots','discovery_failures');
  IF v_count <> 0 THEN
    RAISE EXCEPTION '08 verification: 08 tables must NOT be hypertables';
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name IN ('discovery_runs','discovered_hosts','topology_links','link_history',
                       'arp_snapshots','mac_snapshots','discovery_failures')
    AND data_type = 'bytea';
  IF v_count <> 0 THEN
    RAISE EXCEPTION '08 verification: 08 tables must hold no secret bytes (% bytea columns)', v_count;
  END IF;
END
$$;
