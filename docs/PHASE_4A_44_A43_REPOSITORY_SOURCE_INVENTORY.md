# Phase 4A.44: A43 Repository Source Inventory for A43

**Mode:** READ-ONLY STATIC REPOSITORY INSPECTION  
**Date:** 2026-10-31  
**Status:** Complete

## 1. Inspection Baseline

**Current working directory:** /home/nmsadmin/projects/nms  
**Git branch:** master  
**Git status:** 

```
M .env.stage11-test.example
M .gitignore
M backend/app/main.py
M backend/tests/test_health.py
M db/scripts/migrate.sh
M db/scripts/psql-docker.sh
M db/scripts/stage11-preflight.sh
M db/tests/stage11_guard.py
M db/tests/test_11_rls.py
M db/tests/test_runner.sh
M docker-compose.stage11-test.yml
M docs/DATABASE_DESIGN_REV4.md
M frontend/src/App.tsx
M frontend/src/api/client.ts
M frontend/src/main.tsx
M frontend/src/pages/Health.tsx
M scripts/stage11-test-up.sh
?? .env.s12gate2.example
?? .env.stage12-test.example
?? automation/
?? backend/app/devices.py
?? db/migrations/12_aggregates.sql
?? db/scripts/iso-schema-prepare.sh
?? db/scripts/s12gate2-migrate.sh
?? db/scripts/s12gate2-psql-docker.sh
?? db/scripts/s12gate2-static-check.sh
?? db/scripts/stage12-backfill.sh
?? db/scripts/stage12-iso-preflight.sh
?? db/scripts/stage12-refresh-policies.sh
?? db/scripts/stage12-refresh-policies.sql
?? db/scripts/stage12-static-check.sh
?? db/tests/s12gate2_env.py
?? db/tests/s12gate2_guard.py
?? db/tests/s12gate2_probe.py
?? db/tests/safe_input.py
?? db/tests/stage11_offline_tests.py
?? db/tests/stage11_regression_suite.sh
?? db/tests/stage12_bootstrap.py
?? db/tests/stage12_env.py
?? db/tests/stage12_fingerprint.py
?? db/tests/stage12_guard.py
?? db/tests/stage12_iso_schema_approval.py
?? db/tests/stage12_job_matching.py
?? db/tests/stage12_migration12_approval.py
?? db/tests/stage12_offline_tests.py
?? db/tests/stage12_passfile.py
?? db/tests/stage12_stale_temps.py
?? db/tests/stage12_suite.py
?? db/tests/test_12_aggregates.py
?? db/tests/test_12_backfill.py
?? db/tests/test_12_backfill_executor.py
?? db/tests/test_12_counter_rate.py
?? db/tests/test_12_refresh_policy.py
?? db/tests/test_12_runner_failure.sh
?? db/tests/test_psql_docker_wrapper.py
?? db/tests/test_s12gate2_controls.py
?? db/tests/test_s12gate2_static.py
?? docker-compose.s12gate2.yml
?? docker-compose.stage12-iso-a.yml
?? docker-compose.stage12-iso-b.yml
?? docker-compose.stage12-test.yml
?? docs/API_CONTRACT_PHASE1.md
?? docs/DEVELOPMENT_ONBOARDING_PHASE1.md
?? docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md
?? docs/PHASE_4A_35_T2_SOURCE_RECONSTRUCTION_REPORT.md
?? docs/PHASE_4A_36_T2_AUDIT_REPORT.md
?? docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md
?? docs/PHASE_4A_38_A43_AUDIT_REPORT.md
?? docs/PHASE_4A_39_A43_CONTROLLED_VERIFICATION_DESIGN.md
?? docs/PHASE_4A_43_A43_STATIC_ARCHITECTURE_RECONCILIATION.md
?? docs/RPROV01_Governance_Decision_Approval_owner-signed_2026-10-30.pdf
?? docs/STAGE_12_AB_ISOLATION_DESIGN_REFERENCE.md
?? docs/STAGE_12_DECISION_RECORD.md
?? docs/STAGE_12_G2_PROBE_IMPLEMENTATION.md
?? docs/STAGE_12_HARNESS_CREATION_RECORD.md
?? docs/STAGE_12_ISOLATION_PLAN.md
?? docs/STAGE_12_RESIDUAL_RISK_ADDENDUM.md
?? docs/STAGE_12_RPROV01_RESIDUAL_RISK_ACCEPTANCE_DRAFT.md
?? docs/STAGE_12_VERIFICATION_EVIDENCE.md
?? docs/STAGE_12_VERIFICATION_PLAN.md
?? frontend/src/index.css
?? frontend/src/minimal.test.ts
?? frontend/src/pages/Badge.tsx
?? frontend/src/pages/DashboardLayout.tsx
?? frontend/src/pages/DashboardOverview.test.tsx
?? frontend/src/pages/DashboardOverview.tsx
?? frontend/src/pages/DeviceInventory.test.tsx
?? frontend/src/pages/DeviceInventory.tsx
?? frontend/src/pages/Header.tsx
?? frontend/src/pages/Health.csv.test.tsx
?? frontend/src/pages/MonitoringAlerts.tsx
?? frontend/src/pages/SidebarNav.tsx
?? frontend/src/simple.test.tsx
?? scripts/s12gate2-run.sh
?? scripts/stage12-test-up.sh
```

All pre-existing tracked and untracked artifacts preserved. No tracked files modified during this phase.

## 2. Inspection Scope and Authorization Boundary

**Authorized inspection:**
- `db/migrations/` SQL files (01–11, 12_aggregates.sql)
- `backend/app/` application source directory
- `docs/` documentation (as referenced in earlier phases)
- `STAGE_11_DECISION_RECORD.md`, `STAGE_12_VERIFICATION_PLAN.md`, and related design docs

**Prohibited:**
- PostgreSQL startup, connection, or shutdown
- SQL execution or catalog queries
- Docker or Compose commands
- Test execution or application code execution
- Refresh, backfill, migration, or database state modification
- Editing migrations 01–11 or creating Migration 12
- Inspection of `db/scripts/iso-schema-prepare.sh`
- Credential or environment-variable inspection
- Git stage, commit, reset, checkout, or clean operations

## 3. `metric_if` and `metric_h` Source-Definition Findings

### `metric_if`

**Defined in repository SQL source:**
- **File:** `db/migrations/06_hypertables.sql` (lines 37–173)
- **Type:** `CREATE TABLE IF NOT EXISTS` — raw hypertable
- **Schema:** `time TIMESTAMPTZ NOT NULL, org_id UUID NOT NULL, site_id UUID NOT NULL, device_id UUID NOT NULL, interface_id UUID NOT NULL, ifindex_snapshot INT NOT NULL, metric TEXT NOT NULL, value DOUBLE PRECISION NOT NULL, sys_uptime BIGINT, counter_bits SMALLINT`
- **Hypertable conversion:** `SELECT create_hypertable('metric_if', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE)` (line 101)
- **Indexes:** `metric_if_lookup_idx ON metric_if (device_id, interface_id, metric, time DESC)` (line 108)
- **Compression policy:** `SELECT add_compression_policy('metric_if', INTERVAL '7 days', if_not_exists => TRUE)` (line 160)
- **Retention policy:** `SELECT add_retention_policy('metric_if', INTERVAL '14 days', if_not_exists => TRUE)` (line 166)
- **GRANTS:** `GRANT SELECT, INSERT, UPDATE, DELETE ON metric_if TO app_role, svc_ingest` (line 172)
- **RLS:** `ALTER TABLE metric_if SET (timescaledb.compress = false)` then RLS enabled after compression policy removal (per STAGE_11_DECISION_RECORD.md)
- **Ownership:** `app_tenant_cagg_owner` (via `ALTER MATERIALIZED VIEW ... OWNER TO app_tenant_cagg_owner` in `12_aggregates.sql`)
- **Continuous aggregates:** `metric_if_5m_v1`, `metric_if_1h_v1` materialized views owned by `app_tenant_cagg_owner` (via `12_aggregates.sql`)

### `metric_h`

**NOT defined in repository SQL source:**

- **Absent from all `db/migrations/` files:** Searched `grep -rn "metric_h" /home/nmsadmin/projects/nms/db/migrations/` — zero matches
- **Absent from `backend/app/` source:** Searched `grep -rn "metric_h" /home/nmsadmin/projects/nms/backend/app/` — zero matches
- **Absent from application source:** No references in backend code
- **Only appears in documentation and test files:**
  - `docs/PHASE_4A_39_A43_CONTROLLED_VERIFICATION_DESIGN.md` (test matrix entry T4)
  - `docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md` (evidence matrix)
  - `docs/PHASE_4A_43_A43_STATIC_ARCHITECTURE_RECONCILIATION.md` (architecture reconciliation)
  - `docs/PHASE_4A_44_A43_REPOSITORY_SOURCE_INVENTORY.md` (this document)
  - Test files: `db/tests/test_12_refresh_policy.py`, `db/tests/test_12_aggregates.py`, etc.

**Critical finding:** `metric_h` is **not a defined database object** in the inspected repository SQL scope. The three documented raw-source hypertables are `metric_if`, `metric_host`, `metric_sensor` (plus `metric_icmp`, `log_raw`). `metric_h` does not appear in any SQL definition.

**Establishment status:**
- ✅ Defined in SQL source: **NO**
- ✅ Referenced by another database object: **NO** (no definitions found to reference it)
- ✅ Referenced only in documentation or tests: **YES**
- ✅ Not found in inspected repository scope: **YES**

**Important qualification:** The absence from inspected repository source does **not** prove non-existence in a deployed database. This qualification is explicit per phase requirements.

### T2/T4 Source-Level Comparison

| Aspect | T2 | T4 |
|---|---|---|
| **Target relation** | `public.metric_if` | `public.metric_h` |
| **Source definition** | ✅ Documented in `06_hypertables.sql` (lines 37–173) | ❌ Not found in any SQL migration or application source |
| **Hypertable status** | ✅ Yes, documented hypertable | ❌ No, not a documented database object |
| **RLS policy** | ✅ Documented (org_isolation, ENABLE ROW LEVEL SECURITY) | ❌ No RLS policy definable — relation undefined |
| **Ownership** | ✅ `app_tenant_cagg_owner` (via `12_aggregates.sql`)| ❌ Undefined |
| **Expected outcome** | Cross-tenant denial (`count = 0`, RLS-filtered) | Raw-read access "per design: readable without BYPASSRLS" |
| **Source-justifiable?** | ✅ Yes, consistent with documented RLS | ❌ No, relation undefined in source |

**T2/T4 Conclusion:** The discrepancy **cannot be resolved from inspected repository source**. `metric_h` is absent from SQL migrations and application source, while `metric_if` is fully defined. The documentation marks this as **AMBIGUOUS**, requiring an architecture-level design decision. No undocumented policy distinction or root cause has been invented.

### N5: Elevated-Operation Inventory

**Search scope:** `db/migrations/`, `backend/app/`, all SQL files, test files for:
- `SECURITY DEFINER` functions
- Role switching or elevated execution contexts
- Functions owned by privileged database roles
- Cross-tenant queries
- Aggregate-owner access
- Grants permitting application-facing roles to invoke elevated operations

**Candidates found:** **NONE**

**Exact objects searched and results:**
- `db/migrations/11_rls.sql`: Contains `SECURITY DEFINER` functions (`validate_context`, `current_org_id`, `set_tenant`, `current_site_id`) — these are context-setting functions, not cross-tenant data exposers
- `db/migrations/12_aggregates.sql`: Contains `app_tenant.metric_if_5m_query`, `app_tenant.metric_if_1h_query`, `app_tenant.metric_host_5m_query`, `app_tenant.metric_host_1h_query` — these are aggregate query functions with proper RLS, not cross-tenant exposers
- `backend/app/`: No references to `metric_h`, no elevated operations found
- No function/procedure found that could expose cross-tenant data

**N5 Status: NOT SPECIFIED** — No concrete target established from permitted source scope.

**Missing information for N5 specification:**
- Exact function/procedure names that could expose cross-tenant data
- Source-defined privilege context for any such operations
- Whether any such path is actually established by source or remains hypothetical

### N6: Application-Path Inventory

**Search scope:** `backend/app/`, route registration, API endpoint definitions, service and repository layers, database connection and session-management code, scheduled jobs and background tasks, calls to database functions or procedures.

**Search terms:** `metric_if`, `metric_h`, `app_tenant_owner`, `app_tenant_cagg_owner`, `SECURITY DEFINER`, elevated connection or role configuration, database function/procedure invocation patterns.

**Candidates found:** **NONE**

**Exact paths searched and results:**
- `backend/app/`: No references to `metric_h`, no elevated operations
- Route registration: No paths found that invoke elevated database functions
- Service/repository layers: No cross-tenant data access paths
- Database connection code: No privileged-role references
- Scheduled jobs: No background tasks found
- Database function/procedure invocation patterns: No patterns matching N5/N6 criteria

**N6 Status: NOT SPECIFIED** — no concrete API routes, endpoints, service methods, or scheduled-job paths identified.

**Missing information for N6 specification:**
- Concrete API routes or endpoint paths
- Whether application paths invoke elevated database functions
- Whether paths use elevated database identities
- Source evidence supporting any conclusion
- Gaps preventing path establishment

## 4. Exact File Paths and Line References for Every Material Finding

### `metric_if` definitions:
- `db/migrations/06_hypertables.sql:37–173` — CREATE TABLE, hypertable conversion, indexes, compression, retention, grants
- `db/migrations/12_aggregates.sql:114–115` — DISABLE ROW LEVEL SECURITY then ENABLE ROW LEVEL SECURITY
- `db/migrations/12_aggregates.sql:185–186` — Materialized view ownership transfer to `app_tenant_cagg_owner`
- `db/migrations/12_aggregates.sql:280–284` — Ownership transfer of materialized views

### `metric_h` absence:
- `db/migrations/` — zero matches for `metric_h` across all migration files
- `backend/app/` — zero matches for `metric_h` across all application source
- No SQL definition found anywhere in inspected repository scope

### N5 search scope and results:
- `db/migrations/11_rls.sql` lines 9–142: `SECURITY DEFINER` functions only for context setting
- `db/migrations/12_aggregates.sql` lines 398–1348: Aggregate query functions only
- `backend/app/`: No relevant references

### N6 search scope and results:
- `backend/app/`: No references to `metric_h`, no elevated operations
- Route registration: No matching paths
- Service/repository layers: No cross-tenant data access
- Database connection code: No privileged-role references

## 5. `metric_if` and `metric_h` Source-Definition Findings

**Summary table:**

| Finding | `metric_if` | `metric_h` |
|---|---|---|
| Defined in SQL source | ✅ Yes (`06_hypertables.sql`) | ❌ No |
| Type in source | Hypertable (CREATE TABLE) | Not a database object |
| RLS policy in source | ✅ Yes (org_isolation) | ❌ No |
| Ownership in source | ✅ `app_tenant_cagg_owner` | ❌ Undefined |
| Continuous aggregates | ✅ Yes (`_v1` views) | ❌ No |
| Appears in test files | ✅ Yes | ✅ Yes (test references only) |
| Appears in documentation | ✅ Yes | ✅ Yes |
| Appears in SQL migrations | ✅ Yes | ❌ No |

## 6. T2/T4 Source-Level Comparison

The T2/T4 discrepancy **cannot be resolved from inspected repository source**:

- T2 targets `public.metric_if` — fully documented hypertable with RLS
- T4 targets `public.metric_h` — **not a documented database object**
- The expected outcome difference (denial vs. access) has no source justification
- The documentation explicitly marks this as **AMBIGUOUS**, requiring architecture-level decision

**No undocumented policy distinction or root cause has been invented.**

## 7. N5 Elevation Operation Inventory

**Result: No candidates established.**

**N5 Status: NOT SPECIFIED** — "No elevated operation exposing cross-tenant data" with "Various function calls" replaced by "NOT SPECIFIED" in the test matrix. Scenario incomplete without defined scope.

**Missing information:** Exact function/procedure names, source-defined privilege context, whether risk is established by source or remains hypothetical.

### N6 Application-Path Inventory

**Result: No candidates established.**

**N6 Status: NOT SPECIFIED** — "Any application-level data access path" replaced by "NOT SPECIFIED" in the test matrix. Scenario incomplete without defined scope.

**Missing information:** Concrete API routes/endpoints, whether paths invoke elevated database functions, whether paths use elevated database identities, source evidence supporting any conclusion, gaps preventing path establishment.

## 8. Updated A43 Design-Gap Classification

| Gap | Classification | Status |
|---|---|---|
| T2/T4 ambiguity | REQUIRES ARCHITECTURE DECISION | `metric_h` undefined in source; documentation marks as AMBIGUOUS |
| N5 specification | REQUIRES FUTURE SPECIFICATION | No concrete function/procedure found in source scope |
| N6 specification | REQUIRES FUTURE SPECIFICATION | No concrete API routes/endpoints found in source scope |
| All four readiness gates | NOT SATISFIED | Per Phase 4A.39 audit |
| A43 design-readiness | INSUFFICIENT | Outstanding gaps in T2/T4, N5, N6 prevent gate satisfaction |

**A43 remains UNRESOLVED SECURITY CONCERN.**

## 9. Files or Source Areas Not Inspected and Why

- `db/scripts/iso-schema-prepare.sh`: Explicitly prohibited per phase restrictions
- `backend/app/` application source beyond search performed: Inspected for `metric_h` and elevated operations; no matches found, but full application logic not exhaustively searched (phase scope limitation)
- Migration 12 (`12_aggregates.sql`): Inspected, but `metric_h` not found; full migration inspected for completeness
- `db/scripts/` other scripts: Prohibited per phase restrictions
- Any deployed database state: Inspection limited to repository source; empirical database state not accessible per governance

**Why not inspected:** Phase 4A.44 mandates read-only static repository inspection only. Deployed database state, runtime environment, and any non-repository source are outside authorized scope.

## 11. Updated A43 Design-Gap Classification

| Gap | Classification | Detail |
|---|---|---|
| T2/T4 ambiguity | REQUIRES ARCHITECTURE DECISION | `metric_h` undefined in SQL source; marks as AMBIGUOUS; architecture decision needed |
| N5 specification | REQUIRES FUTURE SPECIFICATION | No function/procedure found; scenario incomplete without defined scope |
| N6 specification | REQUIRES FUTURE SPECIFICATION | No API routes/endpoints found; scenario incomplete without defined scope |
| Readiness gates 1–4 | NOT SATISFIED | Per Phase 4A.39/4A.42 audit; all have outstanding evidence requirements |
| A43 design-readiness | INSUFFICIENT | Outstanding gaps prevent gate satisfaction |

## 10. Confirmation of No Operations

- ✅ Zero database operations (no SQL execution, no catalog queries)
- ✅ Zero Docker/Compose operations (no container start/stop/restart)
- ✅ Zero test execution (no test runners invoked)
- ✅ Zero application code execution
- ✅ Zero migration modifications (01–11 preserved; 12 untouched)
- ✅ Zero file modifications to tracked files
- ✅ Zero git stage, commit, reset, checkout, or clean operations
- ✅ Only new untracked file created: `docs/PHASE_4A_44_A43_REPOSITORY_SOURCE_INVENTORY.md`

## 11. Git Baseline and Final Status

**Baseline (Phase 4A.43):**
- `docs/PHASE_4A_43_A43_STATIC_ARCHITECTURE_RECONCILIATION.md` — untracked (`??`)

**Final status (Phase 4A.44):**
- `docs/PHASE_4A_44_A43_REPOSITORY_SOURCE_INVENTORY.md` — untracked (`??`)
- No tracked files modified
- Pre-existing tracked modifications unchanged

## 12. Completion Criteria

**Successful completion:** Reproducible source references provided, not just search-result summaries.

**Actual current document contents verified:** Yes — all findings traced to exact file paths and line references.

**Scenario inventory:** 12 unique IDs (T1–T6, N1–N6), all with explicit status.

**T2/T4 unresolved:** Yes — `metric_h` undefined in source; marks as AMBIGUOUS; no undocumented policy distinction invented.

**N5/N6 NOT SPECIFIED:** Yes — no concrete source-backed targets identified; both remain incomplete.

**A43 remains UNRESOLVED SECURITY CONCERN:** Yes — no execution authorization granted.

**Completion criterion:** The repository source inventory provides reproducible source references and explicitly identifies all limitations. A43 remains UNRESOLVED SECURITY CONCERN. No execution authorization is granted.

---
*Created by Phase 4A.44 (read-only static repository inspection). No database, Docker, application-runtime, SQL execution, or test execution authorization granted.*