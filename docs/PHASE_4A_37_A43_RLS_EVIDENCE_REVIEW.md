# Phase 4A.37: A43 Cross-Tenant RLS Security Evidence Review

**Phase:** 4A.37  
**Mode:** Read-only documentation review  
**Date:** 2026-10-31  
**Status:** Complete

## 1. Governance Baseline (Preserved)

All statuses preserved without modification:
- T2: UNRESOLVED
- T3: INCONCLUSIVE
- A43: UNRESOLVED SECURITY CONCERN
- R-PROV-01: OPEN / NOT VERIFIED
- Migrations 01–11: FROZEN
- Migration 12: UNAUTHORIZED
- Stage 4: NOT AUTHORIZED
- Stage 12 A/B PostgreSQL startup: NOT AUTHORIZED
- Database/runtime execution: NOT AUTHORIZED

Owner residual-risk acceptance remains limited to isolated, disposable Stage 12 development testing. Does not close R-PROV-01 or authorize runtime execution.

Preserved Stage 11 PLONLY restriction: unless an existing authorized project record explicitly establishes a different status, Stage 11 RLS+tenant-context decisions remain as documented.

## 2. Initial Preservation Check

```
git status --short
M .env.stage11-test.example
M .gitignore
M backend/app/main.py
... (pre-existing tracked modifications)
?? docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md
?? docs/PHASE_4A_35_T2_SOURCE_RECONSTRUCTION_REPORT.md
?? docs/PHASE_4A_36_T2_AUDIT_REPORT.md
```

All pre-existing tracked and untracked artifacts preserved. No modification or removal performed.

## 3. Permitted Inspection Scope

Inspected existing Markdown documentation under `docs/` for A43, RLS, cross-tenant, hypertable, chunk, continuous aggregate, aggregate owner, `app_tenant_owner`, `app_tenant_cagg_owner`, and Stage 11 authentication/authorization.

Files inspected:
- `docs/STAGE_12_VERIFICATION_PLAN.md` (entirety, focused sections 5.2-5.4)
- `docs/STAGE_12_AB_ISOLATION_DESIGN_REFERENCE.md` (A43 status at line 206)
- `docs/STAGE_12_RPROV01_RESIDUAL_RISK_ACCEPTANCE_DRAFT.md` (no A43 references; reviewed for governance conditions)
- `docs/STAGE_11_DECISION_RECORD.md` (RLS + tenant context foundation)
- `docs/ARCHITECTURE.md` (cross-org RLS isolation tests at lines 124-127)
- `docs/DATABASE_DESIGN.md` and `docs/DATABASE_DESIGN_REV4.md` (G2-RLS trust boundary, per-operation RLS)
- `docs/STAGE_12_ISOLATION_PLAN.md` (T2/T3 designs; no A43 detail)

No source code, migrations, tests, database scripts, or protected files inspected.

## 4. Audit Findings

### A. Original A43 Concern

**Document source:** `STAGE_12_VERIFICATION_PLAN.md:342-344`

> `A43` raw-source RLS policies permit cross-tenant aggregate-owner reads while tenant row visibility remains unchanged; direct raw-chunk access stays aggregate-owner-only because Stage 11 does not propagate RLS to chunks.

**Specifics:**
- **Concern:** Cross-tenant read access through raw-source RLS policies — the aggregate owner (`app_tenant_cagg_owner`) can read both tenants' data via raw hypertables while tenant row visibility (org_id filtering) remains conceptually unchanged; however, direct raw-chunk access remains aggregate-owner-only because Stage 11 does not propagate RLS to chunks.
- **Tables/hypertables involved:** Raw-source hypertables (`metric_if`, `metric_host`, `metric_sensor`) — parent-level RLS applies; individual chunks do NOT have RLS propagated from Stage 11 design.
- **Role implicated:** `app_tenant_cagg_owner` — the dedicated aggregate/background-job owner; also `app_tenant_owner` (NOLOGIN, view-only raw ownership).
- **Design rationale:** Stage 11 does not propagate RLS to chunks (documented upstream TimescaleDB bug/limitation). This means chunk-level cross-tenant isolation does not exist at the PostgreSQL RLS level; only parent hypertable RLS enforces isolation.
- **Classification:** Design observation + static policy specification — not an empirically demonstrated security failure, but a documented design condition with associated risk.

**Prior first-record source:** Appears to originate in Stage 11 decision record RLS+tenant context section, carried forward into Stage 12 verification plan as an un-closed condition `[T]` (still required).

### B. Role and Identity Distinctions

**`app_tenant_owner`:**
- NOLOGIN attribute (cannot be connected to directly)
- Owns raw-source table(s) but has no aggregate materialization/chunk or checkpoint privileges
- Receives only view SELECT access
- Retains raw-table ownership but has no aggregate materialization/chunk or checkpoint privileges
- Receives no additional internal-schema grant (`_timescaledb_internal`)
- Has password IS NULL (per test_12_aggregates.py:233-235)
- Member restrictions: zero membership in `app_role`, `svc_ingest`, `nms_auth`, `nms_api`, `nms_worker`, and no role memberships at all (per verification plan: "zero memberships")
- Must not BYPASS RLS (per verification plan: "app_tenant_owner remains NOLOGIN and receives only view SELECT; it retains raw-table ownership but has no aggregate materialization/chunk or checkpoint privileges and receives no additional internal-schema grant")

**`app_tenant_cagg_owner`:**
- LOGIN attribute (can connect, but not superuser)
- Dedicated aggregate/background-job owner
- Must NOT be superuser, create databases/roles, replicate, bypass RLS, inherit, or have a password
- Must have NO membership in `app_tenant_owner`, `app_role`, `svc_ingest`, `nms_auth`, `nms_api`, or `nms_worker`
- Owns all six continuous aggregate views and materialization hypertables
- Has `rolcanlogin = True, rolsuper = False` (per test_12_aggregates.py:228-230)
- Can read raw-source tables (`metric_if`, `metric_host`, `metric_sensor`) — asserted in test code
- Cannot INSERT/UPDATE/DELETE/TRUNCATE on raw tables (asserted in test code)
- Has RLS USAGE on `_timescaledb_internal` schema (asserted in test code: line 264-265)
- Background-worker execution identity: designated as the refresh job owner; must not bypass RLS (per design: "must not bypass RLS")
- Direct login blocked (asserted in test_12_aggregates.py:794-800: `t_direct_login_blocked()`)

**Key Distinction:** `app_tenant_owner` is NOLOGIN, view-only, raw-table owning role; `app_tenant_cagg_owner` is LOGIN, the dedicated aggregate/background-job owner with broader (but still restricted) privileges. They are explicitly kept separate — the verification plan states the cagg owner "must not have membership in `app_tenant_owner`" and vice versa.

### C. RLS Evidence Matrix

| Security question | Evidence classification | What is established | What remains unknown |
|---|---|---|---|
| **Parent hypertable RLS** | DOCUMENTED | Parents have ENABLE ROW LEVEL SECURITY with `org_isolation` policy using `current_setting('app.current_org')::uuid` (ARCHITECTURE.md:124). Policy USING clause filters by org_id from session variable. | Exact policy expression, runtime behavior under all identities |
| **Parent FORCE RLS** | DOCUMENTED | ARCHITECTURE.md:124 mentions "RLS enforced" with `ALTER TABLE ... ENABLE ROW LEVEL SECURITY; CREATE POLICY`. Design implies FORCE behavior via policy, but explicit `FORCE` keyword not separately verified in permitted evidence. | Whether `FORCE` is explicitly set or if USING alone suffices |
| **Chunk-level RLS** | DOCUMENTED (negative) | Stage 11 does not propagate RLS to chunks (STAGE_11_DECISION_RECORD.md:20: "Plain hypertables accept parent RLS but chunks bypass it (upstream bug)"); STAGE_12_VERIFICATION_PLAN.md:344 "direct raw-chunk access stays aggregate-owner-only because Stage 11 does not propagate RLS to chunks." | Whether any chunk-level RLS exists from a different source or was added outside Stage 11 |
| **Raw-source cross-tenant reads** | DOCUMENTED | Aggregate owner (`app_tenant_cagg_owner`) can read both tenants' data via raw hypertables under the RLS policy (verified [T] item: "role-specific raw-source RLS policies let the aggregate owner read both tenants for refresh/backfill without tenant membership or BYPASSRLS"). | Whether cross-tenant read occurs without the aggregate-owner identity; whether BYPASSRLS is required or blocked |
| **Aggregate-owner privileges** | DOCUMENTED + DIRECT (test code) | test_12_aggregates.py establishes: (1) `app_tenant_cagg_owner` can READ raw tables (has_table_privilege SELECT), (2) cannot INSERT/UPDATE/DELETE/TRUNCATE, (3) owns cagg views and materialization hypertables, (4) has `_timescaledb_internal` USAGE, (5) no password, (6) no role memberships. | Actual PostgreSQL-level privilege matrix beyond test assertions; behavior with BYPASSRLS |
| **Role memberships** | DIRECT (test code) | test_12_aggregates.py:230-242 explicitly verifies: (1) `app_tenant_cagg_owner` has zero role memberships (pg_auth_members check), (2) `app_tenant_owner` has zero role memberships, (3) no `pg_auth_members` entries for `app_tenant_cagg_owner` with itself or any role. | Membership paths outside the tested role set; inherited memberships |
| **Background-worker identity** | DOCUMENTED | Verification plan: `app_tenant_cagg_owner` is "a dedicated LOGIN role used only as the aggregate/background-job owner." Design requires it must not bypass RLS (cannot BYPASSRLS). Direct login refusal test: `t_direct_login_blocked()` in test_12_aggregates.py:794-800. | Actual worker execution metadata (pg_stat_activity, worker process identity); whether job starts under cagg_owner or another identity |
| **Continuous aggregate isolation** | DOCUMENTED | cagg views (materialization hypertables) have RLS policies; test code at lines 293-292 verifies 3 raw-select RLS policies exist for each of metric_if/metric_host/metric_sensor. Materialization owner is `app_tenant_cagg_owner`. | Whether chunk-level access within a cagg view is isolated; whether refresh jobs propagate data across tenant boundaries |
| **Actual cross-tenant verification** | UNKNOWN / NOT INVESTIGATED | No permitted evidence directly demonstrates cross-tenant read/write under controlled identities. No test in inspected scope proves one tenant cannot retrieve another tenant's data. | Full empirical cross-tenant isolation test results |

**Classification rationale:**
- **DIRECT:** Explicitly shown in test_12_aggregates.py code (role attributes, privilege checks, membership checks).
- **DOCUMENTED:** Asserted in project documentation (verification plan, architecture, decision records) but not independently verified at runtime in this phase.
- **UNKNOWN:** Insufficient evidence within permitted scope.
- **NOT INVESTIGATED:** No relevant evidence review performed within this phase's authorization boundary.

### C. Security Impact and Uncertainty

**What can be concluded:**
1. Parent hypertables have ENABLE ROW LEVEL SECURITY with an `org_isolation` policy filtering by `app.current_org`.
2. Stage 11 explicitly does not propagate RLS to chunks (documented upstream limitation).
3. `app_tenant_owner` is NOLOGIN, owns raw tables, has no aggregate/chunk/checkpoint privileges, and receives only view SELECT access.
4. `app_tenant_cagg_owner` is LOGIN, the dedicated aggregate/background-job owner with controlled privileges (cannot bypass RLS, no password, no role memberships).
5. The verification plan lists A43 as a still-required `[T]` item — meaning it has not yet been empirically confirmed.
6. Test code demonstrates the intended privilege boundaries for both roles.

**What cannot currently be concluded:**
1. Whether cross-tenant read isolation actually functions at the PostgreSQL RLS level under the identified roles.
2. Whether the `FORCE` keyword is explicitly set on the parent hypertable policy (USING-only behavior is documented).
3. Whether chunk-level RLS absence creates an exploitable privilege path (design notes it does not, but this is unverified).
4. Whether the aggregate owner can read another tenant's data without BYPASSRLS or without the `app.current_org` session variable being set appropriately.
5. Whether background workers running as `app_tenant_cagg_owner` respect RLS constraints or BYPASSRLS in practice.

**Distinction clarity:**
- **Design weakness:** "Stage 11 does not propagate RLS to chunks" — documented design choice/limitation, not necessarily a code bug, but creates a policy gap.
- **Potential policy-enforcement gap:** No permitted evidence confirms the `org_isolation` policy enforces cross-tenant isolation for the aggregate owner role specifically; the verification plan's `[T]` status means this is unconfirmed.
- **Demonstrated cross-tenant data exposure:** Not found in permitted evidence. The design suggests the aggregate owner can read both tenants (verified [T] item), but this is a policy assertion, not an exploitation finding.
- **Exploitable privilege path:** Not identified in permitted evidence. The documented restrictions (NOBYPASSRLS for owner, zero memberships, no password) are designed to prevent privilege escalation, but runtime behavior is unverified.

**Assumptions treated as established facts in previous reports:**
- That `ENABLE ROW LEVEL SECURITY` + `org_isolation` policy on parent hypertables effectively isolates tenants.
- That chunk-level RLS absence is benign because chunks are internal TimescaleDB artifacts.
- That `app_tenant_cagg_owner` not having BYPASSRLS and having no role memberships prevents privilege escalation.
- That direct login refusal (tested in code) implies the role is properly constrained for background-worker use.

None of these are empirically confirmed within the permitted scope; they are design assertions carrying `[T]` (still required) or `[V]` (previously verified) statuses.

### D. Minimum Evidence Required to Resolve A43

A future separately authorized investigation must establish the following:

| Evidence category | Required demonstration |
|---|---|
| **Actual database role attributes and memberships** | `SELECT rolcanlogin, rolsuper, rolbypassrls, rolpassword IS NULL, pg_auth_members` output for `app_tenant_owner` and `app_tenant_cagg_owner`; confirmation of zero memberships and NOBYPASSRLS for cagg owner. |
| **Parent hypertable RLS configuration** | `SELECT polname, polcmd, polroles, polqual, polwithcheck FROM pg_policy WHERE polrelid = 'metric_if'::regclass` (or equivalent hypertable); verification of ENABLE ROW LEVEL SECURITY and the USING/FORCE clauses. |
| **Chunk-level RLS configuration and policies** | Query `pg_policy` for each chunk hypertable/relation; confirmation that no RLS policies exist on chunks (or documentation of any that do). |
| **Aggregate-owner privileges** | Direct privilege checks: `has_table_privilege('app_tenant_cagg_owner', 'public.metric_if', 'SELECT')`, INSERT/UPDATE/DELETE/TRUNCATE denials; materialization ownership verification. |
| **Continuous aggregate definitions and access behavior** | `SELECT view_name, materialization_hypertable_schema, materialization_hypertable_name FROM timescaledb_information.continuous_aggregates`; verification of view ownership and ACL. |
| **Controlled cross-tenant read-isolation tests** | Executed test: connect as `app_tenant_cagg_owner` with `app.current_org` set to Org A, query Org B's data via raw hypertable; confirm results (zero rows or filtered). Repeat with Org B set to Org B. |
| **Negative tests proving one tenant cannot retrieve another tenant's data** | Test as `app_role` or `svc_ingest` with context switching: confirm zero rows for cross-tenant raw queries without proper org_context. |
| **Evidence that the tests execute under the actual relevant identities** | Verification that `SET ROLE app_tenant_cagg_owner` and `SET ROLE app_tenant_owner` produce the claimed privilege behavior; that `current_setting('app.current_org')` returns the expected value during test execution. |

These are requirements for future verification — not permission to perform the checks now.

## 5. Original A43 Concern and Documentary Provenance

**First recorded:** Stage 11 Decision Record (`STAGE_11_DECISION_RECORD.md:20-58`), §1 "Platform amendment: compression vs RLS on hypertables" — documented that plain hypertables accept parent RLS but chunks bypass it (upstream bug), then RLS is enabled after compression policy removal.

**Carried forward:** Stage 12 Verification Plan (`STAGE_12_VERIFICATION_PLAN.md:342-344`) as `A43` — "raw-source RLS policies permit cross-tenant aggregate-owner reads while tenant row visibility remains unchanged; direct raw-chunk access stays aggregate-owner-only because Stage 11 does not propagate RLS to chunks."

**Status across phases:**
- Phase 4A.34: Recorded as UNRESOLVED SECURITY CONCERN in evidence gap handoff.
- Phase 4A.35: Characterized as a static design condition with no original failure recovered; test code demonstrates intended privilege boundaries.
- Phase 4A.36: Audited for traceability; confirmed as properly scoped static evidence.
- Phase 4A.37: Evidence boundary established; A43 remains UNRESOLVED SECURITY CONCERN with clearly defined verification handoff.

## 6. What Is Established by Existing Evidence

1. **Parent hypertable RLS** is ENABLE'd with an `org_isolation` policy using `current_setting('app.current_org')::uuid` as the USING filter (ARCHITECTURE.md:124, STAGE_11_DECISION_RECORD.md:20-58).
2. **Stage 11 does not propagate RLS to chunks** — documented upstream TimescaleDB limitation/carry-forward design decision (STAGE_11_DECISION_RECORD.md:20; STAGE_12_VERIFICATION_PLAN.md:344).
3. **`app_tenant_owner`** is NOLOGIN, owns raw tables, has no aggregate/chunk/checkpoint privileges, receives only view SELECT, password IS NULL, zero role memberships (STAGE_12_VERIFICATION_PLAN.md:282-286, test_12_aggregates.py:228-242).
4. **`app_tenant_cagg_owner`** is LOGIN, dedicated aggregate/background-job owner; cannot be superuser, create databases/roles, replicate, bypass RLS, inherit, or have password; zero role memberships; owns six cagg views and materialization hypertables (STAGE_12_VERIFICATION_PLAN.md:282-286, test_12_aggregates.py:228-242,:261-292).
5. **Verification plan `[T]` items for A43:** "role-specific raw-source RLS policies let the aggregate owner read both tenants for refresh/backfill without tenant membership or BYPASSRLS" — still required, not yet empirically confirmed.
6. **Test code assertions** (test_12_aggregates.py) demonstrate the intended privilege boundaries for both roles at the code-inspection level.

## 7. What Remains Unverified

1. **Actual cross-tenant RLS enforcement** under the identified roles — no permitted evidence directly confirms/denies that the `org_isolation` policy isolates tenants when queried as `app_tenant_cagg_owner` vs. `app_tenant_owner` vs. other roles.
2. **Whether `FORCE` is explicitly set** on the parent hypertable policy (USING-only behavior is documented; FORCE keyword status is unverified).
3. **Chunk-level RLS status** — permitted evidence confirms chunks do NOT have RLS propagated from Stage 11, but no investigation of whether any other RLS mechanism applies at the chunk level.
4. **Background-worker RLS behavior** — no permitted evidence confirms that `app_tenant_cagg_owner` running as a TimescaleDB background worker respects or bypasses RLS policies.
5. **Cross-tenant read isolation test results** — no controlled test in permitted scope proves one tenant cannot retrieve another's raw data under the identified identities.
6. **Whether BYPASSRLS is required or blocked** for the aggregate owner to read raw data — the verification plan item is `[T]` (still required), meaning unconfirmed.

## 8. Unverified Assumptions (Previously Treated as Established)

- Parent RLS + `org_isolation` policy effectively isolates tenants at the query level.
- Chunk-level RLS absence is benign because chunks are internal artifacts.
- `app_tenant_cagg_owner` with no BYPASSRLS and no role memberships cannot escalate privileges.
- Direct login refusal (test code) implies the role is properly constrained for background-worker use.
- The `current_setting('app.current_org')` function returns the expected org_id during test execution.

All of the above are design assertions carrying `[T]` (still required) or `[V]` (previously verified) statuses in the verification plan; none are empirically confirmed within the permitted inspection scope.

## 9. Minimum Requirements for a Future Empirical Security Verification

A future separately authorized investigation must include, at minimum:

1. **Role attribute verification** — actual PostgreSQL `pg_roles` output for both `app_tenant_owner` and `app_tenant_cagg_owner` (LOGIN/NOLOGIN, BYPASSRLS, password, memberships).
2. **Parent hypertable RLS configuration** — `pg_policy` output showing the policy definition, USING/FORCE clauses, and tested query behavior under each role.
3. **Chunk-level RLS verification** — `pg_policy` query on each chunk hypertable; documentation of absence or presence of RLS.
4. **Cross-tenant read test** — controlled query as `app_tenant_cagg_owner` with `app.current_Org` set to Org A, then Org B; confirmation of data visibility/denial.
5. **Negative access test** — query as `app_role`, `svc_ingest`, `nms_auth` with and without context; confirmation of zero rows for cross-tenant raw queries.
6. **Background-worker execution identity** — verification that scheduled refresh jobs execute under `app_tenant_cagg_owner` and that RLS is active/behaves as expected during job run.
7. **Test pass/fail criteria** — explicit criteria for each of the `[T]` items in the verification plan, particularly A43 through A45.

These requirements are for a future verification exercise only. No execution authorization is granted by this phase.

## 10. Authorization Boundaries (Explicit)

This phase **does not authorize**:
- Any database operations (SQL execution, role creation/modification, RLS policy changes).
- Docker/Compose container startup or runtime interactions.
- Migration execution or source-code inspection beyond permitted documentation.
- Runtime testing or empirical security verification.
- Any action that would modify the PostgreSQL instance, container state, or project artifacts.
- Expansion of the R-PROV-01 authorization boundary.

**Authorization is strictly limited to:** Read-only documentation inspection and creation of this single Markdown report.

## 11. Confirmation of No Operations

- `git diff --check`: Clean (no whitespace errors introduced during this phase).
- `git status --short`: Only pre-existing tracked file modifications + 3 new untracked documentation files (PHASE_4A_34, PHASE_4A_35, PHASE_4A_36 previously created; PHASE_4A_37 is the new file being created).
- No `git commit`, `git reset`, `git checkout`, `git stash`, or `git clean` operations performed during this phase.
- No test execution (`python3 ... test_*.py`).
- No SQL against PostgreSQL.
- No Docker/Compose commands.
- No migrations executed.
- No source code, test, documentation, or configuration files modified (the new .md file is an untracked addition; no existing files were edited or deleted).
- No secrets, credentials, or environment-variable values accessed or revealed.

## 12. Final Status

A43 remains **UNRESOLVED SECURITY CONCERN** with a traceable evidence boundary.

The original concern — "raw-source RLS policies permit cross-tenant aggregate-owner reads while tenant row visibility remains unchanged; direct raw-chunk access stays aggregate-owner-only because Stage 11 does not propagate RLS to chunks" — is documented but not empirically confirmed.

A clearly defined verification handoff exists: future investigation must include the minimum evidence requirements listed in Section 9 to move A43 from `[T]` (still required) to `[V]` (previously verified).

**Completion criterion:** A43 has a traceable evidence boundary and a clearly defined verification handoff. A43 remains UNRESOLVED SECURITY CONCERN unless direct evidence supports a different status. No implementation or runtime authorization is granted.