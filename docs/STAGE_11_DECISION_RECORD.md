# Stage 11 — RLS + Tenant Context Decision Record (OWNER-APPROVED)

Repo at approval: `master@9c9a6134d64e609503d4db3b5bae12ab27e52c54`.
Migrations 01–10 frozen (byte-for-byte; checksums re-verified at end of stage).
`[A]` = authoritative (`REV4`/`DATABASE_DESIGN`/`ARCH`/existing migrations).
`[O]` = owner approval (this file). `[V]` = empirically verified on the pinned
platform in the disposable Stage 11 environment.

## 0. Scope and environment [O]
- Isolated environment only: database `nms_stage11_test`, host port `55434`,
  Compose project `nms-stage11-test`, volume `nms-pgdata-stage11`.
  Shared resources (`nms_test`, `55433`, `nms-db-test`, `nms-pgdata-test`,
  `docker-compose.db-test.yml`) are protected by a fail-closed preflight
  (`db/scripts/stage11-preflight.sh`) required by migrate/tests/wrapper; no bypass.
- Test-only HMAC material (32-byte key, digests, vectors) and role logins are
  confined to the disposable DB and test code; migration SQL contains no test
  key/digest/vector material (static gate in `db/scripts/validate.sh`).
- `backend/app/deps.py` remains unwired; no FastAPI integration in this stage.

## 1. Platform amendment: compression vs RLS on hypertables [O][V]
Pinned `timescale/timescaledb:2.15.3-pg16` refuses
`ALTER TABLE ... ENABLE ROW LEVEL SECURITY` on compression-enabled hypertables
(`ERROR: operation not supported on hypertables that have compression enabled`).
Plain hypertables accept parent RLS but chunks bypass it (upstream bug
timescale/timescaledb#7830; chunks copy parent ACLs at creation/GRANT; event
triggers do not fire for Timescale-internal chunk creation).
Owner decision (Option A): Stage 11 disables compression on the five
hypertables (`metric_if`, `metric_host`, `metric_sensor`, `metric_icmp`,
`log_raw`) via `SET (timescaledb.compress = false)` plus
`remove_compression_policy(..., if_exists => true)`, then enables RLS.
Consequences (accepted): Stage 06's 7-day compression is absent from Stage 11
onward; chunk access is a release-blocking test; retention policies remain.
Chunk enforcement mechanism: SECURITY DEFINER `app_tenant.enforce_chunk_acls()`
revokes tenant-role access on all chunks of a hypertable, executed by an
`AFTER INSERT ... FOR EACH STATEMENT` trigger per hypertable (fires on INSERT
and COPY, same transaction; event triggers do not work for internal chunks).
Chunks therefore carry no tenant grants; parent-table queries remain the only
tenant access path, filtered by RLS.

## 2. Frozen interface decisions [O]
- **A1 lookups** (`[A]` 09): `app_auth.lookup_identity(email citext)` exact
  case-insensitive; `app_auth.lookup_session(refresh_hash text)`;
  `app_auth.lookup_api_token(token_hash text)` (never returns hashes).
- **A2 names**: schemas `app_tenant`/`app_auth`/`app_crypto`; owners
  `app_auth_owner`/`app_tenant_owner`/`app_crypto_owner` (NOLOGIN, NOBYPASSRLS);
  GUCs `app.tenant.{key_id,org_id,site_id,time_window,pid,signature}`;
  policies `{table}_{cmd}_{app|worker}`.
- **P1**: app_role full CRUD on tenant tables; svc_ingest SELECT + ingest-flow
  INSERT/UPDATE; worker DELETE revoked everywhere.
- **P2**: global catalogs (`vendors`, `system_config`, `roles`, `permissions`,
  `role_permissions`) are SELECT-only for tenant roles (supersedes 09 grants).
- **P3**: mixed-scope tables — worker writes are site-bound; NULL-site rows
  worker-read-only; app operates on either scope.
- **P4**: `audit_log` tenant SELECT/INSERT require non-NULL validated context
  and org match; INSERT additionally requires `actor = session_user`
  (spoofing impossible); RLS is ENABLE + FORCE (owner cannot bypass); UPDATE/
  DELETE blocked by the append-only trigger for every role including
  owner/superuser; NULL-org rows are reachable only by superuser/BYPASSRLS.
- **B1**: `notification_outbox_recover()` stays revoked/unactivated
  (EXECUTE revoked from PUBLIC/app_role/svc_ingest).
- **I1**: `alert_events` tenant access via EXISTS-join to `alerts`/`events`.
- **N1**: `alert_rules`, `notification_channels`, `maintenance_windows`
  policies as generated (org/site mixed scope per P3).
- **N2**: `user_roles` — site rows only; no NULL-site policy; no worker writes.
- **R2**: migration 11 is index-neutral (no index changes).
- Sites: SELECT-only for tenant roles (DML withheld). `organizations`/`sites`
  policies are id-scoped.
- Auth tables (`users`, `sessions`, `api_tokens`): ENABLE+FORCE RLS; app_role
  retains its 09 column grants; svc_ingest/PUBLIC locked out (auth surface is
  the API). Six write stubs (`app_auth.create_user`, `update_user`,
  `create_session`, `revoke_session`, `create_api_token`, `revoke_api_token`)
  are owner-only and not executable by any tenant role.
- All SECURITY DEFINER functions use hardened `SET search_path = pg_catalog,
  pg_temp`; `app_tenant_owner` holds explicit `USAGE` on `app_crypto` for the
  context functions.

## 3. HMAC tenant context [A][O][V]
- Canonical text (UTF-8): `key_id 0x1f org_id 0x1f site_id(NULL→empty)
  0x1f time_window 0x1f pid 0x1f reserved(empty) 0x1f` — 94 bytes for the
  recorded static vector. `app_tenant.build_canonical` is deliberately not
  STRICT so the NULL-site (api) shape still produces text; the comparisons use
  `IS DISTINCT FROM` so a NULL canonical/HMAC can never pass verification.
  A static verification assertion guards against regression.
- Verification: `public.hmac(convert_to(canonical,'UTF8'), secret, 'sha256')`
  hex text compared to the lowercased 64-hex signature; no `decode()` in the
  verification path.
- `app_tenant.set_tenant(key_id, org_id, site_id, time_window, signature)`:
  clears all six GUCs first; validates role shape by `session_user`
  (`nms_api` ⇒ site NULL; `nms_worker` ⇒ site NOT NULL; anything else fails),
  live 5-minute window (`floor(epoch/300)`), `pid = pg_backend_pid()`, active
  key for the org; success sets the six GUCs transaction-locally and returns
  `true`; any failure returns `false` (never raises) with context cleared.
  `validate_context()` re-validates on every call (no caching) — fail closed.
- Savepoint semantics: a savepoint created after a validated context restores
  that context on `ROLLBACK TO` (accepted replay within the 300 s window).
- Signing keys: `app_crypto.signing_keys(key_id PK, org_id FK, secret bytea
  CHECK octet_length=32, status active|revoked, valid_from, valid_until,
  revoked_at, created_at, status/revoked_at coherence CHECK)`; readable only
  by `app_tenant_owner` (column grant); tenant roles have no schema USAGE.

## 4. Deferred [O]
K1/K2, B2 (Stage 12 aggregates), I2, `write_system_audit`, R1/R3,
human-attribution column — unchanged from prior stage records.

## 5. Verification status
Implemented in `db/migrations/11_rls.sql` (rerunnable, verification DO block).
Validated on a fresh isolated DB: migrate 01→11 twice (idempotent), static
gates (`db/scripts/validate.sh`), all suites pass —
`test_01_04` 24, `test_05` 21, `test_06` 20 (amended compression gates),
`test_07` 43, `test_08` 23, `test_09` 24, `test_10` 15, `test_11_rls` 14, plus
`test_runner.sh` 9/9 (rerun idempotency, checksum drift, broken-file rollback).
Stage 11 test assets: `db/tests/tenant_harness.py` (role connections, signing,
provisioning), `db/tests/test_11_rls.py`, `db/tests/stage11_guard.py`
(import-time fail-closed guard in every suite).
