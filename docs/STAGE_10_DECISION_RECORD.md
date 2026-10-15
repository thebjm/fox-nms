# Stage 10 — Operations Decision Record (OWNER-APPROVED)

Repo at approval: `master@6db7265`, tree clean, no `10_ops.sql`.
Migrations 01–09 frozen. Migration implementation NOT authorized by this record.
`[A]` = authoritative (`REV4`/`DATABASE_DESIGN`/`ARCH`/existing migration).
`[O]` = owner approval (this file).

## 1. C1 — DLQ identity [O]
`stream TEXT NOT NULL`, no `CHECK`; literals only `notification_outbox`,
`poll_jobs` (owner vocabulary, not source-backed). `source_id UUID NOT NULL`.
`UNIQUE (stream, source_id)`.

## 2. C2-B — reason always NULL [O]
`reason` always `NULL`, enforced by `CHECK (reason IS NULL)` (declarative,
no trigger/function). Never copy `notification_outbox.last_error` or
`poll_jobs.result_summary` into any DLQ field. No truncation/redact/transform
copy. Deny-list: credentials, `secret_ciphertext`, `dek_wrapped`, password/
refresh/token hashes, `vault_ref`, `enrollment_token_hash`, `lease_token`,
`lease_seq`, any `*_hash`/`*_ciphertext`/bearer secret.

## 3. Payload allow-lists [O] (no wholesale copy)
- `notification_outbox`: `org_id, site_id, outbox_id(=id), alert_id,
  channel_id, transition_seq, idempotency_key, status, attempts`
  (traced to `07:301-321`; stable Message-ID = `idempotency_key`).
- `poll_jobs`: `org_id, site_id, job_id, device_id, idempotency_key,
  status, attempts, cycle_at` (traced to `05:125-145`).
Built via `jsonb_build_object` only.

## 4. C3-A — outbox path [O]
Preserve Stage 07 `FAIL_SQL` byte-for-byte incl. bare `WHERE id=%s`,
third-failure terminal (`attempts+1>=3`), backoff
`LEAST(1440,2^(attempts+1))`, stable Message-ID, recover-without-bump,
append-only audit. App calls failure path ≤3/lifecycle. Same-txn DLQ
`INSERT ... ON CONFLICT (stream, source_id) DO NOTHING` only when resulting
row is `failed`.

## 5. C4-A — jobs path [O]
`UPDATE poll_jobs SET status='dlq'` only from `queued`/`leased`
(`WHERE job_id=:j AND status IN ('queued','leased')`), status-only,
preserve `lease_token`/`lease_seq`. Same-txn DLQ insert with §3 allow-list,
`ON CONFLICT DO NOTHING`. Rollback atomic; terminal rows untouched
(`guard_poll_jobs_terminal()` backstop); fencing preserved.

## 6. Backfill [O]
All `notification_outbox.status='failed'` → `stream='notification_outbox'`;
all `poll_jobs.status='dlq'` → `stream='poll_jobs'`; `reason=NULL`,
§3 payloads, `ON CONFLICT DO NOTHING`. No other statuses/streams. Rerun =
zero new rows.

## 7. Tables/views [O]
`pollers(id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
site_id UUID NOT NULL,
worker_id TEXT NOT NULL,
created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
CONSTRAINT pollers_worker_id_uniq UNIQUE (worker_id))`.
Redundant `UNIQUE(org_id,site_id,id)` explicitly omitted: `id PK` suffices;
zero `REFERENCES pollers` in repo; pattern `UNIQUE(org,site,id)` exists only
for composite-FK parents.
`dlq_entries(id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
stream TEXT NOT NULL,
source_id UUID NOT NULL,
org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
site_id UUID NOT NULL,
reason TEXT,
payload JSONB NOT NULL DEFAULT '{}',
created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
FOREIGN KEY (org_id, site_id) REFERENCES sites(org_id, id) ON DELETE CASCADE,
CONSTRAINT dlq_entries_stream_source_uniq UNIQUE (stream, source_id),
CONSTRAINT dlq_entries_reason_null CHECK (reason IS NULL))`.
Ordinary (non-materialized) views: `worker_sites AS SELECT
worker_id,org_id,site_id FROM pollers`;
`dlq_by_stream` is an ordinary passthrough view, not an aggregate:
`SELECT stream,source_id,org_id,site_id,reason,payload,created_at
FROM dlq_entries`.

## 8. Privileges [O]
All privileges are revoked from PUBLIC, app_role, and svc_ingest before the
approved least-privilege grants are applied (following the 04/09
`REVOKE ALL` precedent). Then: `pollers`: `app_role` CRUD
(`SELECT,INSERT,UPDATE,DELETE`), `svc_ingest` SELECT-only; `dlq_entries`:
both roles `SELECT,INSERT` only (no `UPDATE`/`DELETE`); `worker_sites`,
`dlq_by_stream`: both roles `SELECT`. Owner = migrator session user
(superuser in test Compose), same as 01–09 tables.

## 9. `UNIQUE(worker_id)` [O]
Global uniqueness as defense-in-depth; duplicates fail, never reassigned.
Not required by specs (existing `worker_id`s non-unique); approved as owner
hardening for `set_tenant` allow-list correctness.

## 10. Trade-offs and contracts [O]
- **DLQ-history loss:** `ON DELETE CASCADE` on DLQ org/site FKs accepted;
  tenant deletion removes DLQ history with source rows (coherent with
  outbox/jobs `CASCADE` and `audit_log CASCADE` precedent). No Stage 10
  retention/cleanup job.
- **Worker lifecycle is application contract, not migration logic:**
  enrollment/CSR/cert-rotation/JWT/revocation (`sites.revoked`+blocklist+CRL)
  per `ARCH §12`; migration creates no enrollment/auth behavior.
- Scope lock: no triggers/functions/RLS/policies/cleanup/I2/I4/I5/
  aggregates/Stage 11–12; no 01–09 changes.
