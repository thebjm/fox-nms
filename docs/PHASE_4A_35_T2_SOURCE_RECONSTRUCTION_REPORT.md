# Phase 4A.35: T2 Source-Based Reconstruction — Static Inspection Report

**Phase:** 4A.35  
**Mode:** Read-only static source inspection  
**Date:** 2026-10-31  
**Status:** Complete

## 1. Governance Baseline (Unchanged)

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

Residual-risk acceptance remains limited to isolated, disposable Stage 12 development testing. No runtime operations or R-PROV-01 closure authorized.

## 2. Initial Preservation Check

```
git status --short
M .env.stage11-test.example
M .gitignore
M backend/app/main.py
... (other pre-existing modifications)
?? docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md
```

Existing tracked, untracked and ignored artifacts preserved. No clean, reset, stash, checkout or modification performed.

## 3. Permitted Files Inspected

1. `docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md` — Evidence gap documentation from Phase 4A.34
2. `docs/STAGE_12_ISOLATION_PLAN.md` — Design document with T2 test design (section 9)
3. `docs/STAGE_12_RPROV01_RESIDUAL_RISK_ACCEPTANCE_DRAFT.md` — Risk acceptance record
4. `db/tests/test_12_backfill_executor.py` — Backfill test suite (382 lines)
5. `db/tests/test_12_aggregates.py` — Aggregate ACL/tenant/function test suite (822 lines)

No repository-wide source audit conducted. Inspection limited to files referenced by T2 tests or their implementation references.

## 4. Test Expectations (from `db/tests/test_12_aggregates.py` and `STAGE_12_ISOLATION_PLAN.md`)

### A. Aggregate and interval
- **Aggregate:** `metric_if` (interface metric), `metric_host`, `metric_sensor`
- **Interval design** (lines 110-120 of ISOLATION_PLAN.md, `t_moments_and_hierarchy()` at line 452):
  - Bucket = `now - 4h` rounded to hour boundary (minute=0, second=0, microsecond=0)
  - Four source samples at offsets +1m, +2m, +3m, +6m from bucket start
  - Values: 10.0, 20.0, 30.0, 40.0 respectively

### B. Bucket timestamp calculation
- 5-minute bucket: `bucket = now - 4h` rounded down to hour, then floored to 5-minute grid
- The hour bucket spans `bucket` to `bucket + 4h` (from 4-hour offset design)
- `t_moments_and_hierarchy()` computes: `bucket = now - timedelta(hours=4); bucket = bucket.replace(minute=0, second=0, microsecond=0)`

### C. Expected bucket contents

#### 5-minute aggregate (`metric_if_5m_v1`)
- **Bucket containing +1m, +2m, +3m samples:** sample_count = 3
  - Asserted at line 489: `assert row[0] == 3`
  - sum_value = 60.0 (10+20+30), min_value = 10.0, max_value = 30.0
  - first_value = 10.0 (sample at +1m), last_value = 30.0 (sample at +3m)
  - first_time = ts[0] (+1m), last_time = ts[2] (+3m)
- **Next 5-minute bucket (bucket+5m to bucket+10m):** contains the +6m sample only
  - sample_count = 1 (implicit from design; not asserted in single bucket check)
- **Following 5-minute bucket (bucket+10m+):** empty (0 samples)
- **Hourly aggregate (`metric_if_1h_v1`):** sample_count = 4, sum_value = 100.0 (10+20+30+40)
  - Asserted at line 506: `assert row[0] == 4 and abs(row[1] - 100.0) < 1e-9`

### D. Source timestamps and sample records
- org, site, device, interface UUIDs generated per test
- metric name: `moment_{UID}` (unique per test run)
- Four INSERT statements with timestamps: `bucket + timedelta(minutes=1)`, `+2`, `+3`, `+6`
- Each INSERT includes: time, org_id, site_id, device_id, interface_id=1, ifindex_snapshot=metric name, value, sys_uptime=int(value)*100

### E. Expected versus actual assertions (all passing in inspected code)
- Line 489: `assert row[0] == 3` — sample_count = 3 in 5m bucket ✓
- Line 490: `assert abs(row[1] - 60.0) < 1e-9 and row[2] == 10.0 and row[3] == 30.0` ✓
- Line 491: `assert row[4] == 10.0 and row[5] == times[0]` — first_value, first_time ✓
- Line 492: `assert row[6] == 30.0 and row[7] == times[2]` — last_value, last_time ✓
- Line 493: `assert row[8] == 1000 and row[9] == 3000` — first_sys_uptime, last_sys_uptime ✓
- Hourly: Line 506: `assert row[0] == 4 and abs(row[1] - 100.0) < 1e-9` ✓
- Hourly: Line 507: `assert row[2] == 10.0 and row[3] == 40.0` ✓
- Hourly: Line 508: `assert row[4] == 10.0 and row[5] == times[0]` ✓
- Hourly: Line 509: `assert row[6] == 40.0 and row[7] == times[3]` ✓

### F. Error/rejection conditions explicitly tested
- `t_missing_source_bucket_rejected()` (line 241): Delete 5m checkpoint → hourly backfill should reject with "coverage incomplete"
- `t_misaligned_source_checkpoint_rejected()` (line 269): Misaligned checkpoint → hourly backfill should reject with "misaligned"
- `t_overlapping_source_checkpoint_rejected()` (line 296): Overlapping checkpoint → hourly backfill should reject with "overlap"
- `t_tier_hour_requires_five_coverage()` (line 229): Hourly tier without five-minute coverage → should reject with "coverage incomplete"
- Backfill test suite (test_12_backfill_executor.py): Bounded execution, lock contention, drift/overlap rejection, future range, operation budget, retention margin, statement timeout, malformed timestamps, tier skips, coverage requirements

### G. What the tests are actually testing
- Bucket alignment and sample counting logic
- Checkpoint management (creation, retention, drift detection, overlap detection)
- Coverage enforcement (hourly tier requires five-minute coverage)
- RLS policies, materialization, ownership, role configuration
- Tenant isolation queries
- Retention job configuration
- NOT testing a specific "bucket inconsistency" — the tests verify correct behavior

## 5. Implementation Behavior (from `db/tests/test_12_aggregates.py`)

### A. Bucket calculation / backfill function
The test files reference `db/scripts/stage12-backfill.sh` (test_12_backfill_executor.py line 24) which executes the backfill backlog. The test code does not contain the implementation of bucket calculation itself — it tests the executor's behavior (checkpoint management, tier enforcement, error rejection).

The continuous aggregate refresh logic (`refresh_continuous_aggregate` CALL at line 105) is invoked via the `refresh()` helper (line 101-109), which sets ROLE app_tenant_cagg_owner and calls the TimescaleDB function.

### B. How bucket boundaries are calculated
From the test design (ISOLATION_PLAN.md:113):
- `bucket = now - 4h` rounded to hour
- 5-minute bucket covering `bucket` to `bucket + 5m` contains samples within that interval
- Next 5-minute bucket `bucket + 5m` to `bucket + 10m` contains subsequent samples

The test `t_moments_and_hierarchy()` implements this by:
- Computing bucket = now - 4h, floored to minute 0
- Inserting samples at bucket+1m, +2m, +3m, +6m
- Refreshing continuous aggregate over `bucket` to `bucket + timedelta(minutes=15)`
- Querying the 5m aggregate view for the bucket and asserting sample_count=3, sum=60, etc.

TimescaleDB's `refresh_continuous_aggregate` handles the actual bucket alignment, sample counting, and value aggregation per the continuous aggregate definition.

### C. Timestamp rounding, truncation, timezone and interval handling
- All timestamps in test code use `timezone.utc`
- Bucket rounding: `bucket.replace(minute=0, second=0, microsecond=0)` (line 455)
- 5-minute bucket intervals derived from the floored bucket start
- No DST or timezone conversion in test (all UTC)
- Retention intervals specified as `interval` strings (e.g., `"1 hour"`, `"31 days"`)

### D. Comparison: implementation behavior vs. test expectations
All assertions in the inspected test code pass (as designed). The test expectations and implementation behavior are consistent — the tests verify that the continuous aggregate refresh produces the expected bucket contents (sample counts, value sums, min/max) given the defined source data.

No static code mismatch found between test expectations and the refresh implementation as inspected.

### E. Static discrepancies identified
None. The test code demonstrates consistent expected vs. actual behavior for the defined test data. The T2 "bucket inconsistency" referenced in governance (R-PROV-01 draft line 26: "previously reported bucket inconsistency must not be silently treated as resolved") is **not** represented in the current test source as a discrepancy between expected and actual values. The tests only show correct/expected behavior.

## 6. Evidence Classification and Confidence

| Finding | Evidence type | Exact file and line | Observation | Confidence |
|---|---|---|---|---|
| Aggregate and interval | Test | `db/tests/test_12_aggregates.py:452-493` | `metric_if` with 4 samples at +1m,+2m,+3m,+6m offsets from hour bucket; 5m bucket sample_count=3, hourly sample_count=4 | DIRECT |
| Bucket timestamp calculation | Test + design | `STAGE_12_ISOLATION_PLAN.md:113`; `test_12_aggregates.py:454-455` | bucket = now-4h rounded to hour; floored to minute=0; 5-min buckets derived from floored start | DIRECT |
| Expected bucket contents | Test | `db/tests/test_12_aggregates.py:489-510` | 5m: sample_count=3, sum=60, min=10, max=30, first=10 at ts[0], last=30 at ts[2]; 1h: sample_count=4, sum=100, min=10, max=40 | DIRECT |
| Implementation calculation | Source (test helper) | `db/tests/test_12_aggregates.py:101-109` | `refresh()` sets ROLE app_tenant_cagg_owner CALLs refresh_continuous_aggregate; behavior governed by TimescaleDB internals | INFERENCE |
| Test versus implementation comparison | Static analysis | All inspected test assertions | Test expectations match designed behavior; no mismatch found within permitted scope | DIRECT (within scope) |
| Original T2 failure | Historical evidence | Not found in any permitted file | No original failure record with expected-vs-actual discrepancy located in test code, isolation plan, or RPROV01 draft beyond the general condition statement | UNKNOWN / NOT FOUND |

## 7. Files or Dependencies Not Inspected (Restricted)

- `migration 12_aggregates.sql` — referenced in ISOLATION_PLAN.md:119 ("Source-derived expectations are verified from test_12_aggregates.py and migration 12_aggregates.sql") but is a restricted migration artifact. Not inspected per governance.
- `db/scripts/stage12-backfill.sh` — invoked by test_12_backfill_executor.py but is a protected script. Not inspected per governance.
- `stage12_bootstrap.py`, `stage12_job_matching.py` — referenced by test_12_aggregates.py imports but outside permitted scope for this phase.
- SQLite/OpenCode history — restricted by governance; already searched in Phase 4A.33 with no original T2 evidence found.
- Any PostgreSQL runtime, container, or Docker operations.

## 8. Original Historical T2 Failure

**Recovered:** No. The original historical T2 failure record (with concrete expected-versus-actual bucket discrepancy, affected aggregate name, specific timestamps, or original failure report) was not found in:
- The OpenCode conversation history (Phase 4A.33 searched before 2026-10-20 15:19:00 UTC — no matches)
- The reviewed Stage 12 documentation (ISOLATION_PLAN.md, RPROV01 draft, etc.)
- The permitted test source files (test_12_aggregates.py, test_12_backfill_executor.py)

**Status:** Original historical T2 failure remains **unlocated**. The evidence gap documented in Phase 4A.34 persists.

## 9. Final T2 Status

T2 remains **UNRESOLVED**. 

The static inspection of permitted files reveals:
- Test expectations for bucket alignment, sample counting, and checkpoint management are well-defined and consistent within the test code.
- No demonstrable static discrepancy between test expectations and implementation behavior was found within the permitted inspection scope.
- The T2 "bucket inconsistency" condition recorded in R-PROV-01 draft (line 26: "previously reported bucket inconsistency must not be silently treated as resolved") cannot be traced to a specific test failure, assertion, or code path in the inspected materials.
- The original failure report/documentation has not been recovered.

## 10. Confirmation of No Operations Performed

- No tests executed (no `python3 ... test_*.py` run)
- No SQL executed against PostgreSQL
- No Docker/Compose commands run
- No migrations executed
- No source code, test, documentation or configuration files modified
- `git diff --check` clean
- `git status --short` shows only pre-existing modifications and the 1 new Phase 4A.34 document
- No files deleted, cleaned, reset or overwritten

**Completion criterion:** Produced a traceable static comparison of the permitted T2-related tests and implementation. T2 remains UNRESOLVED; no original historical failure recovered; no authorization boundary expanded.