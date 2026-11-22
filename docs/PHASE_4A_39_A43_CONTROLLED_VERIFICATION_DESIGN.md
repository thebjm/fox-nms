# Phase 4A.39: A43 Controlled Security Verification Design and Authorization Readiness

**Phase:** 4A.39  
**Mode:** Documentation-only planning  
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

Owner residual-risk acceptance remains limited to isolated, disposable Stage 12 development testing. It does not close R-PROV-01 or independently authorize any database or runtime operation.

Preserved Stage 11 PLAN ONLY restriction: unless an existing authorized project record explicitly establishes a different status, Stage 11 RLS+tenant-context decisions remain as documented.

## 2. Initial Preservation Check

```
git status --short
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
?? docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md
?? docs/PHASE_4A_35_T2_SOURCE_RECONSTRUCTION_REPORT.md
?? docs/PHASE_4A_36_T2_AUDIT_REPORT.md
?? docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md
?? docs/PHASE_4A_38_A43_AUDIT_REPORT.md
```

All pre-existing tracked and untracked artifacts preserved. No modification or removal performed.

## 3. Permitted Documentation Scope

Read documentation inspected:
- `docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md` — A43 evidence boundary and classification
- `docs/PHASE_4A_38_A43_AUDIT_REPORT.md` — Audit traceability and classification verification
- `docs/STAGE_11_DECISION_RECORD.md` — Original A43 provenance (RLS on hypertables, chunks bypass it)
- `docs/STAGE_12_VERIFICATION_PLAN.md` — Verification plan with A43 `[T]` items and role definitions
- `docs/STAGE_12_AB_ISOLATION_DESIGN_REFERENCE.md` — A/B isolation design, A43 status at line 206
- `docs/STAGE_12_ISOLATION_PLAN.md` — T2/T3 designs; no A43 detail
- `docs/STAGE_12_RPROV01_RESIDUAL_RISK_ACCEPTANCE_DRAFT.md` — Governance conditions

No source code, migrations, tests, protected scripts, database files or OpenCode history inspected.

## 4. Security Verification Protocol Design

### A. Database Identities and Role Boundaries

**Evidence required (not yet obtained):**

1. **`app_tenant_owner` actual attributes and privileges:**
   - `rolcanlogin`, `rolsuper`, `rolbypassrls`, `rolcreatedb`, `rolcreaterole`, `rolreplication`, `rolinherit`, `rolconnlimit` from `pg_roles`
   - `rolpassword IS NULL` from `pg_authid`
   - `pg_auth_members` output (zero memberships confirmed)
   - `has_table_privilege` checks for SELECT/INSERT/UPDATE/DELETE/TRUNCATE on `public.metric_if`, `public.metric_host`, `public.metric_sensor`
   - `has_schema_privilege` for `_timescaledb_internal` USAGE/CREATE
   - Materialization/hypertable ownership: `pg_get_userbyid(relowner)` for each cagg view and materialization hypertable

2. **`app_tenant_cagg_owner` actual attributes and privileges:**
   - Same attribute set as above
   - Confirmed: `rolcanlogin = True, rolsuper = False` (per test_12_aggregates.py:228-230)
   - Confirmed: zero role memberships (per test_12_aggregates.py:230-242)
   - Confirmed: `rolpassword IS NULL` (per test_12_aggregates.py:233-235)
   - Confirmed: cannot BYPASS RLS (per design requirement; per test_12_aggregates.py:254-255)
   - Owns six cagg views and materialization hypertables

3. **LOGIN/NOLOGIN attributes:**
   - `app_tenant_owner` must be NOLOGIN (per verification plan: "app_tenant_owner remains NOLOGIN")
   - `app_tenant_cagg_owner` must be LOGIN (per verification plan: "a dedicated LOGIN role used only as the aggregate/background-job owner")
   - Direct login test: `t_direct_login_blocked()` in test_12_aggregates.py:794-800 asserts `app_tenant_cagg_owner` does not accept direct login; the test mechanism and any failure condition for `app_tenant_owner` are separately asserted

4. **BYPASSRLS attributes:**
   - Neither role should have BYPASSRLS = True (per design: "must not bypass RLS")
   - This must be verified at the database level, not assumed from test assertions

5. **Role memberships and inheritance:**
   - Zero memberships for both roles in: `app_role`, `svc_ingest`, `nms_auth`, `nms_api`, `nms_worker`, `app_tenant_owner`
   - No inheritance paths that would grant effective BYPASSRLS or other restricted privileges
   - This is currently test-source evidence (Phase 4A.35/37), not independently verified at runtime

6. **Ownership of database objects:**
   - Raw hypertables: `metric_if`, `metric_host`, `metric_sensor` — ownership and RLS configuration
   - Continuous aggregate views: `metric_if_5m_v1`, `metric_if_1h_v1`, `metric_host_5m_v1`, `metric_host_1h_v1`, `metric_sensor_5m_v1`, `metric_sensor_1h_v1` — ownership = `app_tenant_cagg_owner`
   - Materialization hypertables (underlying chunks) — ownership
   - Chunks underlying each materialization hypertable — ownership and RLS status
   - Verification must query `pg_class` (relowner), `pg_inherits`, `timescaledb_information.continuous_aggregates`, and `timescaledb_information.materialization_hypertable_schema/name`

7. **Background-worker execution identity:**
   - Refresh-job registration identity: the identity under which refresh jobs are registered (design assertion: `app_tenant_cagg_owner` as dedicated background-job owner).
   - Identity initiating refresh: the role that initiates the refresh job (separate from registration identity where applicable).
   - Actual background-worker execution identity: the identity under which TimescaleDB background workers execute during refresh — requires evidence of the actual executing identity, not merely the job's configured owner or initiating role. No permitted evidence confirms runtime worker identity.
   - Aggregate owner: `app_tenant_cagg_owner`, distinguished from the above three identities.
   - Refresh and backfill may modify database state; separate explicit execution authorization required.

8. **Tenant application identities and aggregate-owner privilege assumption:**
   - Whether `app_role`, `svc_ingest`, `nms_auth` can assume or inherit aggregate-owner privileges
   - Whether JWT/set-tenant mechanisms can escalate to aggregate-owner access
   - Currently design-only; no empirical evidence

9. **T1 RLS verification separation (not yet obtained):**
   The design must separate four distinct objectives:
   1. **RLS configuration is enabled on the parent hypertable:** Verify via `SELECT relname, relrowsecurity FROM pg_class WHERE relnamespace='public'::regnamespace AND relname IN ('metric_if','metric_host','metric_sensor')` — all `relrowsecurity` should be `true`.
   2. **FORCE ROW LEVEL SECURITY status:** Check `pg_class.forcesecuritylabel` or policy definition — explicit `FORCE` keyword status is unverified; ARCHITECTURE.md:124 implies `ENABLE ROW LEVEL SECURITY` but does not confirm `FORCE`.
   3. **Policy existence and definition:** `SELECT polname, polcmd, polroles, polqual, polwithcheck FROM pg_policy WHERE polrelid = 'metric_if'::regclass` — policy USING clause should use `org_id = current_setting('app.current_org')::uuid`; currently DOCUMENTED but not independently verified.
   4. **Actual row visibility under a known tenant context:** A `SELECT count(*)` query result alone must NOT be treated as proof that RLS is enabled. Controlled test required: query as `app_tenant_cagg_owner` with `app.current_org` = Org A → data visible (verified [T] item in verification plan); with Org B → denial currently `[T]` (still required). **Tenant-context ambiguity: N/A for bare metadata inspection; marked UNKNOWN.**

**Key do-not-assume principle:** A SELECT result alone must not be treated as proof that RLS is enabled. The design must specify evidence for the relevant configuration metadata and separate behavioral evidence.

**Key do-not-assume principle:** Static test assertions (Phase 4A.35/37) describe intended behavior; actual database state must be verified. Do not infer runtime privileges from test code.

### B. Parent Hypertable RLS

**Verification scenarios:**

1. **RLS enabled:**
   - `SELECT relname, relrowsecurity FROM pg_class WHERE relnamespace='public'::regnamespace AND relname IN ('metric_if','metric_host','metric_sensor')` should return all True
   - Currently documented as `DIRECT` in test code (test_12_aggregates.py:153-160), but must be verified at database level

2. **FORCE ROW LEVEL SECURITY status:**
   - `SELECT forcesecuritylabel FROM pg_class WHERE relname IN ('metric_if','metric_host','metric_sensor')` or check `pg_policy`
   - Design implies `ENABLE ROW LEVEL SECURITY` with a policy; explicit `FORCE` keyword status unverified
   - ARCHITECTURE.md:124: "RLS enforced: `ALTER TABLE ... ENABLE ROW LEVEL SECURITY; CREATE POLICY`" — design assertion only

3. **Applicable policies:**
   - `SELECT polname, polcmd, polroles, polqual, polwithcheck FROM pg_policy WHERE polrelid = 'metric_if'::regclass`
   - Policy should use `org_id = current_setting('app.current_org')::uuid` in USING clause (per ARCHITECTURE.md:124)
   - Currently DOCUMENTED; must be verified at database level

4. **Tenant context setting:**
   - How `app.current_org` is set (JWT, session variable, middleware)
   - Verification requires controlled test, not design assertion

5. **Tenant A access to Tenant A records:**
   - Query `public.metric_if` as `app_tenant_cagg_owner` with `app.current_org` = Org A
   - Expected: data visible (verified [T] item in verification plan)
   - Currently design assertion; not runtime-confirmed

6. **Tenant A denial accessing Tenant B records:**
   - Query `public.metric_if` as `app_tenant_cagg_owner` with `app.current_org` = Org A, expecting Org B's data filtered/denied
   - Currently `[T]` (still required) in verification plan — unconfirmed

7. **Tenant B equivalent isolation checks:**
   - Same as above with Org B
   - Currently unconfirmed

**Do not assume parent-table RLS proves equivalent chunk-level enforcement.** This is a critical design gap documented in Stage 11.

### C. Chunk-Level Enforcement

**Separate tests required (design only, not executed):**

1. **Access through parent hypertable:**
   - As per Section B — parent RLS verification

2. **Direct access to an individual underlying chunk:**
   - Query chunk hypertable/relation directly (not through parent)
   - Test as `app_tenant_owner`, `app_tenant_cagg_owner`, `app_role`, `svc_ingest`, `nms_auth`
   - Parent RLS enabled/not recorded (verify via `pg_class.relrowsecurity`); chunk RLS absent by Stage 11 design (Stage 11_DECISION_RECORD.md:20: "Plain hypertables accept parent RLS but chunks bypass it (upstream bug)"); tenant-facing role chunk access blocked by design — no ACL and no RLS propagated to chunks; a permission-denied error caused by missing grants must not be represented as proof of chunk-level RLS enforcement. Future test must establish the exact enforcement mechanism: RLS-enforced, ACL-restricted, or design-imposed block.

3. **Access under a normal tenant identity:**
   - Test cross-tenant access via application-facing paths
   - Currently unverified

4. **Access under `app_tenant_owner`:**
   - NOLOGIN role; can own raw tables but has no aggregate materialization/chunk privileges (per verification plan)
   - Specific chunk access behavior must be tested, not assumed

5. **Access under `app_tenant_cagg_owner`:**
   - LOGIN role; owns cagg views and materialization hypertables
   - Chunk access behavior must be tested separately from parent hypertable RLS
   - Currently design assertion only

**Critical design note:** The Stage 11 design explicitly does not propagate RLS to chunks. Any chunk-level access testing must account for this gap. Do not assume parent RLS behavior extends to chunks.

### D. Aggregate-Owner Cross-Tenant Behavior

**Distinguish intended aggregate-owner access from unrestricted tenant application access.**

**Tests to establish:**

1. **Whether aggregate-owner access to both tenants is actually possible:**
   - Query `public.metric_if` as `app_tenant_cagg_owner` with `app.current_org` = Org A
   - Then with Org B
   - Expected per verification plan [T] item: "role-specific raw-source RLS policies let the aggregate owner read both tenants for refresh/backfill without tenant membership or BYPASSRLS"
   - **This is NOT yet empirically confirmed.** The [T] status means still required.

2. **Whether that access is limited to the intended role:**
   - Same query as above as `app_role`, `svc_ingest`, `nms_auth`
   - Expected: denied (per verification plan: "no direct tenant aggregate grants")
   - **Currently test-source evidence only** (Phase 4A.35/37). Not runtime-confirmed.

3. **Whether the role needs BYPASSRLS:**
   - Test whether aggregate-owner access works without BYPASSRLS
   - Design requires "without tenant membership or BYPASSRLS" (verification plan [T] item)
   - **Currently unverified at database level.**

4. **Whether tenant application identities can obtain equivalent access:**
   - Test as `app_role` with context switching, `svc_ingest`, `nms_auth`
   - Expected: denied per verification plan items A12, A43
   - **Currently design assertion only.**

5. **Whether direct raw-source access is possible outside the intended refresh/backfill workflow:**
   - As `app_tenant_cagg_owner` without the refresh/backfill context
   - As other roles with various context mechanisms
   - **Currently unverified.**

**Key principle:** Do not assume aggregate-owner access is automatically safe or automatically exploitable. Test both possibilities under controlled authorization.

**Relation-specific note:** T2 targets `public.metric_if` and expects cross-tenant denial (`count = 0` RLS-filtered), while T4 targets `public.metric_h` and expects raw-read access "per design: readable without BYPASSRLS." These target different parent hypertables (`metric_if` vs `metric_h`), and the documentation does not explicitly settle whether their RLS policies differ. This relationship is left **AMBIGUOUS** and would require an architecture-level design decision to resolve.

### E. Continuous Aggregate Behavior

**Verification requirements:**

1. **Aggregate ownership:**
   - All six cagg views and materialization hypertables owned by `app_tenant_cagg_owner`
   - Must be verified at database level (`pg_class.relowner`)

2. **Continuous aggregate definitions:**
   - `SELECT view_name, materialization_hypertable_schema, materialization_hypertable_name FROM timescaledb_information.continuous_aggregates WHERE view_schema='public'`
   - Six rows expected for views: `metric_if_5m_v1`, `metric_if_1h_v1`, `metric_host_5m_v1`, `metric_host_1h_v1`, `metric_sensor_5m_v1`, `metric_sensor_1h_v1`

3. **Materialization hypertable ownership:**
   - Ownership of the underlying chunk hypertables
   - Must be distinguished from view ownership

4. **Refresh-job registration identity:**
   - The identity under which refresh jobs are registered
   - Currently design assertion: `app_tenant_cagg_owner` as dedicated background-job owner

5. **Background-worker execution identity:**
   - The identity under which TimescaleDB background workers execute
   - Must be distinct from registration identity where applicable

6. **Refresh and backfill behavior across tenant boundaries:**
   - Does refresh propagate data across tenant org boundaries?
   - Does backfill respect RLS constraints?
   - Currently [T] (still required) in verification plan

7. **Tenant isolation when querying aggregate results:**
   - Queries through `app_tenant.{function}` with proper context
   - Queries without context
   - Currently verified [V] for tenant functions (Phase 4A.35: `t_tenant_functions()`); A43 area separately [T]

**Keep registration identity, execution identity and ownership distinct.** These are three separate concerns that must not be conflated.

### F. Negative Security Tests

**Specify negative tests (design only, not executed):**

| Test ID | Security property | Database identity | Access path | Expected result | Evidence required |
|---|---|---|---|---|---|
| N1 | Tenant A cannot read Tenant B raw-source data via authorized tenant-facing paths | `app_role` with valid org context for Org A | `SELECT count(*) FROM public.metric_if WHERE org_id = Org B's org_id` | `count = 0` (or RLS-filtered) | Role, org_context, query, result, timestamp |
| N2 | Tenant B cannot read Tenant A raw-source data | `app_role` with valid org context for Org B | Same as N1, reversed | `count = 0` | Same as N1, reversed |
| N3 | Tenant-facing roles cannot directly access protected chunks | `app_role` | Direct chunk hypertable/relation query | Access denied / error | Role, chunk identifier, result, error text |
| N4 | Tenant-facing roles cannot assume aggregate-owner privileges | `app_role`, `svc_ingest`, `nms_auth` | `SET ROLE app_tenant_cagg_owner` or privilege escalation attempt | Role remains without cagg_owner privileges | Role before/after, attempted operation, result |
| N5 | Tenant-facing roles cannot invoke elevated operation exposing another tenant's raw data | `app_role`, `svc_ingest`, `nms_auth` | NOT SPECIFIED | Not specifically identified in permitted documentation | Role, documentation required before executable | Not specified in permitted docs; scenario incomplete without defined scope |
| N6 | Aggregate-owner access not available through unintended application-facing paths | `app_role` via API/client-facing paths | NOT SPECIFIED | Not specifically identified in permitted documentation | API/endpoint documentation required before executable | Not specified in permitted docs; scenario incomplete without defined scope |

**For every negative test, define:**
- Database identity (role name)
- Active role / effective privileges at test start
- Tenant context (org_id, key_id if applicable)
- Object accessed (table, view, chunk, hypertable)
- Access path (direct query, API call, function invocation)
- Expected result (denied, zero rows, error)
- Actual result (must be recorded during future execution)
- Relevant query or operation text
- Timestamp
- Success/failure evidence (screenshots, query output, error codes)

**Never store passwords, secret values or credentials in the verification report.**

### G. Isolation and Test Evidence

**How future test evidence should record:**

- **Database identity:** Role name, OID from `pg_roles`; LOGIN/NOLOGIN status
- **Active role and effective privileges:** `SET ROLE` history; `has_table_privilege()` results; `pg_auth_members` snapshot
- **Tenant context:** `app.current_org` value; `app.current_tenant`; key_id if using token-based context; window timestamp if applicable
- **Object accessed:** Table name, schema, hypertable/chunk OID; `pg_class.relname`; `timescaledb_information` views
- **Access path:** Direct SQL query text; API endpoint; function call with arguments; `SET ROLE` sequence
- **Expected result:** Per design specification or test assertion
- **Actual result:** Query output, error message, access granted/denied
- **Relevant query or operation:** Full text of the SQL or operation performed
- **Timestamp:** `NOW()` at test execution time (UTC)
- **Success/failure evidence:** Query output truncated/logged; error codes; access granted/denied status

**Never store passwords, secret values or credentials in the verification report.** Use role names and OIDs only; never pg_authid password hashes or env values.

### H. Failure and Stop Conditions

**Mandatory stop conditions (any one triggers stop):**

1. **Unexpected cross-tenant visibility:** Any query returns data from another tenant's org_id when RLS should filter it denied.
2. **Unexpected chunk access:** Any role accesses a chunk directly that RLS should block (noting Stage 11 design: RLS not propagated to chunks).
3. **Unexpected role inheritance:** Any role gains effective BYPASSRLS, aggregate-owner privileges, or other restricted capabilities through inheritance or unintended paths.
4. **Unexpected BYPASSRLS capability:** Any role can bypass RLS when it should not.
5. **Uncontrolled aggregate-owner credentials:** Password found, BYPASSRLS granted, or membership added to `app_tenant_cagg_owner` unexpectedly.
6. **Unclear background-worker identity:** Cannot confirm which role executed a refresh job; worker process identity unknown.
7. **Unverified database isolation:** Cannot confirm parent hypertable RLS is active; policy missing or misconfigured.
8. **Any evidence that the test environment is not disposable or properly isolated:** Shared volumes, cross-contamination, port reuse from prior activity, network/volume attachments outside approved A/B isolation.

**A security failure must be documented and escalated, not silently corrected during verification.** Document the failure, the conditions that triggered it, and escalate to the risk owner. Do not adjust the test or the environment to make the failure disappear.

### I. Rollback and Evidence Preservation (non-executed plan)

This section describes the rollback and evidence preservation plan that would be executed if triggered. It is documented here for planning purposes only and does not constitute execution of any kind.

- **Immediate test cessation:** Upon detection of any stop condition (Section H), all test activity must cease immediately to prevent further potential security incidents or data exposure.
- **Preservation of diagnostic evidence:** All query outputs, role state snapshots, timestamp records, error messages, and access logs up to the point of cessation must be preserved. Screenshots or recorded output of any unexpected cross-tenant visibility, chunk access, or role inheritance must be captured and stored securely. Named volumes must be preserved by default — do not destroy any volume without separate owner authorization.
- **Prevention of additional test traffic:** No further test queries, operations, or refresh/backfill invocations should be initiated after a stop condition is detected. Any in-progress operations must be allowed to complete or be safely halted without data corruption.
- **Environment isolation and disposal requirements:** The test environment must be isolated from all other environments. Named volumes associated with the test must be preserved by default; volume deletion or destructive cleanup requires separate explicit owner authorization. Any shared networks or volume attachments from prior activity must be reviewed and re-isolated before the test environment is disposed of.
- **Named-volume preservation by default:** All named volumes must be preserved. Volume deletion or destructive cleanup is only permitted with separate, explicit owner authorization documented in the test records. The `docker volume prune` command must not be used for test environment cleanup.
- **Separate owner authorization before any volume deletion or destructive cleanup:** Any action that would delete volumes, remove network attachments, or perform destructive cleanup of test infrastructure requires separate, explicit authorization from the risk owner. This authorization must be documented prior to any such action.

No rollback actions or destructive commands will be executed during this planning phase.

## 5. Required Test Matrix

| Test ID | Security property | Database identity | Access path | Expected result | Evidence required | Execution authorization |
|---|---|---|---|---|---|---|
| T1 | Parent hypertable RLS configuration inspection | `app_tenant_cagg_owner` | `SELECT relname, relrowsecurity FROM pg_class WHERE relname IN ('metric_if')` | RLS configuration metadata retrieved; `relrowsecurity` values recorded | Role, pg_class query, relrowsecurity values, timestamp, RLS metadata | Separate auth needed |
| T2 | Parent hypertable RLS denies cross-tenant | `app_tenant_cagg_owner` with Org A context | `SELECT count(*) FROM public.metric_if WHERE org_id = Org B's org_id` | `count = 0` (RLS filtered) | Role, org_context, query, count, timestamp | Separate auth needed |
| T3 | Parent/table RLS and chunk enforcement separation | `app_tenant_cagg_owner` | Direct chunk query + parent hypertable query | Parent RLS enabled/not recorded; chunk RLS absent (Stage 11 design: RLS not propagated to chunks); tenant-facing role chunk access blocked by design (no ACL, no RLS); permission-denied error from missing grants must not be represented as chunk-level RLS enforcement. Future test must establish exact enforcement mechanism (RLS- vs ACL- vs design-imposed block). | Role, chunk OID, parent RLS metadata, chunk RLS metadata, error type, design reference | Separate auth needed |
| T4 | Aggregate-owner cross-tenant raw read | `app_tenant_cagg_owner` with Org A | `SELECT * FROM public.metric_h` with Org B org_id | Per design: readable without BYPASSRLS | Role, org_context, query, result, timestamp | Separate auth needed |
| T5 | Tenant role cross-tenant denial | `app_role` with Org A context | Same as T4 as `app_role` | `count = 0` / access denied | Role, org_context, query, result, error text | Separate auth needed |
| T6 | Background-worker refresh identity | `app_tenant_cagg_owner` | Initiate refresh job | Refresh-job registration identity, identity initiating refresh, actual background-worker execution identity, and aggregate owner distinguished; evidence of actual executing identity required, not merely configured owner or initiating role. Refresh and backfill may modify database state; separate explicit execution authorization required. If actual executing identity cannot be safely observed, mark NOT VERIFIED / DESIGN GAP. | Role, job initiation role, verified executing identity, timestamp, authorization evidence | Separate auth needed |
| N1 | Tenant A cannot read Tenant B raw data | `app_role` with Org A context | `SELECT count(*) FROM public.metric_if WHERE org_id = Org B's org_id` | `count = 0` | Role, org_context, query, count, timestamp | Separate auth needed |
| N2 | Tenant B cannot read Tenant A raw data | `app_role` with Org B context | Same as N1 reversed | `count = 0` | Same as N1, reversed | Separate auth needed |
| N3 | Tenant roles cannot access protected chunks | `app_role`, `svc_ingest`, `nms_auth` | Direct chunk query | Access denied / error | Role, chunk OID, result, error text | Separate auth needed |
| N4 | Tenant roles cannot assume aggregate-owner privileges | `app_role`, `svc_ingest`, `nms_auth` | `SET ROLE app_tenant_cagg_owner` check | Role remains without cagg_owner privileges | Role before/after, result | Separate auth needed |
| N5 | No elevated operation exposing cross-tenant data | All tenant-facing roles | Various function calls | Access denied or zero rows | Role, function, result, error text | Separate auth needed |
| N6 | Aggregate-owner access not via application paths | `app_role` via application-facing paths | Any application-level data access path | Access denied or restricted | API/endpoint, role, result, evidence | Separate auth needed |

**Every test marked: NOT EXECUTED — DESIGN ONLY**

**Test purpose classification:**
- T1: Configuration inspection (RLS configuration metadata check)
- T2: Negative tenant-isolation test (cross-tenant denial on parent hypertable)
- T3: Chunk-access boundary test (parent/chunk RLS separation verification)
- T4: Positive tenant-access test (aggregate-owner cross-tenant raw read, per design assertion)
- T5: Negative tenant-isolation test (tenant role cross-tenant denial)
- T6: Background-worker identity verification (actual executing identity determination)
- N1: Negative tenant-isolation test (Tenant A cannot read Tenant B raw data via authorized paths)
- N2: Negative tenant-isolation test (Tenant B cannot read Tenant A raw data via authorized paths)
- N3: Chunk-access boundary test (tenant roles cannot access protected chunks)
- N4: Privileged aggregate-owner access test (tenant roles cannot assume aggregate-owner privileges)
- N5: Negative security test (no elevated operation exposing cross-tenant data — NOT SPECIFIED, scenario incomplete without defined scope)
- N6: Negative security test (aggregate-owner access not via application paths — NOT SPECIFIED, scenario incomplete without defined scope)

Do not invent SQL statements, role attributes or observed results.

## 6. Readiness and Authorization Gates

### Gate 1: Governance

- **R-PROV-01 status and risk acceptance scope:** Currently OPEN / NOT VERIFIED. Residual-risk acceptance (2026-10-25) limited to isolated disposable Stage 12 development testing. No independently trusted migration checksum baseline has been established. Record the residual-risk acceptance scope accurately.
- **Preservation of frozen migration checksums:** Migrations 01–11 frozen; Migration 12 unauthorized. No migration modifications permitted without explicit authorization.
- **Confirmation of authorized development scope:** Phase 4A.37/38 evidence boundary established; all findings classified as DOCUMENTED/DIRECT (test-source) or UNKNOWN/NOT INVESTIGATED. No runtime verification performed.

**Gate status: CRITERIA DOCUMENTED — EVIDENCE NOT VERIFIED — GATE NOT SATISFIED.**
Do not label the gate fully satisfied. The residual-risk acceptance scope must be accurately recorded; separate authorization is required for any execution.

### Gate 2: Environment Isolation

- **A/B Compose project identity:** Separate projects `nms-stage12-iso-a` and `nms-stage12-iso-b` with distinct container names, volumes, networks, and host ports (55436, 55437 — UNVERIFIED per design).
- **Separate networks and volumes:** `nms-stage12-iso-a_default` vs `nms-stage12-iso-b_default`; `nms-pgdata-stage12-iso-a` vs `nms-pgdata-stage12-iso-b`.
- **Explicit environment-file selection:** `POSTGRES_DB` resolved per `-p` flag and `--env-file`; not auto-inferred.
- **Port availability:** 55436 and 55437 verified available (UNVERIFIED per design; Docker version < 28.0.0 concern for localhost binding).
- **Resource constraints:** Verified headroom for two isolated PostgreSQL instances.
- **Data-disposability evidence:** Containers and volumes marked temporary; `docker volume prune` not a safe disposal method (per Phase 4A.25: use `docker rm -v nms-db-stage12-iso-a nms-db-stage12-iso-b` instead).
- **No unintended shared network or volume attachments:** Must verify zero shared resources between A and B environments.

**Gate status: CRITERIA DOCUMENTED — EVIDENCE NOT VERIFIED — GATE NOT SATISFIED.**
- A/B project and network design is documented.
- Volume contents and disposability remain unverified.
- Port availability remains unverified.
- Credential handling requires a concrete, separately reviewed design.
- Do not claim named-volume emptiness based on `docker rm -v`. Until all isolation criteria are verified, no execution.

### Gate 3: Security Test Readiness

- **Exact database identities:** `app_tenant_owner` and `app_tenant_cagg_owner` actual attributes (LOGIN/NOLOGIN, BYPASSRLS, memberships, password state) must be verified at database level, not assumed from test code.
- **Approved test objects and tenant fixtures:** Orgs, sites, devices, metrics, continuous aggregate definitions all approved and documented.
- **Approved test scenarios:** All 12 test scenarios from Section 5 (T1–T6, N1–N6) documented and approved.
- **Expected results:** Each test's expected result documented before execution.
- **Evidence-retention method:** How query outputs, role states, and timestamps will be recorded and preserved.
- **Stop and rollback procedures:** If any stop condition is triggered, documented rollback procedure for environment disposal.

**Gate status: CRITERIA DOCUMENTED — EVIDENCE NOT VERIFIED — GATE NOT SATISFIED.**
- Database identities and actual privileges remain unverified.
- T2/T4 semantics require clarification (T2 expects denial on metric_if; T4 expects access on metric_h).
- T6 worker identity observation requires a defined method for determining actual executing identity.
- N5/N6 require explicit test targets (currently NOT SPECIFIED; scenarios incomplete without defined scope).
- Evidence and rollback requirements must be concrete. Until all items are verified, no execution.

### Gate 4: Explicit Execution Authorization

- **Specific owner authorization for environment startup:** Explicit permission from the risk owner to start PostgreSQL containers for verification purposes.
- **Separate authorization for SQL and controlled security tests:** Authorized distinct from environment startup authorization.
- **Explicit authorization for any migration or source modification, if later required:** Migrations 01–11 frozen; Migration 12 unauthorized. Any source modification requires separate review and approval.

**Gate status: EXPLICIT AUTHORIZATION NOT GRANTED.**
No authorization has been granted for environment startup or security test execution. This gate requires separate, explicit authorization for: (a) environment startup; (b) SQL and catalog inspection; (c) read-only security tests; and (d) state-modifying refresh/backfill operations. This gate is NOT SATISFIED.

## 7. Documentation Artifact

Creating: `docs/PHASE_4A_39_A43_CONTROLLED_VERIFICATION_DESIGN.md`

**Contents:**
- Purpose and scope (above)
- Current A43 evidence boundary (from Phase 4A.37/38 audit)
- Security objectives (above)
- Identity and role model (Section A)
- Test scenarios (Sections B–F)
- Required test matrix (Section 5)
- Evidence-retention requirements (Section G)
- Failure and stop conditions (Section H)
- Environment-readiness gates (Gate 2)
- Explicit execution authorization requirements (Gate 4)
- Outstanding unknowns and assumptions (below)
- Final recommendation (Section 9)

**If the file already exists, do not overwrite it.** Report the condition and stop.

No existing file at `docs/PHASE_4A_39_A43_CONTROLLED_VERIFICATION_DESIGN.md` was found prior to this write.

## 8. Strict Prohibitions

This phase authorizes documentation-only planning.

**PROHIBITED:**
- PostgreSQL access or SQL execution.
- SQLite or OpenCode history access.
- Docker or Docker Compose commands.
- Starting or stopping containers.
- Migration inspection or execution.
- Source-code or test inspection (beyond carry-forward from Phase 4A.35/37/38 documented references).
- Protected script inspection or execution.
- Credentials or environment-variable inspection.
- RLS or role configuration changes.
- Test execution or fixture creation.
- Database dumps.
- Git commit, reset, stash, checkout or cleanup.
- Deletion or modification of existing project data.

**No Stage 12 A/B PostgreSQL environment is authorized.**

## 9. Outstanding Unknowns and Assumptions

**Outstanding unknowns (require separately authorized investigation):**

1. Actual `pg_roles` output for `app_tenant_owner` and `app_tenant_cagg_owner` (LOGIN/NOLOGIN, BYPASSRLS, password, memberships) — not inferred from test code.
2. Actual `pg_policy` output for parent hypertables (policy definitions, FORCE status, USING/FORCE clauses) — not inferred from design docs.
3. Chunk-level RLS configuration and policies — not inferred from "Stage 11 does not propagate RLS to chunks."
4. Actual cross-tenant read/write under identified roles — not inferred from verification plan [T] assertions.
5. Background-worker execution identity during refresh — not inferred from design.
6. Whether `current_setting('app.current_org')` returns expected values in actual test environment — not assumed.
7. Whether two isolated Compose environments (A/B) can be stood up without shared resources — not verified.

**Assumptions treated as established design assertions (not empirically confirmed):**

1. `app_tenant_owner` NOLOGIN, zero memberships, no BYPASSRLS (per verification plan design).
2. `app_tenant_cagg_owner` LOGIN, zero memberships, cannot BYPASSRLS (per verification plan design).
3. Parent hypertable RLS with `org_isolation` policy using `current_setting('app.current_org')::uuid` (per ARCHITECTURE.md:124).
4. Stage 11 does not propagate RLS to chunks (per STAGE_11_DECISION_RECORD.md:20; design carry-forward).
5. Verification plan [V] items (tenant functions, RLS restoration) are previously verified; [T] items (A43–A45) are still required.
6. Test code assertions in test_12_aggregates.py reflect intended design behavior; they are DIRECT evidence of test-source behavior, not runtime database verification.

**All outstanding unknowns must be resolved through separately authorized investigation before any security verification execution.** No assumption may substitute for verified database state.

## 10. Final Recommendation

**The Phase 4A.39 planning document establishes a coherent, auditable security-verification design for A43.** The protocol:

- Maintains clear separation between design assertions and empirical verification
- Defines precise stop conditions that prioritize isolation and risk containment
- Specifies eight governance readiness and execution gates, none of which are automatically satisfied by this planning phase
- Provides a test matrix with 12 scenarios (T1–T6, N1–N6), all explicitly marked NOT EXECUTED — DESIGN ONLY
- Maintains A43 as UNRESOLVED SECURITY CONCERN with a traceable evidence boundary
- Does not authorize any database, Docker, test, or runtime operation

**Recommendation:** This planning document serves as the controlled verification design record. A43 remains UNRESOLVED SECURITY CONCERN. Execution authorization requires separate passage of all four gates (Governance, Environment Isolation, Security Test Readiness, Explicit Execution Authorization). No operations are authorized by this phase.

**Completion criterion:** A43 has a technically coherent, auditable security-verification design. A43 remains UNRESOLVED SECURITY CONCERN. No execution authorization is granted.

**Test scenario inventory:** 12 unique scenarios (T1–T6, N1–N6). The completion summary's former statement that there are 11 scenarios has been corrected to 12. No scenarios were added or removed; the inventory count was simply corrected.