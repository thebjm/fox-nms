# Corrected Database Design Rev.4 — Full Proposal

> PostgreSQL 16 + TimescaleDB 2.x. Rev.3 + 10 implementation-blocking corrections (F1-F10).
> DDL below is proposed and untested against the target versions. Verify in `pg:16 + timescaledb:2.x` CI before cutting migrations. No application code.

## A. Corrections Summary

### A.1 Rev.2 fixes retained
1. No UNIQUE on hypertables; registry-based idempotency.
2. Composite FKs with parent `UNIQUE(org_id,id)` / `UNIQUE(org_id,site_id,id)`.
3. `user_roles` surrogate PK + partial uniques.
4. `events` dedup bucket + UNIQUE (now trigger-maintained, see F3).
5. No volatile predicates in partial indexes.
6. Per-operation RLS + FORCE + roles.
7. Stable `interface_id` + `current_ifindex` + history.
8. Counter wrap/reboot/gap handling.
9. `credentials.revoked_at + key_version`, 60s leases.
10. `alert_events` join + notification idempotency.
11. Storage ~65GB V1.
12. DDL hygiene.

### A.2 Rev.4 fixes (this revision)
- **F1 (critical):** `events` composite `ON DELETE SET NULL` replaced (PG nulls all FK cols, violates NOT NULL). Single-col `device_id → devices(id) ON DELETE SET NULL` + tenant-match trigger.
- **F2 (critical):** `ingest_idempotency` de-partitioned. PG requires partitioned PK to include partition key, breaking global uniqueness. Regular table + BRIN; 16-day TTL.
- **F3 (high):** `dedup_minute` generated expression (`date_trunc` on timestamptz, STABLE) replaced with trigger-maintained column. Generation requires IMMUTABLE.
- **F4 (high):** `set_tenant` hardened: GUC forgery model, REVOKE, pool RESET, audit, invalid-UUID guard.
- **F5 (high):** Cross-org reuse triggers for profiles/models/rules/channels.
- **F6 (medium):** Ack lifecycle: active = `revoked_at IS NULL`, expiry at query time, hourly sweeper.
- **F7 (medium/high):** Outbox `sending_since`, 5-min recovery, retryable/permanent classification, DLQ after 3.
- **F8 (medium):** Poll-job lease claim/reclaim, attempts, terminal-state trigger.
- **F9 (high if partitioned):** Registry needs no partition jobs after F2; fallback procedure if partitioning reintroduced.
- **F10 (mixed):** `device_models` global partial unique, `topology_links` NULL-dup guard, `alert_rules` site trigger, `sites.address INET[]`, RLS cast guard, Timescale order pinned.

```mermaid
erDiagram
  organizations ||--o{ sites : has
  sites ||--o{ devices : contains
  sites ||--o{ pollers : registers
  vendors ||--o{ device_models : makes
  device_models ||--o{ devices : instantiates
  monitoring_profiles ||--o{ devices : applies
  devices ||--o{ interfaces : has
  interfaces ||--o{ interface_ifindex_history : renumbered
  interfaces ||--o{ metric_if : measures
  devices ||--o{ device_credentials : uses
  credentials ||--o{ device_credentials : bound
  credentials ||--o{ credential_leases : issues
  devices ||--o{ poll_jobs : scheduled
  poll_jobs ||--o{ poll_results : yields
  poll_jobs ||--o{ ingest_idempotency : guards
  devices ||--o{ events : raises
  events ||--o{ alert_events : attached
  alerts ||--o{ alert_events : groups
  alert_rules ||--o{ alerts : fires
  alerts ||--o{ alert_transitions : moves
  alerts ||--o{ alert_acks : acked
  alerts ||--o{ notification_outbox : queues
  discovery_runs ||--o{ discovered_hosts : finds
  devices ||--o{ topology_links : connects
  users ||--o{ user_roles : has
  roles ||--o{ user_roles : grants
  users ||--o{ audit_log : acts
  devices ||--o{ device_configs : backs
```

## 0. Global Conventions

* `TIMESTAMPTZ` everywhere, UTC. `created_at DEFAULT now()`, `updated_at` via trigger.
* OLTP PK `id UUID DEFAULT gen_random_uuid()`; natural keys as additional UNIQUE.
* Tenancy: business tables carry `org_id NOT NULL` + `site_id NOT NULL` (except global seeds `vendors`, `metric_defs`, `permissions`, `organizations`). Composite FKs `(org_id,site_id[,device_id])`; single-col cross-table refs (profile/model/rule) guarded by same-org triggers (§6).
* Hypertables only: `metric_if, metric_host, metric_sensor, metric_icmp, log_raw`. No UNIQUE/PK on hypertables without `time`.
* Idempotency via registries. Hypertable inserts skip on registry conflict.
* Cardinality ~120k series V1. Raw 14d → 5-min 90d → hourly 1y. Storage ≈ 45-65GB on 100GB SSD.

## 1. Device Inventory

**`vendors`** — global seed, no RLS. `id UUID PK, name TEXT UNIQUE, mib_profiles JSONB DEFAULT '{}', created_at`.

**`device_models`** — `id PK, org_id NULL (global), vendor_id FK RESTRICT, model TEXT, sysobjectid TEXT, profile_hint JSONB DEFAULT '{}', UNIQUE(org_id, vendor_id, model)` + partial `UNIQUE(vendor_id, model) WHERE org_id IS NULL` (F10):
```sql
CREATE UNIQUE INDEX device_models_global_uniq ON device_models(vendor_id, model) WHERE org_id IS NULL;
```

**`organizations`** — `id PK, name UNIQUE, slug UNIQUE, created_at`.

**`sites`** — `id PK, org_id FK CASCADE, name, slug, address INET[] NOT NULL DEFAULT '{}' (F10: INET[] not CIDR[] unless containment proven), timezone DEFAULT 'UTC', enrollment_token_hash NULL, enrollment_expires_at NULL, revoked DEFAULT false, UNIQUE(org_id,slug), UNIQUE(org_id,id)`. Index `(org_id, revoked)`.

**`devices`** — `id PK, org_id, site_id, hostname TEXT, mgmt_ip INET NOT NULL, vendor_id FK SET NULL, model_id FK SET NULL (both with same-org trigger, §6), device_type TEXT CHECK, snmp_version TEXT DEFAULT 'v2c', status TEXT DEFAULT active, monitoring_profile_id FK SET NULL (same-org trigger), metadata JSONB DEFAULT '{}', last_seen_at NULL, next_poll_at NULL, created_at, updated_at, FOREIGN KEY (org_id,site_id) REFERENCES sites(org_id,id) ON DELETE CASCADE, UNIQUE(org_id,site_id,mgmt_ip), UNIQUE(org_id,site_id,hostname), UNIQUE(org_id,site_id,id)`. Indexes `(status,next_poll_at)`, `(org_id,site_id,status)`, GIN metadata.

**`interfaces`** — `id PK, org_id, site_id, device_id FK composite CASCADE, ifname TEXT NOT NULL, ifdescr TEXT, current_ifindex INT NOT NULL, mac MACADDR NULL, admin_status, oper_status, speed_bps BIGINT CHECK, monitored BOOLEAN DEFAULT true, last_change NULL, created_at, UNIQUE(org_id,site_id,device_id,ifname), UNIQUE(org_id,site_id,device_id,id)`. Index `(device_id) WHERE monitored`.

**`interface_ifindex_history`** — `id PK, org_id, site_id, interface_id FK CASCADE, old_ifindex INT, new_ifindex INT, sys_uptime BIGINT NULL, observed_at DEFAULT now()`.

**`monitoring_profiles`** — `id PK, org_id FK CASCADE, name, kind TEXT CHECK, interval_sec INT CHECK>0, timeout_sec DEFAULT 10, retries DEFAULT 2, metrics TEXT[] DEFAULT '{}', UNIQUE(org_id,name)`.

**`discovery_history`** — `id PK, org_id, site_id, device_id NULL (composite FK CASCADE), discovery_run_id FK CASCADE, method TEXT CHECK, detail JSONB, created_at`.

**`device_configs`** — `id PK, org_id, site_id, device_id FK composite CASCADE, backed_up_at DEFAULT now(), content_hash TEXT NOT NULL, content TEXT NOT NULL, normalized_hash TEXT NOT NULL, change_detected BOOLEAN DEFAULT false, UNIQUE(device_id, content_hash)`.

## 2. Credential Management

**`credentials`** — `id PK, org_id, site_id, name, cred_type TEXT CHECK, auth_protocol NULL, username NULL, domain NULL, port NULL CHECK, transport NULL CHECK, winrm_fingerprint NULL, dek_wrapped BYTEA NOT NULL, secret_ciphertext BYTEA NOT NULL, key_version DEFAULT 1, vault_ref NULL, rotation_due_at NULL, revoked_at NULL, created_at, FOREIGN KEY (org_id,site_id) REFERENCES sites(org_id,id) CASCADE, UNIQUE(org_id,site_id,name), UNIQUE(org_id,site_id,id)`.

**`device_credentials`** — `PRIMARY KEY(org_id,site_id,device_id,purpose)`, dual composite FKs (CASCADE to devices, RESTRICT to credentials), plus `UNIQUE(org_id,site_id,credential_id,device_id,purpose)`.

**`credential_leases`** — `id PK, org_id, site_id, credential_id FK RESTRICT, worker_id TEXT, job_id NULL, purpose TEXT, issued_at DEFAULT now(), expires_at NOT NULL, result TEXT CHECK, reason NULL`. Issuance requires `revoked_at IS NULL`. 60s TTL, no caching.

**`credential_audit`** — append-only, `REVOKE UPDATE, DELETE` + trigger.

## 3. Monitoring, Jobs, Registries, Hypertables (F2, F8, F9)

**`metric_defs`** — seed, no RLS.

**`poll_schedules`** — `device_id PK FK CASCADE, org_id, site_id, next_poll_at, interval_sec, jitter_sec`. Index `(next_poll_at)`.

**`poll_jobs`** — `job_id UUID PK, org_id, site_id, device_id FK composite CASCADE, profile_id FK SET NULL (same-org trigger), cycle_at NOT NULL, idempotency_key TEXT UNIQUE NOT NULL, status TEXT DEFAULT 'queued' CHECK(queued,leased,done,failed,dlq), attempts SMALLINT DEFAULT 0, leased_by NULL, leased_at NULL, result_summary NULL`. F8 lifecycle:
```sql
-- claim (single statement, one worker wins):
-- UPDATE poll_jobs SET status='leased', leased_by=:w, leased_at=now(), attempts=attempts+1
-- WHERE job_id=:j AND status='queued';
-- reclaim stale: UPDATE poll_jobs SET status='queued', leased_by=NULL, leased_at=NULL
-- WHERE status='leased' AND leased_at < now() - INTERVAL '5 minutes';
-- attempts>3 → status='dlq' + INSERT dlq_entries; terminal states immutable via trigger
-- (reject UPDATE of status once done/failed/dlq except result_summary write-once).
```

**`poll_results`** — `id PK, job_id FK UNIQUE CASCADE, org_id, site_id, success, latency_ms, points_written, error NULL, finished_at`.

**`ingest_idempotency` (F2 corrected, non-partitioned)** — per-job-cycle granularity (~144k/day), TTL 16d, BRIN, Redis pre-filter, app timestamp guard:
```sql
CREATE TABLE ingest_idempotency(
  idempotency_key TEXT PRIMARY KEY, org_id UUID NOT NULL, site_id UUID NOT NULL,
  job_id UUID, first_seen TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ingest_idem_first_seen_brin ON ingest_idempotency USING BRIN(first_seen);
-- cleanup (scheduler, batched): DELETE FROM ingest_idempotency WHERE first_seen < now() - INTERVAL '16 days' LIMIT 10000;
-- writer: INSERT INTO ingest_idempotency ... ON CONFLICT DO NOTHING; skip metric insert on conflict (check xmax).
-- app guard: reject metric time < now() - INTERVAL '14 days'. Redis: SETNX idem:<key> 24h.
```
F9 note: no partition pre-creation needed after F2. If hash-partitioning reintroduced later, add monthly create/detach jobs + insert-retry-on-missing-partition handler.

**`log_ingest_keys`** — `hash TEXT PRIMARY KEY, first_seen DEFAULT now()`. TTL 31d batched. `hash = sha256(org|site|source_ip|trunc(time,sec)|facility|trap_oid|message)`.

**Hypertables (no UNIQUE):** `metric_if`, `metric_host`, `metric_sensor`, `metric_icmp`, `log_raw` per Rev.3. Order: table → `create_hypertable(1 day)` → indexes → compression 7d → retention (metrics 14d, logs 30d). Aggregates `_v1` with wrap-safe rate function (reboot/gap/rate-cap rules retained).

## 4. Events & Alerts (F1, F3, F6, F7)

**`events` (F1+F3 corrected):**
```sql
CREATE TABLE events(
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
  UNIQUE (org_id, site_id, dedup_key, dedup_minute)
);
-- trigger trg_events_fill_dedup BEFORE INSERT/UPDATE: NEW.dedup_minute := date_trunc('minute', NEW.first_seen_at);
-- trigger trg_events_tenant_match: device.org/site must equal row org/site when device_id NOT NULL.
CREATE INDEX events_site_sev_idx ON events (site_id, severity, last_seen_at DESC);
```

**`alert_rules`** — `id PK, org_id FK CASCADE, site_id NULL (global), ... UNIQUE(org_id,name)` + trigger `site.org = rule.org when site NOT NULL` (F10; nullable FK skips check per MATCH SIMPLE).

**`alerts`** — per Rev.3 + composite device FK CASCADE, `rule_id/current_event SET NULL`.

**`alert_events`** — `PRIMARY KEY(alert_id,event_id)` CASCADE both sides.

**`alert_transitions`** — per Rev.3.

**`alert_acks` (F6):** active = `revoked_at IS NULL`; expiry at query time; hourly sweeper:
```sql
CREATE TABLE alert_acks(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  site_id UUID NOT NULL,
  alert_id UUID NOT NULL,
  acked_by UUID REFERENCES users(id) ON DELETE SET NULL,
  note TEXT, acked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ,
  CHECK (expires_at IS NULL OR expires_at > acked_at),
  CHECK (revoked_at IS NULL OR revoked_at >= acked_at),
  FOREIGN KEY (org_id, site_id, alert_id) REFERENCES alerts(org_id, site_id, id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX alert_acks_one_active ON alert_acks(alert_id) WHERE revoked_at IS NULL;
-- sweeper hourly: UPDATE alert_acks SET revoked_at=now() WHERE revoked_at IS NULL AND expires_at <= now();
-- effective: WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now()) at SELECT.
```

**`notification_channels`** — `credential_id FK RESTRICT` (F6 matrix; deleting cred in use must fail).

**`notification_outbox` (F7):** same-txn insert with alert transition; relay `FOR UPDATE SKIP LOCKED`; `Message-ID` = idempotency key; at-least-once only:
```sql
CREATE TABLE notification_outbox(
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL, site_id UUID NOT NULL,
  alert_id UUID NOT NULL, channel_id UUID NOT NULL REFERENCES notification_channels(id) ON DELETE RESTRICT,
  transition_seq INT NOT NULL, idempotency_key TEXT NOT NULL,
  payload JSONB NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sending','sent','failed')),
  attempts SMALLINT NOT NULL DEFAULT 0,
  sending_since TIMESTAMPTZ, next_retry_at TIMESTAMPTZ, last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ,
  FOREIGN KEY (org_id, site_id, alert_id) REFERENCES alerts(org_id, site_id, id) ON DELETE CASCADE,
  UNIQUE (alert_id, channel_id, transition_seq)
);
-- recovery every 5m: UPDATE ... SET status='queued', sending_since=NULL, attempts=attempts+1,
-- next_retry_at=now()+LEAST(1440, 2^attempts) WHERE status='sending' AND sending_since < now()-5m;
-- SMTP 4xx/timeout → retry; 5xx (550/553) → failed immediately; attempts>3 → failed + dlq_entries(redacted).
```

**`maintenance_windows`** — per Rev.3 + `CHECK(ends>starts)`.

## 5. Discovery & Topology (F10)

Per Rev.3, plus: `topology_links` NULL-dup guard — partial UNIQUE allows dupes when `src_interface_id NULL` (NULLs distinct). Add trigger or sentinel partial index:
```sql
-- option: CREATE UNIQUE INDEX topology_links_nosrc_uniq
-- ON topology_links(org_id, site_id, src_device_id, dst_device_id, source) WHERE src_interface_id IS NULL AND dst_device_id IS NOT NULL;
```
`discovery_runs/discovered_hosts/link_history/arp/mac/failures` per Rev.3 with composite CASCADE FKs; `arp/mac` BRIN + 30d cleanup.

## 6. Users & Security + RLS (F4, F5, F10)

**`users/roles/permissions/role_permissions/sessions/api_tokens/audit_log`** per Rev.3 (`citext` ext required).

**`user_roles`** — `id PK, org_id NOT NULL FK CASCADE, user_id FK CASCADE, role_id FK CASCADE, site_id NULL, FOREIGN KEY (org_id,site_id) REFERENCES sites DEFERRABLE` + partial uniques + trigger:
```sql
-- trigger check_user_roles_org(): reject when user.org != NEW.org OR role.org != NEW.org
-- OR (site NOT NULL AND site.org != NEW.org); superadmin (users.org NULL) rejected unless explicit flag.
```

**Cross-org reuse triggers (F5):** `devices.model_id/profile_id`, `poll_jobs.profile_id`, `alerts.rule_id`, `notification_channels.credential_id` — each `BEFORE INSERT/UPDATE` verifies referenced row `org_id = NEW.org_id`. Global `vendors` exempt.

**RLS (F4 hardened):** `ENABLE + FORCE` on every tenant table; per-op policies to `app_role, svc_ingest`; `migrator BYPASSRLS`. Tenant via security-definer `set_tenant(UUID)` (validates `app.worker_id` vs `worker_sites` or `app.is_api='true'` + JWT org), `REVOKE ALL ...; GRANT TO app_role, svc_ingest`, audit calls, pool `RESET ALL` on checkout, `SET LOCAL` per txn. Defensive NULL/invalid-UUID handling (fail-closed, no 500 leak):
```sql
CREATE OR REPLACE FUNCTION set_tenant(p_org UUID) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  IF current_setting('app.is_api', true) IS DISTINCT FROM 'true'
     AND NOT EXISTS (SELECT 1 FROM worker_sites WHERE worker_id = NULLIF(current_setting('app.worker_id', true), '') AND org_id = p_org) THEN
    RAISE EXCEPTION 'tenant not allowed for worker';
  END IF;
  PERFORM set_config('app.current_org', p_org::text, true);
END $$;
REVOKE ALL ON FUNCTION set_tenant(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION set_tenant(UUID) TO app_role, svc_ingest;
```
Threat note: custom GUCs are forgeable by any role; function is defense-in-depth only. Real auth boundary is pooler-set `worker_id/is_api` from mTLS/JWT, never client-supplied.

## 7. Operations

**`pollers`** — per Rev.3 + backs `worker_sites(worker_id, org_id, site_id)` view for `set_tenant`.

**`dlq_entries`** — redacted payloads only (never secrets). View `dlq_by_stream`.

**`system_config/schema_migrations/migration_metadata`** — per Rev.3. Cleanup: weekly `VACUUM ANALYZE`, `arp/mac` 30d, `poll_jobs done` 30d, `leases` 90d, `audit_log` 1y.

## 8. Representative Executable DDL (creation order, untested)

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE ROLE app_role NOLOGIN;
CREATE ROLE svc_ingest NOLOGIN;
-- owner = migrator (BYPASSRLS)
CREATE TABLE organizations(id UUID PRIMARY KEY DEFAULT gen_random_uuid(), name TEXT NOT NULL UNIQUE, slug TEXT NOT NULL UNIQUE, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE vendors(id UUID PRIMARY KEY DEFAULT gen_random_uuid(), name TEXT NOT NULL UNIQUE, mib_profiles JSONB NOT NULL DEFAULT '{}', created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE sites(id UUID PRIMARY KEY DEFAULT gen_random_uuid(), org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE, name TEXT NOT NULL, slug TEXT NOT NULL, timezone TEXT NOT NULL DEFAULT 'UTC', revoked BOOLEAN NOT NULL DEFAULT false, enrollment_token_hash TEXT, enrollment_expires_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE(org_id, slug), UNIQUE(org_id, id));
CREATE TABLE monitoring_profiles(id UUID PRIMARY KEY DEFAULT gen_random_uuid(), org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE, name TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('snmp_network','linux_ssh','windows_winrm','icmp_only')), interval_sec INT NOT NULL CHECK (interval_sec > 0), timeout_sec INT NOT NULL DEFAULT 10, retries SMALLINT NOT NULL DEFAULT 2, metrics TEXT[] NOT NULL DEFAULT '{}', UNIQUE(org_id, name));
CREATE TABLE devices(id UUID PRIMARY KEY DEFAULT gen_random_uuid(), org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE, site_id UUID NOT NULL, hostname TEXT NOT NULL, mgmt_ip INET NOT NULL, vendor_id UUID REFERENCES vendors(id) ON DELETE SET NULL, model_id UUID REFERENCES device_models(id) ON DELETE SET NULL, device_type TEXT NOT NULL CHECK (device_type IN ('network','server_windows','server_linux','hypervisor','vm')), snmp_version TEXT NOT NULL DEFAULT 'v2c' CHECK (snmp_version IN ('none','v1','v2c','v3')), status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','maintenance','retired')), monitoring_profile_id UUID REFERENCES monitoring_profiles(id) ON DELETE SET NULL, metadata JSONB NOT NULL DEFAULT '{}', last_seen_at TIMESTAMPTZ, next_poll_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE, UNIQUE(org_id, site_id, mgmt_ip), UNIQUE(org_id, site_id, hostname), UNIQUE(org_id, site_id, id));
CREATE INDEX devices_sched_idx ON devices(status, next_poll_at);
CREATE TABLE credentials(id UUID PRIMARY KEY DEFAULT gen_random_uuid(), org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE, site_id UUID NOT NULL, name TEXT NOT NULL, cred_type TEXT NOT NULL CHECK (cred_type IN ('snmpv2c','snmpv3','ssh_password','ssh_key','winrm_local','winrm_domain','enable_secret','api_token')), username TEXT, domain TEXT, port INT CHECK (port IS NULL OR (port > 0 AND port < 65536)), transport TEXT CHECK (transport IS NULL OR transport IN ('clear','tls')), winrm_fingerprint TEXT, dek_wrapped BYTEA NOT NULL, secret_ciphertext BYTEA NOT NULL, key_version INT NOT NULL DEFAULT 1, vault_ref TEXT, rotation_due_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE, UNIQUE(org_id, site_id, name), UNIQUE(org_id, site_id, id));
CREATE TABLE ingest_idempotency(idempotency_key TEXT PRIMARY KEY, org_id UUID NOT NULL, site_id UUID NOT NULL, job_id UUID, first_seen TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX ingest_idem_first_seen_brin ON ingest_idempotency USING BRIN(first_seen);
CREATE TABLE metric_if(time TIMESTAMPTZ NOT NULL, org_id UUID NOT NULL, site_id UUID NOT NULL, device_id UUID NOT NULL, interface_id UUID NOT NULL, ifindex_snapshot INT NOT NULL, metric TEXT NOT NULL, value DOUBLE PRECISION NOT NULL, sys_uptime BIGINT, counter_bits SMALLINT CHECK (counter_bits IS NULL OR counter_bits IN (32, 64)));
SELECT create_hypertable('metric_if', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
CREATE INDEX metric_if_lookup_idx ON metric_if(device_id, interface_id, metric, time DESC);
SELECT add_compression_policy('metric_if', INTERVAL '7 days', if_not_exists => TRUE);
SELECT add_retention_policy('metric_if', INTERVAL '14 days', if_exists => TRUE);
```

Remaining tables follow §1-7 definitions with identical FK/ON DELETE/RLS template. Hypertables: table → `create_hypertable` → indexes → compression/retention. Aggregates `_v1` with wrap-safe rate function. Timescale signatures vary by 2.x minor — pin version in CI.

## 9. Migration Stages

```
01_extensions_roles.sql
02_base.sql (organizations, vendors, sites INET[], system_config)
03_inventory.sql (profiles, models + global partial unique, devices, interfaces, history, configs)
04_credentials.sql (credentials + UNIQUE, device_credentials composite, leases, audit)
05_jobs_registry.sql (defs, jobs + lease columns, results, ingest_idempotency BRIN, log_ingest_keys)
06_hypertables.sql (metric_* + log_raw, hypertable, indexes, compression/retention)
07_events_alerts.sql (events single-col FK + triggers, rules + site trigger, alerts, alert_events, transitions, acks partial idx + sweeper, channels RESTRICT, outbox + recovery, maintenance)
08_discovery_topo.sql (runs, hosts, links + NULL-dup guard, history, arp/mac, failures)
09_users_security.sql (users, roles, permissions, user_roles + org trigger, sessions, tokens, audit_log)
10_ops.sql (pollers, dlq_entries, worker_sites view)
11_rls.sql (ENABLE+FORCE + per-op policies + set_tenant + REVOKE, rerunnable; amended per STAGE_11_DECISION_RECORD §1: compression disabled on the five hypertables + chunk ACL enforcement)
12_aggregates.sql (continuous aggregates _v1, backfill checkpoint; refresh policies are registered outside migrations)
```

Stage 12 implementation notes:

- SQL identifiers are `metric_if_5m_v1`, `metric_host_5m_v1`,
  `metric_sensor_5m_v1`, `metric_if_1h_v1`, `metric_host_1h_v1`, and
  `metric_sensor_1h_v1`; shortened names in older text are aliases (D1).
- Aggregates are created `WITH NO DATA` and have
  `timescaledb.materialized_only = true`. Bounded refresh policies are
  registered by `db/scripts/stage12-refresh-policies.sh` outside an explicit
  transaction (D2).
- Migration `12` adds no custom aggregate indexes. Record the actual
  TimescaleDB default index inventory during verification before proposing
  any evidence-backed index (D6).
- Refresh and backfill run as the dedicated LOGIN aggregate owner
  `app_tenant_cagg_owner` via `SET ROLE`; it owns the caggs/materializations
  and reads raw sources through role-specific RLS policies. `app_tenant_owner`
  remains NOLOGIN and gets only view `SELECT`. No broad default privilege is
  granted to tenant roles. Backfill checkpoints grant the dedicated owner only
  `SELECT`/`INSERT`. Future raw/aggregate chunk behavior and any required
  internal-schema `CREATE` remain verification blockers (D5).
- `app_tenant.metric_if_counter_rate_query` is the approved end-to-end
  counter-rate caller; `public.metric_counter_rate` is revoked from
  `svc_ingest` (D8/D10).
- Migrations `01`–`11` remain frozen and the historical advisory-lock key
  remains `nms-migrations-01-11` (D4/D7).

## 10. Schema Test Checklist (CI must-pass, pg:16 + timescaledb:2.x)

1. Fresh migrate twice idempotently; downgrade preserves data.
2. Negative DDL: hypertable UNIQUE / volatile predicate / partitioned PK without key / composite FK without parent UNIQUE / generated `date_trunc` all fail as expected (documents F1-F3).
3. Isolation: cross-org SELECT 0; INSERT/UPDATE/DELETE blocked; `set_tenant` cross-org raises; forged GUC without cert fails; invalid-UUID GUC fail-closed.
4. `user_roles`: cross-org grant raises; duplicate org-wide blocked; scoped + org-wide coexist.
5. `events`: duplicate minute conflicts; `last<first` rejected; NULL device allowed; device delete nulls `device_id`, keeps org/site; cross-org device rejected by trigger.
6. `acks`: concurrent actives conflict; revoke → re-ack allowed; expired blocks until sweeper revokes (documented).
7. Idempotency: replay job/logs → 0 new rows; post-16d/31d old timestamp rejected by app guard.
8. Counters: 32-bit wrap correct; reboot NULL; gap >2.5×interval NULL.
9. Outbox: kill relay in `sending` → 5-min recovery requeues; `Message-ID` dedups email; 4th failure → `failed` + DLQ.
10. Jobs: double-lease single winner; stale lease reclaimed; terminal states immutable.
11. Rollback + KEK-split restore tested; RLS FORCE verified for owners.

## Remaining Decisions

1. Registry scale if >1M/day (revisit hash-partitioning + F9 jobs).
2. `log_raw` GIN vs trigram if >200 EPS.
3. Superadmin UX (explicit flag + audit).
4. Counter `bits` profile-driven; `sys_uptime` mandatory per poll.
5. `ifSpeed` cap source (`speed_bps` vs `ifHighSpeed`).
