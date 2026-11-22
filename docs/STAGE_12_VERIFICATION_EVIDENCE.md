# Stage 12 — Verification Evidence

Status: **UNPOPULATED — NO VERIFICATION EXECUTED**

This document is the durable evidence index required by decision D9. It is a
template only. No Stage 12 migration, refresh, backfill, preflight, or test has
been executed against the isolated environment, and no `[T]` result may be
recorded as passing from session history alone.

Repository checkpoint: `master@7f8201b5550b2716cca578baa0f05e3cd9932ea0`.
Template date: `2026-10-20`.

G2 implementation controls are present in the working tree, but no probe was
executed and no verification result is claimed. See §1.2.

## 1. Authorization and target identity

| Item | Required record | Observed |
|---|---|---|
| Explicit execution authorization | Date, scope, approver | G2 probe-only approval recorded and reaffirmed in §1.1; reaffirmation recorded time `2026-10-21T17:03:40Z`. Production execution authorization: not granted. |
| Verification target | `nms_stage12_test`, port `55436`, project `nms-stage12-test` | Pending |
| G2 disposable probe target | `nms_s12gate2`, port `55437`, project `nms-s12gate2` | Controls implemented in the working tree; not executed. |
| Environment mode | `first-use` or approved `rerun` | Pending |
| Migration `01`–`11` external SHA-256 manifest | Path and hash | Unavailable. Probe-only exception `R-PROV-01` recorded in §1.1; no independent manifest is claimed. |
| Targeted diff checksum | Path and hash | Pending |
| Migration `12` checksum | Value stored in ledger | Pending |
| Approved retention margin, operation ceiling, and statement timeout | Owner-approved values and basis | Pending |
| Preflight result | Command, timestamp, outcome | Pending |
| Protected-resource check | Main/Stage 11/probe untouched | Pending |

### 1.1 G2 probe-only approval and `R-PROV-01` exception

- Local tracking reference: `LOCAL-G2-RPROV01-001` — locally assigned; not an
  external approval reference.
- Approval source: explicit approval by Bhaskar J Mudoi in this ChatGPT
  conversation.
- Approver identity: Bhaskar J Mudoi.
- Approver role: Owner.
- Approval method: explicit approval in this ChatGPT conversation; no signature
  or external approval-system artifact.
- Reaffirmation: the owner reaffirmed this existing approval in this ChatGPT
  conversation. The recorded/captured time of that reaffirmation is the UTC
  approval timestamp below. The reaffirmation carries the same reference,
  scope, validity, and single-use terms; it does not widen them.
- UTC approval timestamp: 2026-10-21T17:03:40Z
  - This value records the actual time of the owner's reaffirmation of the
    approval recorded in this section. It is not a recovered timestamp for the
    earlier approval, which remains unrecoverable and is not claimed here.
    Format: ISO 8601 with a UTC offset.
  - The recorded time is not invented, changed, or backdated. The owner
    supplied it immediately after reaffirming the approval, and the
    current-time source recorded it at that moment. No tool, script, or agent
    generated, guessed, or back-dated it.
  - The field above carries the timestamp only; the validator applies a strict
    full-expression parse to the value of this field, so no backticks or
    trailing text may appear on the line
    (`db/tests/s12gate2_env.py`).
  - The captured timestamp is bounded: the validator accepts a capture at
    most 24 hours old and rejects one more than 5 minutes in the future
    (`db/tests/s12gate2_env.py`).
  - The approval is single-use. A probe attempt consumes it atomically and
    records the consumption in the local, gitignored ledger
    `.s12gate2-approval-ledger.jsonl` (mode 0600). A second attempt is
    refused while the ledger records a consumption for this reference.
  - The reference is fixed. `LOCAL-G2-RPROV01-001` is not rotated by tooling,
    and the validator requires that exact reference in the record, so a
    "new reference" is not an available recovery. No tool resets the ledger:
    recovering from a consumed approval is an owner decision recorded in
    this document (an owner-reviewed ledger review plus a fresh UTC
    capture), performed manually and never as an automated action.
  - Freshness and single use are separate conditions. The captured timestamp
    must be at most 24 hours old and at most 5 minutes in the future to
    start an environment or a probe attempt. An expired approval does not
    block teardown capture or cleanup: those still require the approval
    content and scope, the exact target identity, the protected-resource and
    protected-port guards, the `01`–`12` ledger checksum gate, and the
    evidence-directory rules. Expiry never re-enables a probe attempt,
    because reuse is blocked by the recorded consumption, not by the clock.
- Validity: single-use; expires after the probe attempt or immediately on any
  stop condition.
- Scope: acceptance of residual provenance risk `R-PROV-01` for the disposable
  Stage 12 runtime probe only; environment `nms-s12gate2`; migrations `01`–`12`
  only inside that environment; solely for P0–P4 verification, evidence
  capture, and teardown.
- Baseline: local Git checkpoint `7f8201b`; migrations `01`–`11` recorded as
  unchanged against `HEAD` and local hashes recorded as matching the database
  ledger. This is a local consistency baseline only and is not an independently
  trusted historical baseline.
- Risk cross-reference: `docs/STAGE_12_RESIDUAL_RISK_ADDENDUM.md` §9.
- Not authorized: production migration-12 retry; access to or modification of
  protected Stage 11, main Stage 12, or existing Stage 12 probe environments;
  refresh-policy registration; backfill; changes to migrations `01`–`11`,
  credentials, grants, or default privileges; commit, push, or release.
- Separate artifact, separate scope: an owner approval artifact for the
  isolated Stage 12 migration-12 path (`.stage12-migration12-approval`, mode
  0600, validated by `db/tests/stage12_migration12_approval.py`) is NOT this
  approval and does not authorize the disposable probe. `LOCAL-G2-RPROV01-001`
  authorizes only the disposable `nms-s12gate2` probe; the migration-12
  artifact authorizes only one owner-approved migration-12 attempt against
  `nms_stage12_test`. Neither authorizes production.
- Status: approval recorded and reaffirmed at the UTC approval timestamp
  above. Preparation state: `.env.s12gate2` has been provisioned with
  owner-only permissions and passed non-disclosing validation, and the
  evidence directory `/home/nmsadmin/nms-s12gate2-evidence` has been prepared
  as an owner-owned, empty `0700` directory. `PSQL_CMD` still has to be bound
  to the approved wrapper in the eventual execution shell, and the G2
  execution-time guard checks — approval validity window, Docker context and
  inherited-override checks, protected-port matrix, target absence and image
  identity — have not passed, so runtime readiness is not established and no
  attempt is authorized by this record. This approval is not a production
  release authorization.

### 1.2 G2 probe implementation status

- Status: controls implemented in the working tree; no probe, migration,
  Docker stack, refresh job, backfill, or database command has been executed.
- Implementation record: `docs/STAGE_12_G2_PROBE_IMPLEMENTATION.md`.
- Implemented controls: isolated `nms-s12gate2` Compose identity, strict
  environment and runtime-override validation, approved-wrapper/image binding,
  fail-closed guard, init ledger/checksum gate, scoped migration runner, P0–P4
  probe, direct-capture guard/approval checks, sanitized evidence capture,
  scoped teardown, and non-mutating controls checks.
- Target identity: project `nms-s12gate2`; container `nms-db-s12gate2`; volume
  `nms-pgdata-s12gate2`; database/user `nms_s12gate2`; port `55437`; image
  `timescale/timescaledb:2.15.3-pg16`.
- Implemented but unverified at runtime: P0 wrapper/passfile behavior, P1
  background job under `CONNECTION LIMIT 0`, P2 retention drops and dynamic
  chunk counts, P3 future-chunk/ACL/RLS and all-six tenant-query behavior, and
  P4 SQLSTATE `53300` plus signal-safe password cleanup.
- Execution prerequisites: capture the UTC approval timestamp, create a
  mode-0600 `.env.s12gate2` with a non-placeholder password, set `PSQL_CMD` to
  the approved absolute wrapper, confirm the Docker context and
  inherited-environment guard, confirm ports `55433`–`55437` are free, and pass
  the non-mutating controls checks and source checks.
- Stop conditions: approval mismatch, guard failure, target identity mismatch,
  checksum drift, P0–P4 failure, any broad grant/default-privilege need, any
  migration `01`–`11` change, or any protected-resource/scope expansion.
- Production status: not authorized.

Never record passwords, signing/HMAC keys, tokens, or unredacted connection
strings. Redact command output before storing it.

## 2. Evidence log

Record one row per case. A missing or ambiguous result is a failure, not a
pass. A blocked assertion is recorded as blocked.

| Case | Result | Command/script | Timestamp (UTC) | Evidence path | Notes |
|---|---|---|---|---|---|
| Preflight | Pending | — | — | — | — |
| G2 P0 wrapper/passfile | Pending | `scripts/s12gate2-run.sh probe` | — | — | Not executed. |
| G2 P1 background retention job | Pending | `scripts/s12gate2-run.sh probe` | — | — | Not executed. |
| G2 P2 retention interactions | Pending | `scripts/s12gate2-run.sh probe` | — | — | Not executed. |
| G2 P3 all-six future chunks/ACL/RLS/tenant queries | Pending | `scripts/s12gate2-run.sh probe` | — | — | Not executed. |
| G2 P4 direct-login barrier | Pending | `scripts/s12gate2-run.sh probe` | — | — | Not executed. |
| Migration fresh/rerun | Pending | — | — | — | — |
| Future-chunk ACL matrix | Pending | — | — | — | — |
| Refresh-policy registration | Pending | — | — | — | — |
| Refresh-policy all-target preflight and pre-existing job snapshot | Pending | — | — | — | — |
| Refresh-policy partial-registration report and recovery | Pending | — | — | — | — |
| Refresh-policy concurrent-registration lock | Pending | — | — | — | — |
| Refresh retention margin/boundary guards | Pending | — | — | — | — |
| 5m/1h hierarchy | Pending | — | — | — | — |
| Backfill range producer exit/count/malformed-output refusal | Pending | — | — | — | — |
| Backfill tier selection and 5m checkpoint coverage | Pending | — | — | — | — |
| Backfill source align/overlap/gap and target alignment checks | Pending | — | — | — | — |
| Backfill budget, structural ceiling, and timeout | Pending | — | — | — | — |
| Backfill lock, overlap, and completed-rerun behavior | Pending | — | — | — | — |
| Backfill/checkpoint recovery and safe resume | Pending | — | — | — | — |
| Input/timeout refusal before mutation | Pending | — | — | — | — |
| Hourly frozen tail unchanged | Pending | — | — | — | — |
| Counter D8/D10 caller | Pending | — | — | — | — |
| Runner failure/retry/lock | Pending | — | — | — | — |
| Stage 11 regression under Stage 12 | Pending | — | — | — | — |

## 3. Required artifacts

- Preflight and identity output showing only the isolated target was used.
- Migration ledger before/after and checksum values, including the fail-closed
  init gate that requires exactly versions `01`–`12` with matching checksums.
- Job definitions, including owner, schedule, offsets, and bounded windows.
- The explicit retention margin and evidence that boundary-touching refresh
  windows were refused without changing jobs.
- Refresh-policy preflight evidence for all six targets and the pre-existing
  job snapshot, plus a partial-registration report identifying pre-existing,
  created, and failed views without changing pre-existing jobs.
- Evidence that concurrent refresh-policy registration was refused by the
  dedicated advisory lock and that a test-only induced failure requires the
  test-mode gate.
- Backfill tier, range, batch, operation-budget, statement-timeout, margin, and
  computed structural-ceiling inputs, plus refusal evidence for out-of-bounds
  ranges, exhausted budgets, nonzero/malformed range-producer output, and
  unexpected range counts.
- Evidence that completed checkpoint ranges are not refreshed again, and that
  drift, partial overlap, misalignment, insufficient 5-minute coverage, and
  source-checkpoint gaps are refused before refresh or checkpoint writes.
- Resume evidence showing that a missing source checkpoint refreshes only the
  missing range and leaves completed checkpoint rows unchanged.
- Before/after evidence that hourly history older than 90 days is unchanged.
- Aggregate/materialization/chunk ownership and ACL matrices before and after
  refresh, including a newly created future chunk.
- Checkpoint table contents after each interruption and at completion.
- Aggregate moment/hierarchy query results.
- Caller status/rate results for 5-minute and 1-hour tiers, including
  no-context, tampered-context, invalid-tier, and privilege-denial cases.
- Runner failure, retry, and advisory-lock contention output.
- Stage 11 regression results under the Stage 12 target.
- Redacted logs sufficient for an independent reviewer to reproduce each
  result.
- Confirmation that no commit or push occurred.

## 4. Acceptance rules

- A case passes only with the approved preflight identity, matching expected
  status/rate within the approved tolerance, and safe negative behavior.
- Retention and backfill guard cases pass only when refusal happens before
  mutation and the before/after jobs or checkpoints are unchanged.
- Refresh-policy partial-registration evidence must show that jobs existing
  before the attempt were not removed or reconfigured, and must identify any
  job created by the failed attempt for explicit operator recovery. Registration
  across the six targets is not atomic and must not be claimed as atomic.
- Range-generation evidence must show the producer exit status, expected and
  actual line counts, full timestamp validation, and cleanup of the bounded
  staging file. Malformed or incomplete producer output is a failure.
- `[V]` historical probe findings and `[T]` new results must be labeled
  separately.
- C3 octet conversion/capping, C8/C10 reboot/uptime-wrap classification, exact
  64-bit database arithmetic, strict aggregate-endpoint gap claims, and
  compression testing remain blocked unless separately approved.
- Any failure requires an owner-reviewed correction and a new evidence run;
  do not overwrite failed evidence or report a blocked case as passed.

## 5. Current conclusion

No Stage 12 verification conclusion is available. The environment may exist,
but existence and implementation are not evidence of correctness. No
independent numeric operation ceiling, statement timeout, or retention-margin
value is approved; live verification must not proceed without an owner decision
and separate execution authorization.

Checkpoint verification is structural and data-presence based. The checkpoint
table has no source-dataset identity or unforgeable completion marker, so the
schema alone cannot prove that a completed range reflects unchanged historical
source data. Establishing that stronger authority requires schema or permission
changes that were not authorized; any residual limitation must be recorded as
blocked, not reported as passed.
