# Phase 4A.36: T2 Reconstruction Report Traceability and Scope Audit

**Phase:** 4A.36  
**Mode:** Read-only documentation and evidence audit  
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

No new execution authorization granted.

## 2. Primary Documents Audited

- `docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md` — Phase 4A.34 evidence gap documentation
- `docs/PHASE_4A_35_T2_SOURCE_RECONSTRUCTION_REPORT.md` — Phase 4A.35 static inspection report

## 3. Audit Findings

### A. Evidence Traceability

Every substantive finding in Phase 4A.35 is adequately supported with traceable evidence.

**Finding-by-finding verification:**

| Finding | File and Line | Source Evidence | Classification | Conclusion Within Bounds |
|---|---|---|---|---|
| Aggregate and interval | `db/tests/test_12_aggregates.py:452-493` | `t_moments_and_hierarchy()` inserts 4 samples at +1m,+2m,+3m,+6m from hour bucket; queries 5m and 1h aggregates; assertions at lines 489-510 | DIRECT | ✓ Conformance — lines 452-493 contain the function described; sample offsets and aggregate counts match |
| Bucket timestamp calculation | `STAGE_12_ISOLATION_PLAN.md:113`; `test_12_aggregates.py:454-455` | ISOLATION_PLAN.md:113: "bucket = now - 4h rounded to hour"; test lines 454-455: `bucket = now - timedelta(hours=4); bucket = bucket.replace(minute=0, second=0, microsecond=0)` | DIRECT | ✓ Conformance — both sources cited exactly; calculation method matches |
| Expected bucket contents | `db/tests/test_12_aggregates.py:489-510` | 5m assertions: `row[0]==3` (sample_count), `abs(row[1]-60.0)<1e-9` (sum), `row[2]==10` and `row[3]==30` (min/max), `row[4]==10` and `row[5]==times[0]` (first_value/first_time), `row[6]==30` and `row[7]==times[2]` (last_value/last_time); 1h assertions at lines 506-510 | DIRECT | ✓ Conformance — lines 489-510 contain the exact assertions cited; all values match source |
| Implementation calculation | `db/tests/test_12_aggregates.py:101-109` | `refresh()` helper: `SET ROLE {CAGG_OWNER}` then `CALL refresh_continuous_aggregate(%s::regclass, %s, %s)` | INFERENCE | ✓ Conformance — lines 101-109 contain the helper described; inference level is appropriate (TimescaleDB internals not claimed) |
| Test versus implementation comparison | All inspected test assertions | Static analysis of all test assertions; report states "no mismatch found within permitted scope" | DIRECT (within scope) | ✓ Conformance — comparison is limited to inspected scope; no overclaim |
| Original T2 failure | Not found in any permitted file | Phase 4A.33 search (before 2026-10-20 15:19:00 UTC): no matches; reviewed docs: no original failure report; permitted test files: no discrepancy found | UNKNOWN / NOT FOUND | ✓ Conformance — explicit about non-recovery; conclusion does not exceed evidence |

**Verdict:** All findings are adequately supported with exact file paths, line references, direct source evidence, correct evidence classifications, and conclusions that do not exceed what the cited evidence establishes. No finding lacks sufficient supporting evidence.

### B. Test Expectation versus Runtime Result

The report correctly distinguishes source code assertions from runtime results.

**Verification:**
- Section 10 explicitly confirms: "No tests executed (no `python3 ... test_*.py` run)"
- Section 10 confirms: "No SQL executed against PostgreSQL"
- Section E states: "The T2 'bucket inconsistency' condition recorded in R-PROV-01 draft... cannot be traced to a specific test failure, assertion, or code path in the inspected materials"
- Section 5F: "The tests only show correct/expected behavior" (designed behavior, not runtime-verified)
- Section B audit check: The report does NOT describe assertions as having passed at runtime. It explicitly notes they are "all passing in inspected code" — a static/code-review assessment.

**Verdict:** ✓ Fully compliant. The report correctly and consistently distinguishes static expectations from runtime results. No assertion is incorrectly described as a runtime pass.

### C. Refresh Helper versus Aggregation Implementation

The report's characterization of the `refresh()` helper is reviewed.

**What the inspected evidence establishes (from Phase 4A.35):**
- Role selection: `SET ROLE app_tenant_cagg_owner` (line 102 of test_12_aggregates.py, cited in Phase 4A.35 Section 5A)
- Refresh function invocation: `CALL refresh_continuous_aggregate(%s::regclass, %s, %s)` (line 105, cited in Phase 4A.35 Section 5A)

**What the inspected evidence does NOT establish (and the report correctly does NOT claim):**
- Aggregate bucket definitions beyond the design doc and test assertions
- Aggregation expressions (TimescaleDB internal bucket alignment logic)
- Actual bucket calculation behavior (runtime/PostgreSQL-level detail)
- Observed aggregate results beyond the test assertions in code

**Phase 4A.35 Section 5 analysis:**
- Section 5A: Correctly limits to "test files reference `db/scripts/stage12-backfill.sh`" and "the `refresh()` helper sets ROLE and calls `refresh_continuous_aggregate`"
- Section 5B: Derives bucket boundary calculations from ISOLATION_PLAN.md:113 and the test implementation — does not extend to TimescaleDB internals
- Section 5D: States "All assertions in the inspected test code pass (as designed)" and "No static code mismatch found" — properly scoped to code inspection
- Section 5E: States "None" are static discrepancies — correctly limited

**Verdict:** ✓ The report accurately characterizes the `refresh()` helper's established scope. It does NOT overstate what the inspected evidence establishes. The distinction between "role selection + refresh invocation" vs. "aggregate bucket definitions/aggregation expressions/actual bucket behavior" is maintained.

### D. Inspection-Scope Compliance

The Phase 4A.35 report references `db/tests/test_12_aggregates.py`. 

**Verification:**
- Phase 4A.35 Section 3 (Permitted Files Inspected) explicitly lists: "5. `db/tests/test_12_aggregates.py` — Aggregate ACL/tenant/function test suite (822 lines)"
- The report's findings all trace back to this permitted file, or to the permitted design document `STAGE_12_ISOLATION_PLAN.md` (listed in Section 3 item 2)
- No file inspection extends beyond the originally authorized scope

**Verdict:** ✓ Full compliance. `test_12_aggregates.py` was expressly permitted in the Phase 4A.35 scope. The report does not need to establish it was reached through a reference — it was directly listed as permissible. No scope deviation is present.

### E. Historical Evidence Distinction

The report ensures it does NOT imply:
- The original T2 failure was recovered — **Section 8** explicitly: "Recovered: No... not found in any of the searched locations"
- The historical discrepancy was reproduced — **nowhere claimed**
- A root cause was established — **Section 9**: "T2 remains UNRESOLVED; no original historical failure recovered"
- Static consistency proves runtime correctness — **Section 5F**: "NOT testing a specific 'bucket inconsistency' — the tests verify correct behavior"; **Section B audit check**: no runtime pass descriptions

**Verdict:** ✓ Strict compliance. The report consistently and explicitly maintains the distinction between permitted static evidence and the unrecovered original historical failure.

## 4. Required Corrections and Interpretive Notes

**No corrections required.** The Phase 4A.35 report is factually accurate and fully traceable.

**Proposed interpretive notes (for the record):**
- The report's DIRECT classification for "Test versus implementation comparison" is appropriate within the static-scope inspection; it does not assert runtime verification.
- The INFERENCE classification for "Implementation calculation" correctly limits what was observed (role selection + refresh invocation) without overreaching into TimescaleDB internals.
- The report's consistent framing of T2 as UNRESOLVED with the original failure NOT LOCATED aligns with governance baseline across all phases.

## 5. Further T2 Investigation Justification

**Under the existing authorization:** No. The Phase 4A.36 audit confirms:

- All governance statuses remain unchanged (T2 UNRESOLVED)
- No new evidence was discovered that would alter the T2 status
- The original historical T2 failure remains unlocated across all prior search phases (4A.33, 4A.34, 4A.35)
- The permitted static inspection found no demonstrable discrepancy between test expectations and implementation behavior
- All authorization boundaries are preserved (no runtime, DB, Docker, migration, or source-inspection operations authorized or performed)

**Further investigation would require:** Separate authorization to (a) inspect restricted artifacts (migration 12_aggregates.sql, stage12-backfill.sh), (b) execute tests against a PostgreSQL instance, or (c) access runtime/container evidence. Without such authorization, T2 must remain UNRESOLVED.

## 6. Confirmation of No Operations

**Confirmation that no files were modified and no runtime/database operations occurred:**

- `git diff --check`: Clean (no whitespace errors introduced)
- `git status --short`: Shows only pre-existing modifications to tracked files + 2 new untracked documentation files (PHASE_4A_34 and PHASE_4A_35 reports)
- No `git commit`, `git reset`, `git checkout`, `git stash`, or `git clean` operations performed
- No test execution (`python3 ... test_*.py`)
- No SQL against PostgreSQL
- No Docker/Compose commands
- No migrations executed
- No source code, test, documentation, or configuration files modified (the 2 new .md files are untracked additions; no existing files were edited or deleted)
- No secrets, credentials, or environment-variable values accessed or revealed

**Verdict:** ✓ Fully confirmed. The audit period is clean.

## 7. Final Assessment

**Phase 4A.35 is sufficiently reliable to serve as the current static evidence record.**

**T2 status:** Must remain UNRESOLVED unless new, direct evidence establishes otherwise.

**Rationale:**
- The report is factually accurate with traceable evidence for every finding
- All line references are exact and directly sourced
- Assertions are correctly described as code-inspected, not runtime-passed
- Refresh-helper behavior is not overstated
- test_12_aggregates.py inspection complied with the original permitted scope
- No implications are made that the original T2 failure was recovered or a root cause established
- All governance boundaries are preserved
- Zero runtime/DB/migration operations were performed

The Phase 4A.35 report serves as the authorized static inspection record for T2-related test and design expectations, with the explicit and consistent status that T2 remains UNRESOLVED and the original historical failure remains unlocated.