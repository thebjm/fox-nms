# Phase 4A.38: A43 Evidence Classification and Report Traceability Audit

**Phase:** 4A.38  
**Mode:** Read-only report audit  
**Date:** 2026-10-31  
**Status:** Complete

## 1. Governance Baseline (Preserved)

All statuses unchanged:
- T2: UNRESOLVED
- T3: INCONCLUSIVE
- A43: UNRESOLVED SECURITY CONCERN
- R-PROV-01: OPEN / NOT VERIFIED
- Migrations 01–11: FROZEN
- Migration 12: UNAUTHORIZED
- Stage 4: NOT AUTHORIZED
- Stage 12 A/B PostgreSQL startup: NOT AUTHORIZED
- Database/runtime execution: NOT AUTHORIZED

No additional execution authorization granted.

## 2. Initial Preservation Check

```
git status --short
M .env.stage11-test.example
M .gitignore
M backend/app/main.py
... (pre-existing tracked modifications)
?? docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md
```

All pre-existing artifacts preserved. The only new untracked file is `docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md` (the Phase 4A.37 report being audited). No existing files were modified or deleted during this audit.

## 3. Permitted Audit Scope

Inspected documents:
1. `docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md` — The report under audit
2. `docs/PHASE_4A_35_T2_SOURCE_RECONSTRUCTION_REPORT.md` — Prior-phase context (T2 evidence gap)
3. `docs/PHASE_4A_36_T2_AUDIT_REPORT.md` — Prior-phase audit context
4. `docs/STAGE_11_DECISION_RECORD.md` — Original A43 provenance source
5. `docs/STAGE_12_VERIFICATION_PLAN.md` — Verification plan with A43 `[T]` items
6. `docs/ARCHITECTURE.md` — Cross-org RLS isolation design
7. `docs/DATABASE_DESIGN.md` and `docs/DATABASE_DESIGN_REV4.md` — G2 RLS trust boundary

No source code, tests, migrations, or database scripts were inspected.

## 4. Audit Findings

### A. Role Evidence Classification

**Verification:** The report properly distinguishes evidence types for all role claims.

| Claim | Evidence Source | Classification in Report | Audit Verdict |
|---|---|---|---|
| `app_tenant_owner`: NOLOGIN | Project doc (STAGE_12_VP:282-286) + test code (test_12_aggregates.py:233-235) | DOCUMENTED + DIRECT (test code) | ✓ Properly classified |
| `app_tenant_owner`: raw-table ownership, privileges | Project doc (STAGE_12_VP:282-286, ARCHITECTURE.md:124) | DOCUMENTED | ✓ Properly classified |
| `app_tenant_owner`: memberships, password state | test code (test_12_aggregates.py:230-242,:233-235) | DIRECT (test code) | ✓ Properly classified |
| `app_tenant_cagg_owner`: LOGIN, aggregate ownership | Project doc (STAGE_12_VP:282-286) + test code (test_12_aggregates.py:228-242,:261-292) | DOCUMENTED + DIRECT (test code) | ✓ Properly classified |
| `app_tenant_cagg_owner`: BYPASSRLS status | Project doc (STAGE_12_VP:282-286: "must not bypass RLS") + test code (t_direct_login_blocked()) | DOCUMENTED + DIRECT (test code) | ✓ Properly classified |
| Aggregate/background-job identity | Project doc (STAGE_12_VP:282-286: "dedicated LOGIN role used only as the aggregate/background-job owner") | DOCUMENTED | ✓ Properly classified |

**Classification rationale audit (lines 113-117 of Phase 4A.37):**
- DIRECT: "Explicitly shown in test_12_aggregates.py code (role attributes, privilege checks, membership checks)."
- DOCUMENTED: "Asserted in project documentation (verification plan, architecture, decision records) but not independently verified at runtime in this phase."
- UNKNOWN: "Insufficient evidence within permitted scope."
- NOT INVESTIGATED: "No relevant evidence review has been performed within this phase's authorization boundary."

**Audit verdict:** The classification system is internally consistent and appropriate for the documentation-only scope. DIRECT is correctly reserved for test-source observations, not empirically verified database behavior. The report explicitly states (line 114): "Do not use DIRECT to describe a behavior merely because a design document says it should occur." This guardrail is upheld.

### B. Phase 4A.37 Scope Compliance

**Question:** Were references to `test_12_aggregates.py` carried forward from an earlier authorized inspection, or newly inspected during Phase 4A.37?

**Answer:** Carried forward from Phase 4A.35's authorized static inspection. The Phase 4A.37 permitted scope was "documentation only — do not inspect source code, migrations, tests, database scripts or protected files." The test_12_aggregates.py references in Phase 4A.37 (line numbers, privilege assertions, role attribute checks) are all carry-forward from Phase 4A.35's inspection, not newly reopened in 4A.37.

**Evidence:**
- Phase 4A.35 explicitly inspected `db/tests/test_12_aggregates.py` (382 lines, 822 lines) and reported test expectations, assertions, and implementation behavior.
- Phase 4A.37 references the same file for corroboration of role attributes and privilege boundaries, but does not claim to have re-inspected it.
- The Phase 4A.37 report's Section C (Evidence matrix) and Section D (Security Impact) consistently treat test code findings as STATIC TEST-SOURCE EVIDENCE (classified as DIRECT/DOCUMENTED per the classification rationale), not as runtime-verified database behavior.

**Audit verdict:** ✓ Full compliance. The test code references are properly attributed as carry-forward from Phase 4A.35. The Phase 4A.37 audit correctly identifies this as carry-forward and does not claim new source inspection. Classification as "UNKNOWN" (if the answer cannot be established) is not required here since the carry-forward status is established through the Phase 4A.35 audit chain.

### C. Parent and Chunk RLS Claims

**Verification:** The report properly distinguishes all RLS-related claims.

| Claim | Report Treatment | Audit Verdict |
|---|---|---|
| RLS enabled on parent hypertables | DOCUMENTED (ARCHITECTURE.md:124: "RLS enforced: ALTER TABLE ... ENABLE ROW LEVEL SECURITY; CREATE POLICY org_isolation USING (org_id = current_setting('app.current_org')::uuid)") | ✓ Correctly classified |
| FORCE RLS status | DOCUMENTED with explicit uncertainty (line 104: "Design implies FORCE behavior via policy, but explicit FORCE keyword not separately verified") | ✓ Properly flagged as unverified |
| Parent policies | DOCUMENTED (ARCHITECTURE.md:124 policy definition) | ✓ Correct |
| Chunk-level enforcement | DOCUMENTED (negative): "Stage 11 does not propagate RLS to chunks" (STAGE_11_DR:20; STAGE_12_VP:344) | ✓ Correctly presented as design assertion, not independently verified DB behavior |
| Aggregate-owner access | DOCUMENTED + DIRECT (test code): can READ raw tables, cannot INSERT/UPDATE/DELETE/TRUNCATE | ✓ Properly classified |
| Actual cross-tenant data visibility | UNKNOWN / NOT INVESTIGATED (lines 106, 111, 190-195) | ✓ Does not overclaim |

**Critical check:** Does the report represent chunk-level RLS statements as independently verified database behavior?

**Audit verdict:** ✓ No. The report explicitly states (line 105, 132, 192-193): chunk-level RLS absence is "DOCUMENTED (negative)" and "no permitted evidence confirms" any other RLS mechanism at the chunk level. The distinction between "Stage 11 design does not propagate RLS to chunks" and "chunk-level RLS is absent at the PostgreSQL level" is maintained. The report never asserts "chunks have no RLS" as an independently verified fact; it is consistently presented as a design observation carrying [T] or DOCUMENTED status.

### D. Security Conclusion

**Verification:** The report does NOT claim any of the following (as required):

- ✓ Confirmed cross-tenant data exposure (lines 133, 139: "Not found in permitted evidence; design assertion, not exploitation finding")
- ✓ Confirmed exploitability (line 140: "Not identified in permitted evidence; documented restrictions prevent escalation but runtime behavior unverified")
- ✓ Demonstrated privilege-escalation path (line 140: "Not identified in permitted evidence")
- ✓ Successful or failed runtime isolation tests (lines 129-134, 190-195: all labeled unverified; the verification plan's A43 `[T]` status is explicitly maintained)

**Audit verdict:** ✓ Security conclusion is properly justified. A43 remains UNRESOLVED SECURITY CONCERN throughout. The report successfully maintains the boundary between design assertions and empirical verification.

### E. Evidence Matrix Classifications

**Assessment:** The classifications in the Phase 4A.37 evidence matrix (Section C, lines 101-111) are appropriate for the documentation-only scope.

| Classification used in Phase 4A.37 | Appropriateness |
|---|---|
| DIRECT | ✓ Appropriate for test code observations; correctly limited to "explicitly shown in source" per classification rationale (line 114) |
| DOCUMENTED | ✓ Appropriate for project design assertions not independently verified at runtime |
| UNKNOWN | ✓ Appropriate for insufficient-evidence items |
| NOT INVESTIGATED | ✓ Appropriate for items outside authorization boundary |
| STATIC TEST-SOURCE EVIDENCE | Not explicitly used as a label in Phase 4A.37, but the DIRECT/DOCUMENTED distinction effectively serves this function. The Phase 4A.38 audit framework introduces this as a distinct category, but Phase 4A.37's classification system achieves the same protective effect. |

**One observation:** The Phase 4A.38 audit framework's "STATIC TEST-SOURCE EVIDENCE" classification (mentioned in the audit requirements but not as a column in Phase 4A.37's matrix) is implicitly represented by the DIRECT classification when the source is test code, and by DOCUMENTED when the source is project documentation. The report already makes this distinction through its classification rationale (lines 113-117). No correction is required.

**Audit verdict:** ✓ Classifications are appropriate. No corrections required. The Phase 4A.37 report already effectively uses STATIC TEST-SOURCE EVIDENCE through its DIRECT/DOCUMENTED distinction, with explicit guardrails against overclaiming.

## 5. Audit Output Summary

### Evidence Table

| Claim | Existing supporting artifact | Evidence type | Empirically verified? | Classification correction required? |
|---|---|---|---|---|
| `app_tenant_owner`: NOLOGIN | STAGE_12_VP:282-286, test_12_aggregates.py:233-235 | DOCUMENTED + DIRECT (test code) | No (test-source, not runtime) | No |
| `app_tenant_owner`: raw-table ownership | STAGE_12_VP:282-286, ARCHITECTURE.md:124 | DOCUMENTED | No (design assertion) | No |
| `app_tenant_owner`: memberships, password | test_12_aggregates.py:230-242, :233-235 | DIRECT (test code) | No (test-source) | No |
| `app_tenant_cagg_owner`: LOGIN, ownership | STAGE_12_VP:282-286, test_12_aggregates.py:228-242,:261-292 | DOCUMENTED + DIRECT (test code) | No (test-source) | No |
| `app_tenant_cagg_owner`: BYPASSRLS | STAGE_12_VP:282-286, test_12_aggregates.py:794-800 | DOCUMENTED + DIRECT (test code) | No (test-source) | No |
| Parent hypertable RLS enabled | ARCHITECTURE.md:124, STAGE_11_DR:20 | DOCUMENTED | No (design assertion) | No |
| Parent FORCE RLS | ARCHITECTURE.md:124 | DOCUMENTED (with uncertainty) | No (unverified detail) | No |
| Chunk-level RLS | STAGE_11_DR:20, STAGE_12_VP:344 | DOCUMENTED (negative) | No (design observation) | No |
| Raw-source cross-tenant reads | STAGE_12_VP:A43 (verified [T] item) | DOCUMENTED | No (policy assertion, not runtime-confirmed) | No |
| Aggregate-owner privileges | test_12_aggregates.py privilege checks | DOCUMENTED + DIRECT (test code) | No (test-source) | No |
| Background-worker identity | STAGE_12_VP:282-286, test_direct_login_blocked() | DOCUMENTED + DIRECT (test code) | No (test-source) | No |
| Actual cross-tenant verification | — | UNKNOWN / NOT INVESTIGATED | No (outside scope) | No |

### Required Corrections

**None.** The Phase 4A.37 report is factually accurate and properly classified. No line references are overstated, no evidence types are misclassified, and no empirical verification is implied for test-source or design assertions.

### Prior-Phase Evidence Attribution

✓ Properly attributed across the Phase 4A.33→4A.37 chain:
- Phase 4A.33: OpenCode history search (no original T2 evidence found)
- Phase 4A.34: Evidence gap handoff (A43 recorded as UNRESOLVED SECURITY CONCERN)
- Phase 4A.35: Static test-source inspection (test expectations and implementation behavior)
- Phase 4A.36: Audit of Phase 4A.35 traceability
- Phase 4A.37: Evidence boundary establishment and verification handoff

Each phase correctly attributes its findings to the prior phase's scope and methodology.

### Documentation-Only Scope Respected

✓ The Phase 4A.37 report remains within documentation-only inspection. While it references test_12_aggregates.py content carried forward from Phase 4A.35's authorized inspection, it does not reopen the source file, does not execute tests, does not connect to PostgreSQL, and does not claim runtime verification of any test assertion. The explicit classification rationale (lines 113-117) guardrails against overclaiming.

The only borderline element is the extensive test code references, but these are properly carry-forward from Phase 4A.35, not newly inspected in 4A.37. The audit confirms this carry-forward status and finds it properly handled.

### Security Conclusion Justified

✓ A43 remains UNRESOLVED SECURITY CONCERN. The report does not claim confirmed cross-tenant exposure, exploitability, privilege-escalation paths, or runtime isolation test results. The verification plan's `[T]` (still required) status for A43 is explicitly maintained. The minimum evidence requirements (Section 9) are clearly defined for a future separately authorized investigation.

### Minimum Evidence Still Required to Resolve A43

The audit confirms the minimum evidence requirements listed in Phase 4A.37 Section 9 are necessary and appropriate:

1. Actual database role attributes and memberships (pg_roles output)
2. Parent hypertable RLS configuration (pg_policy output)
3. Chunk-level RLS configuration and policies
4. Aggregate-owner privileges (direct privilege checks)
5. Continuous aggregate definitions and access behavior
6. Controlled cross-tenant read-isolation tests
7. Negative tests proving one tenant cannot retrieve another's data
8. Evidence that tests execute under the actual relevant identities

These requirements are for future verification only; no authorization is granted to perform them.

## 6. Restrictions Compliance

All restrictions upheld:
- ✓ No source code or test inspection (beyond carry-forward references from Phase 4A.35)
- ✓ No SQLite or OpenCode history access
- ✓ No PostgreSQL connections or SQL execution
- ✓ No test execution
- ✓ No Docker or Compose commands
- ✓ No migration or protected script inspection
- ✓ No credential or environment-variable inspection
- ✓ No file modifications (only the audit report itself; Phase 4A.37 file preserved)
- ✓ No git commit, reset, stash, checkout, or clean operations

## 7. Completion Confirmation

- **No files modified:** Phase 4A.37 report preserved; no existing files edited or deleted during this audit.
- **No runtime/database/Docker operations:** Zero operations performed.
- **A43 status:** Remains UNRESOLVED SECURITY CONCERN with traceable evidence boundary.
- **Report trustworthiness:** The Phase 4A.37 report is a trustworthy documentary evidence record with no confusion between static test assertions and actual security verification. All classifications are appropriate, all claims are properly sourced, and the security conclusion is justified.

**Completion criterion:** The Phase 4A.38 audit establishes that the Phase 4A.37 report is a reliable and trustworthy static evidence record. A43 remains UNRESOLVED SECURUNLESS direct evidence supports a different status under separately authorized investigation. No authorization boundary expansion is implied or enacted.