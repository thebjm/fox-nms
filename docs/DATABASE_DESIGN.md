# Corrected Database Design Rev.5 — Full Proposal

> PostgreSQL 16 + TimescaleDB 2.x (pin `timescale/timescaledb:2.15.3-pg16` in CI; `add_*_policy` signatures vary by minor).
> Rev.4 + G1-G9 correctness fixes. DDL below is proposed and untested — verify in CI before cutting migrations. No application code.

## A. Corrections Summary

### A.1 Prior fixes retained (Rev.2-Rev.4)
No UNIQUE on hypertables; composite FKs with parent UNIQUEs; `user_roles` partial uniques + org trigger; trigger-maintained `dedup_minute`; no volatile predicates; per-op RLS + FORCE; stable `interface_id`; counter wrap/reboot/gap rules; credential revocation + 60s leases; `alert_events` + outbox idempotency; envelope secrets + Vault path.

### A.2 Rev.5 fixes (this revision)
- **G1:** All cleanups use `ctid IN (SELECT ctid ... LIMIT)` batches. PG `DELETE` has no `LIMIT` (confirmed).
- **G2:** Trust boundary by PG login role (`nms_api` vs `nms_worker`), not GUC value. `set_tenant` validates `session_user` + mTLS-derived `worker_sites`; pool `RESET ALL`; audit; invalid-UUID fail-closed.
- **G3:** `xmax` heuristic removed. Atomic `WITH reg AS (INSERT ... ON CONFLICT DO NOTHING RETURNING) INSERT ... WHERE EXISTS` in one txn; rollback on partial failure; safe retry.
- **G4:** Poll-job fencing via `lease_token UUID + lease_seq BIGINT`; stale writes rejected (409 + DLQ).
- **G5:** Outbox unified: attempts only on send failure; recovery without bump; `power(2,n)` backoff (`^` is XOR on ints — confirmed); DLQ after 3; documented unavoidable duplicate after SMTP-accepted/crash-before-`sent`.
- **G6:** Cross-org triggers use `FOR KEY SHARE` + global-aware logic; aligned ON DELETE matrix.
- **G7:** Ack re-ack via same-txn revoke-expired-then-insert; sweeper is backstop only.
- **G8:** Migration order fixed: missing tables/functions/views/indexes placed; RLS after dependents; aggregates last.
- **G9:** `INET[] '{}'::INET[]` casts; `device_models_global_uniq`; `topology_links_nosrc_uniq`; `alert_rules` site trigger; `audit_log` org nullability note; Timescale pin.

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

* `TIMESTAMPTZ` everywhere, UTC. `created_at DEFAULT now()`, `updated_at` via trigger (trigger function in stage 03).
* OLTP PK `id UUID DEFAULT gen_random_uuid()`; natural keys as additional UNIQUE.
* Tenancy: business tables carry `org_id NOT NULL` + `site_id NOT NULL` (except global seeds `vendors`, `metric_defs`, `permissions`, `organizations`). Composite FKs; single-col refs guarded by same-org triggers (§6).
* Hypertables only: `metric_if, metric_host, metric_sensor, metric_icmp, log_raw`. No UNIQUE/PK without `time`.
* Idempotency via registries with atomic CTE (G3). No `xmax` checks.
* Raw 14d → 5-min 90d → hourly 1y. Storage ≈ 45-65GB V1.

## 1. Device Inventory

**`vendors`** — global seed, no RLS. `id UUID PK, name TEXT UNIQUE, mib_profiles JSONB DEFAULT '{}', created_at`.

**`device_models`** — `id PK, org_id NULL (global), vendor_id FK RESTRICT, model TEXT, sysobjectid TEXT, profile_hint JSONB DEFAULT '{}', UNIQUE(org_id, vendor_id, model)`:
```sql
CREATE UNIQUE INDEX device_models_global_uniq ON device_models(vendor_id, model) WHERE org_id IS NULL;
```

**`organizations`** — `id PK, name UNIQUE, slug UNIQUE, created_at`.

**`sites`** — `id PK, org_id FK CASCADE, name, slug, address INET[] NOT NULL DEFAULT '{}'::INET[] (G9 cast), timezone DEFAULT 'UTC', enrollment_token_hash NULL, enrollment_expires_at NULL, revoked DEFAULT false, UNIQUE(org_id,slug), UNIQUE(org_id,id)`. Index `(org_id, revoked)`.

**`devices`** — `id PK, org_id, site_id, hostname TEXT, mgmt_ip INET NOT NULL, vendor_id FK SET NULL, model_id FK SET NULL (same-org trigger §6), device_type TEXT CHECK, snmp_version TEXT DEFAULT 'v2c', status DEFAULT active, monitoring_profile_id FK SET NULL (same-org trigger), metadata JSONB DEFAULT '{}', last_seen_at NULL, next_poll_at NULL, created_at, updated_at, FOREIGN KEY (org_id,site_id) REFERENCES sites(org_id,id) ON DELETE CASCADE, UNIQUE(org_id,site_id,mgmt_ip), UNIQUE(org_id,site_id,hostname), UNIQUE(org_id,site_id,id)`. Indexes `(status,next_poll_at)`, `(org_id,site_id,status)`, GIN metadata.

**`interfaces`** — `id PK, org_id, site_id, device_id FK composite CASCADE, ifname TEXT NOT NULL, ifdescr TEXT, current_ifindex INT NOT NULL, mac MACADDR NULL (G9: switch to TEXT CHECK if virtual/randomized MACs must be stored), admin_status, oper_status, speed_bps BIGINT CHECK, monitored BOOLEAN DEFAULT true, last_change NULL, created_at, UNIQUE(org_id,site_id,device_id,ifname), UNIQUE(org_id,site_id,device_id,id)`. Index `(device_id) WHERE monitored`.

**`interface_ifindex_history`** — per Rev.4.

**`monitoring_profiles`** — per Rev.4, `metrics TEXT[] NOT NULL DEFAULT '{}'::TEXT[]` (G9 cast where needed).

**`discovery_history`** — per Rev.4.

**`device_configs`** — per Rev.4.

## 2. Credential Management

Per Rev.4. `credentials UNIQUE(org,site,id)` kept for composite FKs. `device_credentials PRIMARY KEY(org,site,device,purpose)` + dual composite FKs. Leases 60s TTL, issuance requires `revoked_at IS NULL`. Audit append-only.

## 3. Monitoring, Jobs, Registries, Hypertables (G1, G3, G4, G8, G9)

**`metric_defs`, `poll_schedules`** — per Rev.4.

**`poll_jobs` (G4 fencing):**
```sql
-- exact columns to add vs Rev.4:
-- lease_token UUID, lease_seq BIGINT NOT NULL DEFAULT 0
-- claim (one winner): UPDATE poll_jobs SET status='leased', lease_token=gen_random_uuid(), lease_seq=lease_seq+1, leased_by=:w, leased_at=now(), attempts=attempts+1 WHERE job_id=:j AND status='queued' RETURNING lease_token, lease_seq;
-- reclaim stale: UPDATE poll_jobs SET status='queued', leased_by=NULL, leased_at=NULL WHERE status='leased' AND leased_at < now() - INTERVAL '5 minutes';
-- complete: UPDATE poll_jobs SET status='done' WHERE job_id=:j AND lease_token=:tok; -- 0 rows = stale, reject metrics (409 + dlq)
-- attempts>3 → status='dlq' + INSERT dlq_entries(redacted); terminal done/failed/dlq immutable via trigger (allow result_summary write-once).
```

**`poll_results`** — per Rev.4.

**`ingest_idempotency` (G1+G3):**
```sql
CREATE TABLE ingest_idempotency(
  idempotency_key TEXT PRIMARY KEY, org_id UUID NOT NULL, site_id UUID NOT NULL,
  job_id UUID, first_seen TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ingest_idem_first_seen_brin ON ingest_idempotency USING BRIN(first_seen);
-- cleanup (G1 valid batch): DELETE FROM ingest_idempotency WHERE ctid IN (SELECT ctid FROM ingest_idempotency WHERE first_seen < now() - INTERVAL '16 days' LIMIT 10000);
-- atomic write (G3, one txn): WITH reg AS (INSERT INTO ingest_idempotency(idempotency_key, org_id, site_id, job_id) VALUES (:key,:org,:site,:job) ON CONFLICT DO NOTHING RETURNING idempotency_key) INSERT INTO metric_if(...) SELECT ... WHERE EXISTS (SELECT 1 FROM reg);
-- on conflict reg empty → 0 metric rows, COMMIT as duplicate. On error before COMMIT → ROLLBACK removes registry → safe retry.
-- guards: reject metric time < now()-14d; Redis SETNX idem:<key> 24h pre-filter.
```

**`log_ingest_keys`** — `hash TEXT PRIMARY KEY, first_seen DEFAULT now()`; TTL 31d via same `ctid` batch; per-batch single txn `INSERT ... ON CONFLICT DO NOTHING RETURNING` → insert only returned hashes into `log_raw`.

**Hypertables** — per Rev.4 order (table → `create_hypertable(1 day)` → indexes → compression 7d → retention). Timescale image pinned; verify `if_exists/if_not_exists` kwargs on target minor.

## 4. Events & Alerts (F1, F3, G5, G7)

**`events`:**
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
-- trigger trg_events_tenant_match: when device_id NOT NULL, lock parent FOR KEY SHARE and verify org/site equality.
```

**`alert_rules`** — plus trigger `site.org = rule.org when site NOT NULL` (nullable FK skips check per MATCH SIMPLE, confirmed).

**`alerts`, `alert_events`, `alert_transitions`** — per Rev.4.

**`alert_acks` (G7):**
```sql
-- table per Rev.4 + UNIQUE(alert_id) WHERE revoked_at IS NULL.
-- re-ack path (single txn): UPDATE alert_acks SET revoked_at=now() WHERE alert_id=:a AND revoked_at IS NULL AND expires_at <= now();
-- INSERT INTO alert_acks(alert_id, ...) VALUES (...);
-- sweeper hourly backstop: same UPDATE without INSERT.
-- effective: WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now()) at SELECT.
```

**`notification_channels`** — `credential_id FK RESTRICT`.

**`notification_outbox` (G5 unified):**
```sql
-- attempts increments ONLY on send failure, never on recovery.
-- recovery every 5m: UPDATE notification_outbox SET status='queued', sending_since=NULL WHERE status='sending' AND sending_since < now() - INTERVAL '5 minutes';
-- send fail: UPDATE ... SET status=CASE WHEN attempts+1>=3 THEN 'failed' ELSE 'queued' END, attempts=attempts+1, last_error=:e, next_retry_at=CASE WHEN attempts+1>=3 THEN NULL ELSE now()+make_interval(mins => LEAST(1440, power(2, attempts+1)::int)) END;
-- 4th failure → failed + INSERT dlq_entries(redacted) same txn. SMTP 4xx/timeout → retry; 5xx (550/553) → failed immediately.
-- Unavoidable duplicate: crash AFTER SMTP accepted but BEFORE UPDATE sent → redelivery with same Message-ID; receiver dedups. At-least-once only.
```

**`maintenance_windows`** — per Rev.4.

## 5. Discovery & Topology

Per Rev.4, plus sentinel guard:
```sql
CREATE UNIQUE INDEX topology_links_nosrc_uniq ON topology_links(org_id, site_id, src_device_id, dst_device_id, source) WHERE src_interface_id IS NULL AND dst_device_id IS NOT NULL;
```
`arp/mac` 30d cleanup via G1 `ctid` batch + BRIN.

## 6. Users & Security + RLS (G2, cross-org triggers)

**Tables** per Rev.4 (`citext` ext; `user_roles` with `org_id` + partial uniques + `check_user_roles_org()` trigger).

**Cross-org triggers (with concurrency handling):**
```sql
-- pattern for devices.model_id/profile_id, poll_jobs.profile_id, alerts.rule_id, channels.credential_id:
-- SELECT 1 FROM <parent> WHERE id=NEW.<fk> FOR KEY SHARE; -- blocks concurrent delete/update (TOCTOU fix)
-- IF parent.org_id IS NOT NULL AND parent.org_id IS DISTINCT FROM NEW.org_id THEN RAISE 'cross-org reference';
-- vendors exempt (global). device_models NULL org = global, allowed from any org.
```

**RLS trust boundary (G2 enforceable):**
- Login roles: `nms_api` (API/pooler) and `nms_worker` (pollers/listeners, mTLS-mapped). `app_role`/`svc_ingest` are `NOLOGIN` group roles reached only via `SET ROLE` from the matching login.
- Pooler sets `app.worker_id` from client cert fingerprint and `app.is_api` from listener port, never from client SQL. `set_tenant(UUID)` validates `session_user` + allow-list join on `worker_sites`; direct `SET app.current_org` ignored by convention and audited.
- Pool `RESET ALL` on checkout, `SET LOCAL` per txn. Invalid-UUID GUC fails closed (no rows, no 500 leak — guard with `NULLIF` + type check in function).
```sql
REVOKE ALL ON FUNCTION set_tenant(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION set_tenant(UUID) TO app_role, svc_ingest;
-- audit every set_tenant call; tests use SET ROLE nms_api / nms_worker (actual roles).
```

## 7. Operations

**`pollers`** + `worker_sites(worker_id, org_id, site_id)` view (from cert fingerprint mapping) — required before stage 11. **`dlq_entries`** redacted only. **Config/migrations metadata** per Rev.4. Cleanups (`arp/mac`, `poll_jobs done`, `leases`, `audit_log`) all via G1 `ctid` batches; weekly `VACUUM ANALYZE`.

## 8. Representative DDL (creation order, untested)

Per Rev.4 §8 with G9 casts (`'{}'::INET[]`, `'{}'::TEXT[]`), plus missing `device_models`, `log_ingest_keys`, `worker_sites`, trigger functions, `updated_at` trigger. Hypertable → index → compression/retention order kept. Full stage files in §9.

## 9. Migration Stages (G8 corrected)

```
01_extensions_roles.sql (pgcrypto, citext, timescaledb; NOLOGIN app_role/svc_ingest; LOGIN nms_api/nms_worker)
02_base.sql (organizations, vendors, sites INET[] cast, system_config)
03_inventory.sql (profiles, device_models + global partial unique, devices, interfaces, ifindex history, discovery_history, device_configs, updated_at trigger)
04_credentials.sql (credentials + UNIQUE, device_credentials composite, leases, audit + REVOKE)
05_jobs_registry.sql (defs, jobs + lease_token/seq, results, ingest_idempotency BRIN, log_ingest_keys)
06_hypertables.sql (metric_* + log_raw + hypertable + indexes + compression/retention)
07_events_alerts.sql (events single-col FK + dedup/tenant triggers, rules + site trigger, alerts, alert_events, transitions, acks partial idx, channels RESTRICT, outbox + recovery fn, maintenance)
08_discovery_topo.sql (runs, hosts, links + nosrc guard, history, arp/mac BRIN, failures)
09_users_security.sql (users, roles, permissions, user_roles + org trigger, sessions, tokens, audit_log + REVOKE)
10_ops.sql (pollers, worker_sites view, dlq_entries + view)
11_rls.sql (ENABLE+FORCE + per-op policies + set_tenant + REVOKE/GRANT, rerunnable; amended per STAGE_11_DECISION_RECORD §1: compression disabled on the five hypertables + chunk ACL enforcement)
12_aggregates.sql (continuous aggregates _v1 + policies, backfill checkpoint)
```

## 10. Schema Test Checklist (pg:16 + timescaledb:2.15.3-pg16)

1. Fresh 01→12 twice; downgrade preserves data.
2. Negative DDL: hypertable UNIQUE / volatile predicate / partitioned PK / composite FK without parent UNIQUE / generated `date_trunc` fail as expected.
3. Cleanup: `ctid` batches succeed; old `DELETE LIMIT` fails (documents G1).
4. Isolation with actual roles: `SET ROLE nms_worker` forged GUC → `set_tenant` raises, SELECT 0 rows; `SET ROLE nms_api` valid JWT path succeeds + audit.
5. Idempotency atomic: kill between registry/metric → retry writes; replay → 0 rows (no `xmax`).
6. Fencing: stale token write → 0 rows + 409 + DLQ; reclaim works.
7. Outbox: `power(2,n)` backoff verified; recovery without attempts bump; 4th fail → DLQ; `Message-ID` dedups email.
8. Triggers: cross-org refs rejected; concurrent delete blocked via `FOR KEY SHARE`; global models allowed.
9. Acks: post-expiry re-ack in one txn succeeds; concurrent actives conflict.
10. Order: missing-object diff empty; RLS FORCE verified for owners; KEK-split restore tested.

## Remaining Decisions

1. Registry scale if >1M/day.
2. `log_raw` GIN vs trigram if >200 EPS.
3. Superadmin flag UX + audit (note: `audit_log.org_id` currently NOT NULL — allow NULL or sentinel org for global actions).
4. `MACADDR` vs TEXT for virtual MACs.
5. `ifSpeed` cap source.
