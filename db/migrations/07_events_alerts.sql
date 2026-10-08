-- NMS migration 07_events_alerts.sql (Rev.4 + Rev.5 G5/G6/G7, stages 01-07)
-- Tables: events, alert_rules, alerts, alert_events, alert_transitions,
--         alert_acks, notification_channels, notification_outbox,
--         maintenance_windows. Triggers + notification_outbox_recover().
-- Labels: [A] = authoritative Rev.4/Rev.5 (verbatim or section-0 convention).
--         [D] = derived requirement (forced by [A], no new facts).
--         [N] = NEW MINIMAL DECISION (locked pre-build; NOT Rev.4/Rev.5).
--   * events / alert_acks / notification_outbox DDL: [A] verbatim.
--   * alert_rules id/org/site/name/UNIQUE, alerts device FK + rule_id/
--     current_event SET NULL, alert_events PK shape, channels credential
--     RESTRICT, windows CHECK(ends>starts): [A] fragments.
--   * All other columns on rules/alerts/transitions/channels/windows: [N].
--   * alerts UNIQUE(org,site,id), composite tenant FKs, nullable-site
--     composite FKs, transition seq + UNIQUE(alert_id,seq): [D].
--   * A1 correspondence FK outbox(alert,seq) -> transitions(alert,seq):
--     [N], ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED (verified live
--     on timescale/timescaledb:2.15.3-pg16: RESTRICT cannot be deferrable in
--     behavior -- its delete check fires at statement -- so NO ACTION carries
--     the required deferred semantics; mismatch fails at COMMIT).
-- Erratum note (not silent): implements executable G5 SQL
--   (attempts+1>=3 -> failed on the 3rd failure); Rev.5 section-10 checklist
--   wording "4th fail -> DLQ" is an erratum and is NOT implemented.
--   Backoff: 2/4/... minutes capped at 1440 via power(2,n) (^ is
--   exponentiation in PG; # is XOR -- never use ^ for backoff math).
-- Deferrals (intentional, documented like discovery_run_id in 03):
--   * alert_acks.acked_by has NO FK (users arrive in stage 09; 09 must add it
--     via forward ALTER ... ADD CONSTRAINT ... REFERENCES users(id)).
--   * No dlq_entries creation or reference (stage 10 owns the
--     failed-outbox -> dlq_entries backfill, idempotent on outbox id).
--   * metric_defs remains deferred (Decision 5, see 05/06).
--   * RLS/policies/set_tenant are stage 11; aggregates are stage 12.
-- Canonical write transactions (app-level, enforced where noted):
--   * fire: INSERT alerts + INSERT alert_transitions(seq=1, from NULL) +
--     INSERT notification_outbox(transition_seq=1) in ONE txn (A1 FK checks
--     correspondence at COMMIT; row order free due to INITIALLY DEFERRED).
--   * dedup: INSERT INTO events ... ON CONFLICT (org,site,key,minute)
--     DO UPDATE SET count=count+1, last_seen_at=excluded.last_seen_at +
--     alerts.current_event maintenance, same txn.
--   * re-ack (G7): UPDATE alert_acks SET revoked_at=now()
--     WHERE alert_id=:a AND revoked_at IS NULL AND expires_at <= now();
--     INSERT INTO alert_acks ... -- single txn; sweeper is backstop only.
-- Outbox relay: SELECT ... FOR UPDATE SKIP LOCKED; claim sets
--   status='sending', sending_since=now() (attempts untouched); recovery via
--   notification_outbox_recover() never bumps attempts; attempts increments
--   ONLY on send failure. Message-ID = idempotency_key (stable per row);
--   crash-after-accept redelivers same Message-ID: at-least-once only.
-- Forward-only, idempotent. No hypertables here (events is a regular table).

-- ---------------------------------------------------------------- guard
-- Fail on pre-existing Stage 07 tables not recorded by this migration.
DO $$
BEGIN
  IF to_regclass('public.schema_migrations') IS NULL THEN
    IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
               AND tablename IN ('events','alert_rules','alerts','alert_events',
                 'alert_transitions','alert_acks','notification_channels',
                 'notification_outbox','maintenance_windows')) THEN
      RAISE EXCEPTION '07_events_alerts guard: pre-existing events/alerts tables not managed by migrations';
    END IF;
  ELSIF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'
                AND tablename IN ('events','alert_rules','alerts','alert_events',
                  'alert_transitions','alert_acks','notification_channels',
                  'notification_outbox','maintenance_windows'))
        AND NOT EXISTS (SELECT FROM schema_migrations WHERE version_num = '07_events_alerts') THEN
    RAISE EXCEPTION '07_events_alerts guard: pre-existing events/alerts tables not managed by migrations';
  END IF;
END
$$;

-- ---------------------------------------------------------------- helpers
-- [A] F3: trigger-maintained dedup_minute (date_trunc is STABLE, never GENERATED).
CREATE OR REPLACE FUNCTION fill_events_dedup() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.dedup_minute := date_trunc('minute', NEW.first_seen_at);
  RETURN NEW;
END
$$;

-- [A] F1+G6: single-col device FK + tenant-match trigger with FOR KEY SHARE.
CREATE OR REPLACE FUNCTION check_events_tenant() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_org UUID;
  v_site UUID;
BEGIN
  IF NEW.device_id IS NOT NULL THEN
    SELECT org_id, site_id INTO v_org, v_site FROM devices WHERE id = NEW.device_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'events.device_id % does not exist', NEW.device_id;
    END IF;
    IF v_org IS DISTINCT FROM NEW.org_id OR v_site IS DISTINCT FROM NEW.site_id THEN
      RAISE EXCEPTION 'cross-org device reference';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- [A] F10: rule site must belong to rule org when site NOT NULL (MATCH SIMPLE skips NULL).
CREATE OR REPLACE FUNCTION check_alert_rules_site() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_org UUID;
BEGIN
  IF NEW.site_id IS NOT NULL THEN
    SELECT org_id INTO v_org FROM sites WHERE org_id = NEW.org_id AND id = NEW.site_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'cross-org site reference';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- [A] F5+G6: alerts.rule_id same-org guard (rules are never global: org NOT NULL).
CREATE OR REPLACE FUNCTION check_alerts_rule() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_org UUID;
BEGIN
  IF NEW.rule_id IS NOT NULL THEN
    SELECT org_id INTO v_org FROM alert_rules WHERE id = NEW.rule_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'alerts.rule_id % does not exist', NEW.rule_id;
    END IF;
    IF v_org IS DISTINCT FROM NEW.org_id THEN
      RAISE EXCEPTION 'cross-org alert_rules reference';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- [A] F5+G6: channels.credential_id same-org guard.
CREATE OR REPLACE FUNCTION check_channels_credential() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_org UUID;
BEGIN
  IF NEW.credential_id IS NOT NULL THEN
    SELECT org_id INTO v_org FROM credentials WHERE id = NEW.credential_id FOR KEY SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'notification_channels.credential_id % does not exist', NEW.credential_id;
    END IF;
    IF v_org IS DISTINCT FROM NEW.org_id THEN
      RAISE EXCEPTION 'cross-org credentials reference';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- [A] G5 recovery: requeue stale senders WITHOUT attempts bump (verified live).
CREATE OR REPLACE FUNCTION notification_outbox_recover() RETURNS INT
LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
  n INT;
BEGIN
  UPDATE public.notification_outbox SET status = 'queued', sending_since = NULL
  WHERE status = 'sending' AND sending_since < now() - INTERVAL '5 minutes';
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END
$$;

-- ---------------------------------------------------------------- events [A] verbatim
CREATE TABLE IF NOT EXISTS events(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  device_id UUID,
  source TEXT NOT NULL CHECK (source IN ('poller','listener','discovery','config')),
  severity TEXT NOT NULL CHECK (severity IN ('info','warning','minor','major','critical')),
  dedup_key TEXT NOT NULL,
  first_seen_at TIMESTAMPTZ NOT NULL,
  last_seen_at TIMESTAMPTZ NOT NULL,
  dedup_minute TIMESTAMPTZ NOT NULL,
  message TEXT NOT NULL,
  detail JSONB NOT NULL DEFAULT '{}',
  count INT NOT NULL DEFAULT 1 CHECK (count >= 1),
  CHECK (last_seen_at >= first_seen_at),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL,
  CONSTRAINT events_dedup_uniq UNIQUE (org_id, site_id, dedup_key, dedup_minute)
);

CREATE INDEX IF NOT EXISTS events_site_sev_idx ON events (site_id, severity, last_seen_at DESC);

DROP TRIGGER IF EXISTS trg_events_fill_dedup ON events;
CREATE TRIGGER trg_events_fill_dedup BEFORE INSERT OR UPDATE ON events
  FOR EACH ROW EXECUTE FUNCTION fill_events_dedup();

DROP TRIGGER IF EXISTS trg_events_tenant_match ON events;
CREATE TRIGGER trg_events_tenant_match BEFORE INSERT OR UPDATE OF org_id, site_id, device_id ON events
  FOR EACH ROW EXECUTE FUNCTION check_events_tenant();

-- ---------------------------------------------------------------- alert_rules ([A] fragments + [N] minimal columns)
CREATE TABLE IF NOT EXISTS alert_rules(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID,
  name TEXT NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT true,
  severity TEXT NOT NULL CHECK (severity IN ('info','warning','minor','major','critical')),
  condition JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  UNIQUE (org_id, name)
);

DROP TRIGGER IF EXISTS trg_alert_rules_site_org ON alert_rules;
CREATE TRIGGER trg_alert_rules_site_org BEFORE INSERT OR UPDATE OF org_id, site_id ON alert_rules
  FOR EACH ROW EXECUTE FUNCTION check_alert_rules_site();

-- ---------------------------------------------------------------- alerts ([A] fragments + [D] keys + [N] lifecycle)
CREATE TABLE IF NOT EXISTS alerts(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  device_id UUID,
  rule_id UUID REFERENCES alert_rules(id) ON DELETE SET NULL,
  current_event UUID REFERENCES events(id) ON DELETE SET NULL,
  status TEXT NOT NULL CHECK (status IN ('firing','resolved')),
  severity TEXT NOT NULL CHECK (severity IN ('info','warning','minor','major','critical')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  FOREIGN KEY (org_id, site_id, device_id) REFERENCES devices(org_id, site_id, id) ON DELETE CASCADE,
  CONSTRAINT alerts_org_site_id_uniq UNIQUE (org_id, site_id, id)
);

DROP TRIGGER IF EXISTS trg_alerts_same_org ON alerts;
CREATE TRIGGER trg_alerts_same_org BEFORE INSERT OR UPDATE OF org_id, rule_id ON alerts
  FOR EACH ROW EXECUTE FUNCTION check_alerts_rule();

-- ---------------------------------------------------------------- alert_events ([A] Gate-2 bare join)
CREATE TABLE IF NOT EXISTS alert_events(
  alert_id UUID NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
  event_id UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  PRIMARY KEY (alert_id, event_id)
);

-- ---------------------------------------------------------------- alert_transitions ([D] tenant form + [N] seq/state)
CREATE TABLE IF NOT EXISTS alert_transitions(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  alert_id UUID NOT NULL,
  seq INT NOT NULL CHECK (seq >= 1),
  from_status TEXT CHECK (from_status IN ('firing','resolved')),
  to_status TEXT NOT NULL CHECK (to_status IN ('firing','resolved')),
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id, alert_id) REFERENCES alerts(org_id, site_id, id) ON DELETE CASCADE,
  CONSTRAINT alert_transitions_alert_seq_uniq UNIQUE (alert_id, seq)
);

-- ---------------------------------------------------------------- alert_acks ([A] Rev.4 verbatim; acked_by FK deferred to 09)
CREATE TABLE IF NOT EXISTS alert_acks(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  alert_id UUID NOT NULL,
  acked_by UUID,
  note TEXT,
  acked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ,
  CHECK (expires_at IS NULL OR expires_at > acked_at),
  CHECK (revoked_at IS NULL OR revoked_at >= acked_at),
  FOREIGN KEY (org_id, site_id, alert_id) REFERENCES alerts(org_id, site_id, id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS alert_acks_one_active ON alert_acks(alert_id) WHERE revoked_at IS NULL;

-- ---------------------------------------------------------------- notification_channels ([A] RESTRICT + [D]/[N] minimal)
CREATE TABLE IF NOT EXISTS notification_channels(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID,
  credential_id UUID REFERENCES credentials(id) ON DELETE RESTRICT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('email')),
  config JSONB NOT NULL DEFAULT '{}',
  enabled BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE
);

-- [N] CORRECTION 2: two partial uniques (plain UNIQUE would admit duplicate
-- NULL-site names since NULLs are distinct).
CREATE UNIQUE INDEX IF NOT EXISTS notification_channels_global_uniq
  ON notification_channels (org_id, name) WHERE site_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS notification_channels_site_uniq
  ON notification_channels (org_id, site_id, name) WHERE site_id IS NOT NULL;

DROP TRIGGER IF EXISTS trg_notification_channels_same_org ON notification_channels;
CREATE TRIGGER trg_notification_channels_same_org BEFORE INSERT OR UPDATE OF org_id, credential_id ON notification_channels
  FOR EACH ROW EXECUTE FUNCTION check_channels_credential();

-- ---------------------------------------------------------------- notification_outbox ([A] Rev.4 DDL + [N] A1 FK)
CREATE TABLE IF NOT EXISTS notification_outbox(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL,
  site_id UUID NOT NULL,
  alert_id UUID NOT NULL,
  channel_id UUID NOT NULL REFERENCES notification_channels(id) ON DELETE RESTRICT,
  transition_seq INT NOT NULL,
  idempotency_key TEXT NOT NULL,
  payload JSONB NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sending','sent','failed')),
  attempts SMALLINT NOT NULL DEFAULT 0,
  sending_since TIMESTAMPTZ,
  next_retry_at TIMESTAMPTZ,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  sent_at TIMESTAMPTZ,
  FOREIGN KEY (org_id, site_id, alert_id) REFERENCES alerts(org_id, site_id, id) ON DELETE CASCADE,
  CONSTRAINT notification_outbox_transition_fk FOREIGN KEY (alert_id, transition_seq)
    REFERENCES alert_transitions(alert_id, seq) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
  UNIQUE (alert_id, channel_id, transition_seq)
);

-- ---------------------------------------------------------------- maintenance_windows ([A] CHECK + [D]/[N] minimal)
CREATE TABLE IF NOT EXISTS maintenance_windows(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID,
  name TEXT NOT NULL,
  starts_at TIMESTAMPTZ NOT NULL,
  ends_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
  CHECK (ends_at > starts_at)
);

-- ---------------------------------------------------------------- grants (stages 01-07: RLS deferred to stage 11)
GRANT SELECT, INSERT, UPDATE, DELETE ON events TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON alert_rules TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON alerts TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON alert_events TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON alert_transitions TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON alert_acks TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON notification_channels TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON notification_outbox TO app_role, svc_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON maintenance_windows TO app_role, svc_ingest;
GRANT EXECUTE ON FUNCTION notification_outbox_recover() TO app_role, svc_ingest;

-- ---------------------------------------------------------------- verification (fail on unexpected pre-existing defs)
DO $$
DECLARE
  v_count INT;
  v_total INT;
  v_deferrable BOOL;
  v_deferred BOOL;
  v_deltype CHAR;
BEGIN
  -- Column counts derived from the locked definitions (13/8/9/2/8/9/9/15/7).
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='events';
  IF v_total <> 13 THEN
    RAISE EXCEPTION '07 verification: events has % columns (expected 13)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alert_rules';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '07 verification: alert_rules has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alert_rules'
    AND column_name IN ('id','org_id','site_id','name','enabled','severity','condition','created_at');
  IF v_count <> 8 THEN
    RAISE EXCEPTION '07 verification: alert_rules has % of 8 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alerts';
  IF v_total <> 9 THEN
    RAISE EXCEPTION '07 verification: alerts has % columns (expected 9)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alerts'
    AND column_name IN ('id','org_id','site_id','device_id','rule_id','current_event','status','severity','created_at');
  IF v_count <> 9 THEN
    RAISE EXCEPTION '07 verification: alerts has % of 9 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alert_events';
  IF v_total <> 2 THEN
    RAISE EXCEPTION '07 verification: alert_events has % columns (expected 2)', v_total;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alert_transitions';
  IF v_total <> 8 THEN
    RAISE EXCEPTION '07 verification: alert_transitions has % columns (expected 8)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alert_transitions'
    AND column_name IN ('id','org_id','site_id','alert_id','seq','from_status','to_status','occurred_at');
  IF v_count <> 8 THEN
    RAISE EXCEPTION '07 verification: alert_transitions has % of 8 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alert_acks';
  IF v_total <> 9 THEN
    RAISE EXCEPTION '07 verification: alert_acks has % columns (expected 9)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='alert_acks'
    AND column_name IN ('id','org_id','site_id','alert_id','acked_by','note','acked_at','expires_at','revoked_at');
  IF v_count <> 9 THEN
    RAISE EXCEPTION '07 verification: alert_acks has % of 9 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='notification_channels';
  IF v_total <> 9 THEN
    RAISE EXCEPTION '07 verification: notification_channels has % columns (expected 9)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='notification_channels'
    AND column_name IN ('id','org_id','site_id','credential_id','name','kind','config','enabled','created_at');
  IF v_count <> 9 THEN
    RAISE EXCEPTION '07 verification: notification_channels has % of 9 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='notification_outbox';
  IF v_total <> 15 THEN
    RAISE EXCEPTION '07 verification: notification_outbox has % columns (expected 15)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='notification_outbox'
    AND column_name IN ('id','org_id','site_id','alert_id','channel_id','transition_seq','idempotency_key','payload','status','attempts','sending_since','next_retry_at','last_error','created_at','sent_at');
  IF v_count <> 15 THEN
    RAISE EXCEPTION '07 verification: notification_outbox has % of 15 expected columns', v_count;
  END IF;
  SELECT count(*) INTO v_total FROM information_schema.columns
  WHERE table_schema='public' AND table_name='maintenance_windows';
  IF v_total <> 7 THEN
    RAISE EXCEPTION '07 verification: maintenance_windows has % columns (expected 7)', v_total;
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema='public' AND table_name='maintenance_windows'
    AND column_name IN ('id','org_id','site_id','name','starts_at','ends_at','created_at');
  IF v_count <> 7 THEN
    RAISE EXCEPTION '07 verification: maintenance_windows has % of 7 expected columns', v_count;
  END IF;
  -- Tenant keys / relationships must exist.
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'events_dedup_uniq') THEN
    RAISE EXCEPTION '07 verification: events_dedup_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alerts_org_site_id_uniq') THEN
    RAISE EXCEPTION '07 verification: alerts_org_site_id_uniq missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alert_transitions_alert_seq_uniq') THEN
    RAISE EXCEPTION '07 verification: alert_transitions_alert_seq_uniq missing';
  END IF;
  -- events device FK must be single-column (F1); composite would violate NOT NULL on SET NULL.
  SELECT array_length(c.conkey, 1) INTO v_count FROM pg_constraint c
  WHERE c.conrelid = 'events'::regclass AND c.confrelid = 'devices'::regclass AND c.contype = 'f';
  IF v_count IS NULL OR v_count <> 1 THEN
    RAISE EXCEPTION '07 verification: events device FK must be single-column (F1)';
  END IF;
  -- A1 correspondence FK must be NO ACTION + deferrable + initially deferred.
  SELECT c.condeferrable, c.condeferred, c.confdeltype INTO v_deferrable, v_deferred, v_deltype
  FROM pg_constraint c WHERE c.conname = 'notification_outbox_transition_fk';
  IF NOT FOUND OR NOT v_deferrable OR NOT v_deferred OR v_deltype <> 'a' THEN
    RAISE EXCEPTION '07 verification: notification_outbox_transition_fk must be NO ACTION DEFERRABLE INITIALLY DEFERRED';
  END IF;
  -- acked_by FK must be absent (deferred to stage 09 with users).
  SELECT count(*) INTO v_count FROM pg_constraint c
  JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
  WHERE c.conrelid = 'alert_acks'::regclass AND c.contype = 'f' AND a.attname = 'acked_by';
  IF v_count <> 0 THEN
    RAISE EXCEPTION '07 verification: alert_acks.acked_by FK must remain deferred to stage 09';
  END IF;
  -- Triggers, function, and partial indexes must exist with exact predicates.
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_events_fill_dedup' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '07 verification: trg_events_fill_dedup missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_events_tenant_match' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '07 verification: trg_events_tenant_match missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_alert_rules_site_org' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '07 verification: trg_alert_rules_site_org missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_alerts_same_org' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '07 verification: trg_alerts_same_org missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_notification_channels_same_org' AND NOT tgisinternal) THEN
    RAISE EXCEPTION '07 verification: trg_notification_channels_same_org missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'notification_outbox_recover') THEN
    RAISE EXCEPTION '07 verification: notification_outbox_recover() missing';
  END IF;
  SELECT count(*) INTO v_count FROM pg_indexes
  WHERE schemaname = 'public'
    AND indexname IN ('events_site_sev_idx','alert_acks_one_active',
                      'notification_channels_global_uniq','notification_channels_site_uniq');
  IF v_count <> 4 THEN
    RAISE EXCEPTION '07 verification: % of 4 indexes present', v_count;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                 WHERE c.relname = 'alert_acks_one_active'
                   AND pg_get_expr(i.indpred, i.indrelid) = '(revoked_at IS NULL)') THEN
    RAISE EXCEPTION '07 verification: alert_acks_one_active predicate wrong';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                 WHERE c.relname = 'notification_channels_global_uniq'
                   AND pg_get_expr(i.indpred, i.indrelid) = '(site_id IS NULL)') THEN
    RAISE EXCEPTION '07 verification: notification_channels_global_uniq predicate wrong';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                 WHERE c.relname = 'notification_channels_site_uniq'
                   AND pg_get_expr(i.indpred, i.indrelid) = '(site_id IS NOT NULL)') THEN
    RAISE EXCEPTION '07 verification: notification_channels_site_uniq predicate wrong';
  END IF;
  -- Deferred stages must stay absent: dlq_entries (10), metric_defs (deferred),
  -- events must NOT be a hypertable, and no secret BYTES columns in 07 tables.
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = 'dlq_entries') THEN
    RAISE EXCEPTION '07 verification: dlq_entries must remain stage 10 (no reference from 07)';
  END IF;
  IF EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = 'metric_defs') THEN
    RAISE EXCEPTION '07 verification: metric_defs must remain deferred (no placeholder table)';
  END IF;
  IF EXISTS (SELECT FROM timescaledb_information.hypertables
             WHERE hypertable_schema = 'public' AND hypertable_name = 'events') THEN
    RAISE EXCEPTION '07 verification: events must NOT be a hypertable';
  END IF;
  SELECT count(*) INTO v_count FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name IN ('events','alert_rules','alerts','alert_events','alert_transitions',
                       'alert_acks','notification_channels','notification_outbox','maintenance_windows')
    AND data_type = 'bytea';
  IF v_count <> 0 THEN
    RAISE EXCEPTION '07 verification: 07 tables must hold no secret bytes (% bytea columns)', v_count;
  END IF;
END
$$;
