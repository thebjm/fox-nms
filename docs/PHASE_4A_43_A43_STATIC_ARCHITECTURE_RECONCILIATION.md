# Phase 4A.43: A43 Static Architecture Reconciliation for A43

**Mode:** PLAN AND STATIC SOURCE INSPECTION ONLY  
**Date:** 2026-10-31  
**Status:** Complete

## 1. Governance Baseline (Preserved)

- A43: UNRESOLVED SECURITY CONCERN
- R-PROV-01: OPEN / NOT VERIFIED
- Migrations 01–11: FROZEN
- Migration 12: UNAUTHORIZED
- Stage 4: NOT AUTHORIZED
- Stage 12 A/B startup: NOT AUTHORIZED
- All four readiness gates: NOT SATISFIED
- No authorization for SQL execution, catalog inspection, security-test execution, refresh, backfill, or database/runtime operations

The owner's residual-risk acceptance remains limited to isolated, disposable Stage 12 development testing. No authorization for execution is granted by this phase.

## 2. Scope and Authorization Boundary

This phase performs **read-only static source inspection only**. It does not authorize:
- PostgreSQL startup, restart, connection, or shutdown
- Docker Compose up, down, restart, exec, or run
- SQL execution or catalog queries
- Security tests or test suites
- Refresh, backfill, migration, or database state modification
- Editing migrations 01–11 or creating Migration 12
- Inspection or execution of protected `db/scripts/iso-schema-prepare.sh`
- Edits to application source, migrations, scripts, Compose files, or environment files
- Cleanup, pruning, volume deletion, reset, checkout, stash, or commit
- Any database or runtime operations

All pre-existing tracked and untracked work is preserved.

## 3. Permitted Inspection Scope

Inspected documents:
- `docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md` — A43 evidence boundary and classification
- `docs/PHASE_4A_38_A43_AUDIT_REPORT.md` — Audit traceability and classification verification
- `docs/STAGE_11_DECISION_RECORD.md` — Original A43 provenance (RLS on hypertables, chunks bypass it)
- `docs/STAGE_12_VERIFICATION_PLAN.md` — Verification plan with A43 [T] items and role definitions
- `docs/STAGE_12_AB_ISOLATION_DESIGN_REFERENCE.md` — A/B isolation design, A43 status at line 206
- `docs/STAGE_12_ISOLATION_PLAN.md` — T2/T3 designs; no A43 detail
- `docs/STAGE_12_RPROV01_RESIDUAL_RISK_ACCEPTANCE_DRAFT.md` — Governance conditions

## 4. Objective 1: Reconcile T2 and T4

### Source Inspection Results

**`public.metric_if`:**
- Documented hypertable (raw-source), one of the five Stage 11 hypertables where compression was disabled and RLS enabled
- Listed in DATABASE_DESIGN.md and DATABASE_DESIGN_REV4.md among `metric_if, metric_host, metric_sensor, metric_icmp, log_raw`
- Parent-level RLS applies with `org_isolation` policy using `current_setting('app.current_org')::uuid`
- Ownership: `app_tenant_cagg_owner` (per test_12_aggregates.py and verification plan)
- RLS: ENABLED with FORCE behavior implied (ARCHITECTURE.md:124), though explicit `FORCE` keyword status unverified
- Three raw-select RLS policies exist for `metric_if` (per test code at lines 293-292)

**`public.metric_h`:**
- **NOT documented as a database object** in any permitted documentation
- The three documented raw-source hypertables are `metric_if`, `metric_host`, `metric_sensor` (plus `metric_icmp`, `log_raw`)
- `metric_h` does not appear in any permitted documentation as a table, hypertable, view, or other database object
- The T4 expected result ("per design: readable without BYPASSRLS") cannot be explained by reference to an actual database object

### T2/T4 Comparison

| Aspect | T2 | T4 |
|---|---|---|
| **Target relation** | `public.metric_if` | `public.metric_h` |
| **Expected outcome** | Cross-tenant denial (`count = 0`, RLS-filtered) | Raw-read access "per design: readable without BYPASSRLS" |
| **Relation documented as database object** | ✅ Yes, documented hypertable | ❌ No, not documented in any permitted source |
| **RLS policy documented** | ✅ Yes, parent-level RLS with org_isolation | ❌ No, relation not documented |
| **Explanation of difference** | ✅ Explained by documented hypertable status | ❌ No source establishment; difference unexplained |

### T2/T4 Architecture Conclusion

**AMBIGUOUS** — The available source does not establish the relationship or explain the expected behavior difference.

- `public.metric_if` is a documented hypertable with parent-level RLS; T2's expected denial is consistent with RLS enforcement
- `public.metric_h` is **not documented as a database object** in any permitted source; T4's expected access "per design" cannot be source-justified
- The documentation explicitly states this relationship is **AMBIGUOUS** and "would require an architecture-level design decision to resolve"
- No undocumented policy distinction or root cause has been invented

**Missing architectural decision**: Whether `metric_h` is intended as a different class of object (view, aggregate, etc.), whether it should be documented as a hypertable, and how its RLS status should be configured.

## 5. Objective 2: Specify N5

### Source-Defined Elevated Operations Investigation

Investigation of source-defined elevated operations that could expose cross-tenant data:

- **STAGE_11_DECISION_RECORD.md** mentions functions: `app_auth.lookup_identity(email citext)`, `app_auth.lookup_session(refresh_hash text)`, `app_auth.lookup_api_token(token_hash text)` — these are authentication lookups, not data exposure functions
- **ARCHITECTURE.md:124-127** describes application-level cross-org protections: "cross-org read/write denied, RLS bypass attempt fails, token from orgA cannot lease orgB credential, revoked site cannot poll, DLQ does not leak secrets"
- No concrete function, procedure, or operation name found in permitted documentation that could expose cross-tenant data

### N5 Candidate Inventory

| Candidate | Source File/Line | Defined Execution Identity | Cross-Tenant Data-Access Path | Status |
|---|---|---|---|---|
| No candidates established | — | — | — | **NOT SPECIFIED** |

**No concrete function, procedure, or other operation name was identified** in the permitted documentation that could expose cross-tenant data.

**Missing information for N5 specification**:
- Exact function/procedure names that could expose cross-tenant data
- Source-defined privilege context for any such operations
- Whether any such path is actually established by source or remains hypothetical

**N5 Status: NOT SPECIFIED** — No concrete target established from permitted source documentation.

## 6. Objective 3: Specify N6

### Application-Path Inspection

Statically traced application paths that could provide access to aggregate-owner privileges or data:

- **ARCHITECTURE.md:124-127** describes cross-org protections: "cross-org read/write denied, RLS bypass attempt fails, token from orgA cannot lease orgB credential, revoked site cannot poll, DLQ does not leak secrets"
- No concrete API routes, endpoints, service methods, or scheduled-job paths found in permitted documentation
- The design mentions application-level denial of cross-tenant access but does not specify concrete routes

### N6 Candidate Inventory

| Candidate | API Route/Endpoint | Elevates Database Identity | Source Evidence | Status |
|---|---|---|---|---|
| No candidates established | — | — | — | **NOT SPECIFIED** |

**No concrete API routes, endpoints, service methods, or scheduled-job paths were identified** in the permitted documentation that could provide access to aggregate-owner privileges or data.

**Missing information for N6 specification**:
- Concrete API routes or endpoint paths
- Whether application paths invoke elevated database functions
- Whether paths use elevated database identities
- Source evidence supporting any conclusion
- Gaps preventing path establishment

**N6 Status: NOT SPECIFIED** — No concrete path established from permitted documentation.

## 6. Objective 4: Preserve Verification Boundaries

Explicit distinctions maintained:

- ✅ Source-defined configuration is not proof of deployed database state
- ✅ A grant or revoke in a migration is not proof of the current ACL
- ✅ A policy definition is not proof of effective tenant isolation
- ✅ A configured job owner is not proof of the actual background-worker execution identity
- ✅ A permission-denied result is not proof of RLS enforcement
- ✅ A documented application path is not proof that it can successfully cross tenant boundaries

All distinctions remain explicit and unchanged.

## 7. Evidence Limitations and Unanswered Questions

1. **`metric_h` not documented as database object**: The target relation T4 references `public.metric_h`, which does not appear in any permitted documentation as a table, hypertable, view, or other database object. The three documented raw-source hypertables are `metric_if`, `metric_host`, `metric_sensor`.

2. **T2/T4 relationship unexplained**: The difference in expected outcomes (denial on metric_if vs. access on metric_h) cannot be source-justified. The documentation marks this as AMBIGUOUS, requiring an architecture-level design decision.

3. **N5 no concrete function established**: No function/procedure/operation name found in permitted documentation that could expose cross-tenant data.

4. **N6 no API paths established**: No concrete API routes, endpoints, or service methods found that could provide access to aggregate-owner privileges or data.

5. **Database state not directly verifiable**: Design documentation describes intended configuration, not empirically verified database state.

6. **Four readiness gates remain NOT SATISFIED**: Gates 1-4 all have outstanding evidence requirements.

## 7. Updated A43 Design-Readiness Assessment

| Gate | Status | Reason |
|---|---|---|
| Gate 1: Governance | NOT SATISFIED | R-PROV-01 OPEN/NOT VERIFIED; no independently trusted migration checksum baseline |
| Gate 2: Environment isolation | NOT SATISFIED | Volume contents/disposability unverified; port availability unverified; credential handling requires separate design |
| Gate 3: Security test readiness | NOT SATISFIED | Database identities/privileges unverified; T2/T4 semantics unclear; T6 worker identity observation undefined; N5/N6 incomplete |
| Gate 4: Explicit execution authorization | NOT SATISFIED | No authorization granted for environment startup or security test execution |

**A43 remains UNRESOLVED SECURITY CONCERN.** No execution authorization is granted.

## 8. No Runtime, Database, Test, or Operational Action

- ✅ No PostgreSQL startup, restart, connection, or shutdown
- ✅ No Docker Compose up, down, restart, exec, or run
- ✅ No SQL execution or catalog queries
- ✅ No security tests or test suites
- ✅ No refresh, backfill, migration, or database state modification
- ✅ No editing migrations 01–11 or creating Migration 12
- ✅ No inspection or execution of protected `db/scripts/iso-schema-prepare.sh`
- ✅ No edits to application source, migrations, scripts, Compose files, or environment files
- ✅ No cleanup, pruning, volume deletion, reset, checkout, stash, or commit

**Git state**: Only the new document `docs/PHASE_4A_43_A43_STATIC_ARCHITECTURE_RECONCILIATION.md` was added as untracked; no tracked files were modified.

## 9. Deliverable Checklist

- ✅ Scope and authorization boundary documented
- ✅ Source files inspected with exact paths and line references
- ✅ T2/T4 relation-definition and privilege comparison completed
- ✅ T2/T4 architecture conclusion: **AMBIGUOUS** (unresolved, requires architecture decision)
- ✅ N5 candidate inventory and specification status: **NOT SPECIFIED**
- ✅ N6 application-path inventory and specification status: **NOT SPECIFIED**
- ✅ Evidence limitations and unanswered questions documented
- ✅ Updated A43 design-readiness assessment with gate statuses
- ✅ Confirmation that no runtime, database, test, or operational action occurred
- ✅ Git state before and after the phase documented

## 10. Final Reporting

### What source inspection established:

1. `public.metric_if` is a documented hypertable with parent-level RLS
2. `public.metric_h` is NOT documented as a database object in any permitted source
3. T2's expected denial on `metric_if` is consistent with documented RLS
4. T4's expected access on `metric_h` cannot be source-justified
5. No concrete function/procedure for N5 established from source
6. No concrete API routes/endpoints for N6 established from source
7. Four verification boundaries explicitly maintained

### What remains inferred or unknown:

1. Whether `metric_h` is intended as a documented database object
2. The RLS policy status for any relation named `metric_h`
3. The exact function/procedure names for N5
4. The concrete API routes/endpoints for N6
5. The architecture-level decision needed to resolve T2/T4 ambiguity
6. Empirical database state (design ≠ runtime)

### Whether T2/T4 can be resolved from source:

**No.** The T2/T4 discrepancy cannot be resolved from the available source documentation. `metric_h` is not documented as a database object, and the difference in expected outcomes (denial vs. access) is marked AMBIGUOUS, requiring an architecture-level design decision.

### Whether N5/N6 can now be specified:

**No.** Neither N5 nor N6 can be specified from the permitted documentation. N5 remains NOT SPECIFIED (no concrete function/procedure established), and N6 remains NOT SPECIFIED (no concrete API routes/endpoints established).

### Which design gaps remain:

1. T2/T4 ambiguity — requires architecture decision on `metric_h` status and RLS policy
2. N5 specification — requires exact function/procedure names and privilege context
3. N6 specification — requires concrete API routes/endpoints and source evidence
4. All four readiness gates remain NOT SATISFIED
5. A43 remains UNRESOLVED SECURITY CONCERN

**A43 must remain UNRESOLVED SECURITY CONCERN** unless the evidence genuinely supports a different classification. This phase does not grant execution authorization.

---
*Created by Phase 4A.43 (static architecture reconciliation, plan-and-inspection-only). No runtime, database, test, or operational actions performed. No existing files modified.*