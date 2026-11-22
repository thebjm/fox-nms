# Phase 4A.46: A43 Interim Architecture Decision and Hold Point

**Mode:** DOCUMENTATION ONLY  
**Date:** 2026-10-31  
**Status:** Complete

## 1. Purpose and scope

This phase records the user-approved conservative interim disposition for the A43 cross-tenant RLS security concern, based on the Phase 4A.45 architecture proposal. No implementation or execution work is authorized. The deliverable is a documentation record only.

## 2. Reference to Phase 4A.45

This phase is the operational governance follow-on to Phase 4A.45, which created the architecture proposal document `docs/PHASE_4A_45_A43_ARCHITECTURE_DECISION_PROPOSAL.md`. Phase 4A.46 records the user's acceptance of the conservative dispositions proposed in that document, establishes hold points, and preserves the governance baseline.

## 3. User-approved T4 interim hold

**Option D is approved:** T4 remains **BLOCKED / NOT SPECIFIED**.

- `public.metric_h` remains an unidentified database object in the inspected repository source.
- Do not replace it with `metric_if`, `metric_host`, `metric_sensor`, or another relation.
- Do not retire T4 permanently.
- An explicit architecture decision identifying the intended object and security behavior is still required before T4 can become testable.

This is classified as an **approved interim hold**, not a resolved architecture question. The T2/T4 ambiguity remains open.

## 4. Aggregate-owner decision deferred

Neither Model A nor Model B is approved:

**Model A:** Tenant-scoped aggregate-owner access, with cross-tenant raw-source access denied.

**Model B:** Explicitly constrained cross-tenant raw-source access for authorized refresh/backfill workflows.

The existing verification-plan assertion that `app_tenant_cagg_owner` is expected to read both tenants through role-specific raw-source RLS policies **remains marked [T] and is NOT empirically verified**.

Requirements for the future architecture decision:

- Explain the actual refresh/backfill workflow and whether it requires cross-tenant access.
- Identify the exact data objects involved.
- Define the intended tenant context.
- Define caller and actual execution identities.
- Define how raw tenant data is prevented from reaching unauthorized application paths.
- Establish least-privilege controls and required verification evidence.

Do not claim that cross-tenant access is unnecessary without workflow evidence.

Do not invent database privileges, functions, policies, or grants.

## 5. N5 and N6 status

- N5: **NOT SPECIFIED** — no concrete database function/procedure/operation identified.
- N6: **NOT SPECIFIED** — no concrete API route/endpoint/execution path identified.

Specify the exact source-backed evidence needed to make each reproducible:
- N5: A concrete database function, procedure, or operation with expected caller identity, execution identity, ownership and privilege context, target data and tenant context, expected permitted and denied behavior, and evidence and rollback requirements.
- N6: A concrete API route, endpoint, service method, or scheduled-job path with authentication and application identity, database connection identity, database operation invoked, whether elevated privileges are involved, expected authorization behavior, and evidence required to demonstrate that the path cannot bypass tenant isolation.

Do not invent operations or application paths.

## 6. Outstanding architecture-owner decisions

The following decisions remain outstanding and require explicit architecture-owner authorization before any execution:

1. **T2/T4 ambiguity resolution:** `metric_h` status and RLS policy — explicit decision needed on whether `metric_h` is an intended documented object, its type, purpose, ownership, data scope, privilege model, and RLS behavior.

2. **Aggregate-owner security contract model selection:** Architecture owner must explicitly decide between Model A (tenant-scoped) and Model B (constrained cross-tenant), or propose an alternative. Neither is approved.

3. **N5 specification:** Concrete database function/procedure/operation must be identified from source.

4. **N6 specification:** Concrete API route/endpoint/execution path must be identified from source.

## 7. Explicit hold point and authorization boundaries

No implementation or execution work may proceed on the strength of this interim disposition.

The following still require separate authorization:

- Source or migration changes.
- Database/catalog inspection.
- PostgreSQL environment startup.
- SQL execution.
- Security-test execution.
- Refresh or backfill.
- Migration 12.
- Stage 4.
- Stage 12 A/B runtime operations.

The Phase 4A.45 residual-risk acceptance (limited to isolated disposable Stage 12 development testing) does not override these restrictions.

## 8. Governance status

- A43: UNRESOLVED SECURITY CONCERN
- R-PROV-01: OPEN / NOT VERIFIED
- T2: UNRESOLVED
- T3: INCONCLUSIVE
- Migrations 01–11: FROZEN
- Migration 12: UNAUTHORIZED
- Stage 4: NOT AUTHORIZED
- Stage 12 A/B startup: NOT AUTHORIZED
- All four readiness gates: NOT SATISFIED

## Verification

- Git status recorded before and after document creation.
- New document exists and contents verified.
- All 8 required sections present.
- Whitespace check performed — clean.
- `git diff --check` — clean.
- All existing tracked and untracked work preserved.
- No staging, committing, resetting, checking out, stashing, or cleaning performed.

No SQL, Docker, database, runtime, or test operations performed during this phase.