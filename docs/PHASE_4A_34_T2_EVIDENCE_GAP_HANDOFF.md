# Phase 4A.34: T2 Evidence Gap Closure and Investigation Handoff

**Phase:** 4A.34  
**Mode:** Documentation-only  
**Date:** 2026-10-31  
**Status:** Complete (handoff created)

## 1. Purpose and Scope

This document formally records the unresolved T2 aggregate bucket inconsistency evidence gap, preserves historical context, and defines the evidence required for a future investigation. It does not close T2 or authorize any source investigation, implementation, database operations, or runtime testing.

## 2. Governance Status (Unchanged)

All statuses preserved without modification:

- **T2:** UNRESOLVED
- **T3:** INCONCLUSIVE
- **A43:** UNRESOLVED SECURITY CONCERN
- **R-PROV-01:** OPEN / NOT VERIFIED
- **Migrations 01–11:** FROZEN
- **Migration 12:** UNAUTHORIZED
- **Stage 4:** NOT AUTHORIZED
- **Stage 12 A/B PostgreSQL startup:** NOT AUTHORIZED
- **Database/runtime execution:** NOT AUTHORIZED

The owner's residual-risk acceptance (R-PROV-01 acceptance draft dated 2026-10-25) is limited to isolated, disposable Stage 12 development testing only. It does not close R-PROV-01 or authorize execution.

## 3. Phase 4A.33 Reported Finding and Verification Limitations

**Reported finding (Phase 4A.33):** "No original T2 evidence found in OpenCode history before 2026-10-20 15:19:00 UTC. The earliest matches are from later sessions."

**Verification limitations:**
- The complete Phase 4A.33 search output details (exact result counts, full list of examined records, search coverage/completeness assessment) are not present as a standalone report in the repository for direct verification in this phase.
- This phase treated the reported finding as given per instructions, but cannot independently confirm the completeness of the search scope or the exact oldest record examined.
- No search was re-executed; this is based on the reported outcome.

## 4. Relevant Historical Evidence (Context Only, Not Proof)

The following historical records are known from prior phase documentation but **do not constitute proof of the original T2 failure**. They are preserved here as historical context only:

| Timestamp (UTC) | Session/Part | Description | Classification |
|---|---|---|---|
| 2026-10-19 10:25 UTC | Not fully captured in reviewed evidence | Static CAGG design/schema discussion involving `metric_if`, `metric_host` and `metric_sensor` aggregates | Historical context - design discussion |
| 2026-10-19 10:58 UTC | Not fully captured in reviewed evidence | P1 seed test and CAGG WITH DATA transaction error | Historical context - error encountered during design/testing discussion, not identified as T2 |
| 2026-10-19 11:14 UTC | Not fully captured in reviewed evidence | P5 retention query and aggregate counts | Historical context - operational query discussion |
| 2026-10-19 11:17 UTC | Not fully captured in reviewed evidence | Discussion of CAGG deletion invalidation and refresh behavior | Historical context - design discussion |

**Note:** No inference is made that any of these events caused T2. Full session/part IDs for these specific records were not available in the reviewed documentation.

## 5. Evidence Gap Table

| Required evidence | Current status | Notes |
|---|---|---|
| Original failure report or OpenCode output | Not located | No documentary report found in reviewed Stage 12 docs or Phase 4A.33-reported history before 2026-10-20 15:19:00 UTC |
| Affected aggregate name | Not established | Unknown which of `metric_if`/`metric_host`/`metric_sensor` or other aggregate was affected |
| Aggregate interval and bucket definition | Not established as the cause | 5-minute and hourly buckets mentioned in test design, but not confirmed as affected |
| Expected bucket timestamp | Missing | No expected timestamp recorded in available evidence |
| Actual bucket timestamp | Missing | No actual timestamp recorded in available evidence |
| Expected versus actual row count | Missing | No count comparison found |
| Expected versus actual aggregate value | Missing | No value comparison found |
| Relevant source timestamps and sample records | Missing | No source data samples identified |
| Exact SQL statement or query | Missing | No query text preserved |
| Exact error or assertion output | Missing | No failure output located |
| Original session and part references | Not identified | Cannot trace to specific OpenCode session/part |
| Reproduction conditions | Not established | Unknown environment, data state, or steps to reproduce |

**Distinction:** Items marked "Not established"/"Not identified" differ from "Missing" - some aspects have never been investigated/documented, others may exist but were not found in available evidence. These are not equivalent.

## 6. Required Evidence for Future Investigation

A future T2 investigation must establish, from traceable evidence:

1. **Affected scope:** Which aggregate and bucket interval were affected (with schema/definition reference).
2. **Source data:** The exact source records and timestamps involved (with traceable references).
3. **Expected state:** The expected bucket timestamp, count, and value (with justification/rule).
4. **Actual state:** The actual bucket timestamp, count, and value (from observed execution).
5. **Triggering evidence:** The exact query, assertion, or error that demonstrated the discrepancy (full output).
6. **Root cause analysis:** Whether the discrepancy originated in source data, bucket alignment, aggregation logic, refresh behavior, or test expectations.

These are investigation questions, not conclusions. No root cause may be selected without concrete evidence.

## 7. Governance Restrictions and Authorization Boundaries

- **No authorization granted:** This phase does not authorize source investigation, implementation changes, database operations, runtime testing, or migration work.
- **Preserved boundaries:** All governance restrictions remain in effect as listed in Section 2.
- **Scope limited:** Owner residual-risk acceptance covers only isolated, disposable Stage 12 development testing and does not close R-PROV-01.
- **Frozen artifacts:** Migrations 01-11 remain frozen; Migration 12 unauthorized; Stage 4 unauthorized.
- **Documentation-only:** No repository files modified, no database/Docker/runtime operations performed.

## 8. Handoff Recommendation

**Recommendation:** T2 investigation should be initiated only after:
1. Locating the original failure report/output that first identified the discrepancy (if it exists outside reviewed materials),
2. Resolving/assessing R-PROV-01 with qualifying independent provenance evidence as required,
3. Obtaining explicit separate authorization for any source code/test/migration inspection or runtime activity,
4. Ensuring all governance blockers are addressed per the conditions in the R-PROV-01 acceptance draft.

**Current state:** T2 remains **UNRESOLVED**. The evidence gap is formally documented; no evidence was found to close it in the reviewed materials or reported Phase 4A.33 search.

---

*Created by Phase 4A.34 (documentation-only). No files modified, no operations performed.*