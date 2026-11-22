# Stage 12 — Verification Plan (OWNER-APPROVED)

Repo at approval: `master@7f8201b5550b2716cca578baa0f05e3cd9932ea0`.
Approval date: `2026-10-19`.
Status: implementation in the working tree; verification pending.

This plan does not authorize migration/refresh/backfill execution or test
execution. Migration `12` and the Stage 12 harness are implemented in the
working tree, but every verification item remains actionable only after the
go/no-go checks in this document and explicit execution authorization.
Implementation decisions D1–D10 are recorded in the decision record §1.1; they
refine execution without relaxing any verification criterion.

Legend:
- `[O]` owner-approved decision or plan requirement.
- `[V]` previously verified on the pinned platform.
- `[T]` requires implementation and verification under this plan.
- `[B]` blocked pending a separate allow-list, collector contract, or owner
  approval.

## 1. Approved scope and preconditions [O]

- Decisions C1–C10, D1–D10, and this verification plan are owner-approved. See
  `docs/STAGE_12_DECISION_RECORD.md`.
- The verification target is the six continuous aggregates, tenant query
  functions, bounded/resumable backfill, counter-rate evaluation, retention,
  and the runner integration for migration `12`.
- Migrations `01`–`11` are frozen byte-for-byte. The historical advisory-lock
  key remains `nms-migrations-01-11`.
- No stage of this plan may modify the shared, Stage 11, or port-55435 probe
  environments.
- C3 leaves octet-specific bytes-to-bits conversion and speed capping blocked
  until an exact metric allow-list is separately approved.
- C8/C10 leave reboot classification and uptime-wrap assertions blocked until
  the `sys_uptime` collector contract is established.
- Aggregate compression testing is deferred and out of scope for Stage 12
  because compression is disabled initially. Do not run compression tests or
  change compression settings.
- A failed precondition is a stop condition, not a reason to bypass a guard.

## 2. Isolated environment and safety guards [O]

### 2.1 Target environment

| Item | Required value |
|---|---|
| Compose project | `nms-stage12-test` |
| Container | `nms-db-stage12-test` |
| Service | `db-stage12-test` |
| Database | `nms_stage12_test` |
| Host port | `55436` |
| Volume | `nms-pgdata-stage12-test` |
| Compose file | `docker-compose.stage12-test.yml` |
| Env file | `.env.stage12-test` |
| Image | `timescale/timescaledb:2.15.3-pg16` |

### 2.2 Protected resources

The preflight and all test harnesses must refuse to operate on:

- Shared: `nms_test`, `nms-db-test`, `nms-pgdata-test`, host port `55433`,
  `docker-compose.db-test.yml`.
- Stage 11: `nms_stage11_test`, `nms-db-stage11`, `nms-pgdata-stage11`,
  host port `55434`, `docker-compose.stage11-test.yml`.
- Port-55435 probe: `nms_stage12_probe`, `nms-db-stage12`,
  `nms-pgdata-stage12`, project `nms-stage12-probe`, host port `55435`.
  The probe container/volume are exited and must not be started, reused,
  renamed, or deleted.

`nms-pgdata-stage12-test` is a new, distinct volume. It must never resolve to
or alias `nms-pgdata-stage12`.

### 2.3 First-use mode

- Require the target Project, container, and volume to be absent.
- If `nms-pgdata-stage12-test` exists, fail closed. Do not reuse, rename, or
  delete it.
- If the project or container exists, fail closed. Do not adopt it.
- Confirm port `55436` is unused.
- Record the Docker context and resolved Compose project before creation.
- Creation of the environment is a separate authorized action, not part of
  this documentation approval.

### 2.4 Rerun mode

- Require positive identity verification before any command:
  - Project label `com.docker.compose.project=nms-stage12-test`.
  - Container identity `nms-db-stage12-test` and service `db-stage12-test`.
  - Volume label `com.docker.compose.project=nms-stage12-test`.
  - Volume label `com.docker.compose.volume=pgdata-stage12-test`.
  - Live database name `nms_stage12_test` on port `55436`.
- Any missing or conflicting label, name, port, or database is a hard failure.
- Do not recreate a volume or container to "repair" a mismatch.

### 2.5 Runner-failure test mode

- Requires a separate explicit execution approval and the isolated test
  environment already verified by rerun-mode checks.
- The only permitted destructive/failure database is
  `nms_stage12_test_runner_fail`, created from the same project/container/
  volume/port.
- The main database `nms_stage12_test` must be verified untouched after the
  failure test.
- No wildcard database name, no automatic fallback, and no use against shared
  or Stage 11 resources.
- The runner-failure harness is implemented in
  `db/tests/test_12_runner_failure.sh` and is usable only with separate
  explicit approval and the isolated failure-target guard.

## 3. Preflight checks [T]

Before any migration or test command, the preflight must:

1. Validate the mode: first-use, rerun, or approved runner-failure.
2. Validate the exact Compose project, service, container, volume, database,
   port, and image.
3. Reject every protected name/port listed in section 2.2.
4. Reject a nonexistent or mismatched volume in rerun mode.
5. Reject an existing target volume in first-use mode.
6. Reject a running protected container or a listener on a protected port.
7. Confirm the Docker context and Compose file being used, and reject an
   environment override that points elsewhere.
8. Confirm the database identity after connection, not merely the container
   name.
9. Emit a clear failure and exit nonzero without creating, deleting, or
   modifying anything when a guard fails.

Test cases:

- `E1` first-use success when all target resources are absent.
- `E2` first-use refusal when the target volume exists.
- `E3` first-use refusal when the target project/container exists.
- `E4` refusal on protected shared, Stage 11, or probe names/ports.
- `E5` rerun success only with matching labels and database identity.
- `E6` rerun refusal on a missing or wrong label.
- `E7` rerun refusal on a wrong database name or port.
- `E8` runner-failure refusal without explicit approval.
- `E9` runner-failure refusal when the main database identity is not intact.
- `E10` every refusal leaves the filesystem, Docker resources, and databases
  unchanged.

## 4. Migration, runner, and backfill verification [T]

### 4.1 Fresh migration through 12

1. Capture an external SHA-256 manifest of migrations `01`–`11`.
2. Capture a targeted diff of migrations `01`–`11` only.
3. Run the preflight in first-use mode.
4. Create the isolated environment.
5. Apply migrations `01`–`12`.
6. Recompute the external SHA-256 manifest and targeted diff.
7. Verify migration `12` is recorded in `schema_migrations` with the runner's
   checksum semantics.
8. Verify no migration `01`–`11` file content changed.
9. Verify the six aggregates, tenant functions, jobs, and checkpoint tables
   exist as specified.

A whole-directory cleanliness check is not valid once migration `12` is
untracked. Only the targeted frozen-file checks apply.

Test cases:

- `M1` fresh migration succeeds.
- `M2` all six aggregates exist with the expected source graph.
- `M3` migration `12` is present and checksum-valid.
- `M4` migrations `01`–`11` are byte-identical to the captured manifest.
- `M5` no unexpected schema object is created outside the approved scope.

### 4.2 Completed rerun

- Run the runner again after a fully completed migration/backfill.
- Expect a no-op: no refresh, no aggregate row change, no checkpoint rewrite,
  no job change, and no checksum change.
- Compare aggregate row counts and stable checkpoint state before/after.

Test cases:

- `M6` completed rerun is a no-op.
- `M7` checksum state is unchanged by a completed rerun.
- `M8` a completed rerun does not register or alter refresh jobs.

### 4.3 Incomplete checkpoint resume

- Interrupt backfill after at least one 5-minute range but before completion.
- Rerun migration/backfill in the approved resume path.
- Verify only missing ranges are processed; no duplicates and no lost ranges.
- Repeat at each checkpoint phase: pre-write, mid-write, and post-write.

Test cases:

- `M9` resume after interruption completes the missing ranges.
- `M10` resume does not duplicate completed ranges.
- `M11` a crash during checkpoint write leaves only the old or new complete
  checkpoint, never a partial value.
- `M12` 1-hour backfill starts only after its 5-minute source ranges are
  complete.

### 4.4 Failure and retry

- Use only the approved runner-failure database.
- Exercise a controlled migration failure and confirm transaction rollback.
- Confirm the main database is untouched.
- Confirm retry uses the same historical advisory-lock key and does not leave
  a session holding it.

Test cases:

- `M13` failed migration leaves no partial schema in the failure database.
- `M14` main database is untouched after failure testing.
- `M15` retry succeeds after a controlled failure.
- `M16` advisory-lock contention fails safely and the lock key is
  `nms-migrations-01-11`.
- `M17` no mixed-version runner path silently uses a different lock key.

### 4.5 Static and runner gates

- Run the existing static validation gates against the new migration.
- Update Stage 11 test counts or environment-aware expectations only if the
  approved implementation requires it; do not edit migrations `01`–`11`.
- Verify the expected count changes from 11 to 12 in the Stage 12 environment.

Test cases:

- `M18` static gates pass with migration `12`.
- `M19` runner test-suite expectations pass in the isolated environment.
- `M20` existing Stage 11 suites still pass under the new test environment.

## 5. Aggregate, privilege, retention, and backfill verification [T]

### 5.1 Continuous-aggregate transaction boundaries

Previously verified `[V]`:

- `WITH DATA` creation fails inside a transaction on the probed platform.
- `refresh_continuous_aggregate` fails inside a transaction.
- `WITH NO DATA` creation under temporary RLS disable/restore works.

Still required `[T]`:

- Verify migration `12` creates all six aggregates `WITH NO DATA` inside the
  migration transaction.
- Verify RLS is restored before commit on every affected raw hypertable.
- Verify no refresh is registered or executed inside the migration
  transaction.
- Verify post-commit refresh runs outside a transaction.

Test cases:

- `A1` all aggregates are created without data in the migration transaction.
- `A2` RLS is enabled and restored on every affected raw hypertable.
- `A3` no in-transaction refresh occurs.
- `A4` post-commit refresh succeeds for the 5-minute tier.
- `A5` post-commit refresh succeeds for the 1-hour tier from the 5-minute
  aggregate.

### 5.2 PostgreSQL RLS policy DDL versus refresh-policy registration

These are separate checks and must not be conflated.

Previously verified `[V]`:

- PostgreSQL RLS policy DDL inside a transaction was accepted for the
  exercised policies.

Still required `[T]`:

- Verify TimescaleDB continuous-aggregate refresh-policy registration inside
  and outside a transaction.
- If registration inside a transaction fails, verify the approved
  outside-transaction registration path.
- Verify policy registration is idempotent or safely rejected on rerun.

Test cases:

- `A6` RLS policy DDL transaction behavior is re-confirmed.
- `A7` refresh-policy registration behavior is tested separately.
- `A8` no transaction failure silently leaves a partially registered job.
- `A9` rerun does not duplicate refresh jobs.

### 5.3 Ownership, grants, RLS, and future chunks

The owner-approved remediation introduces `app_tenant_cagg_owner`, a dedicated
LOGIN role used only as the aggregate/background-job owner. It must not be a
superuser, create databases/roles, replicate, bypass RLS, inherit, or have a
password. It must have no membership in `app_tenant_owner`, `app_role`,
`svc_ingest`, `nms_auth`, `nms_api`, or `nms_worker`. `CONNECTION LIMIT 0` is a
proposed interactive-login barrier and must be proven compatible with
TimescaleDB background workers; direct-login refusal and job startup are
separate assertions.

Previously verified `[V]`:

- Cagg view ownership transfer works. TimescaleDB 2.15.3 source indicates the
  supported transfer propagates to the internal views and materialization
  hypertable; direct internal-materialization ownership transfer remains
  unsupported.
- The NOLOGIN `app_tenant_owner` could not register a retention job; the failure
  was `permission denied to start background process as role
  "app_tenant_owner"` / `Hypertable owner must have LOGIN permission...`.
- Ownership change did not break a pre-existing registered refresh job in the
  probe.

Still required `[T]`:

- Verify migration `12` creates the dedicated role with the approved attributes
  and zero memberships, and that its password is null.
- Verify `app_tenant_owner` remains NOLOGIN and receives only view `SELECT`; it
  retains raw-table ownership but has no aggregate materialization/chunk or
  checkpoint privileges and receives no additional internal-schema grant.
- Verify the dedicated owner owns all six cagg views and materialization
  hypertables after migration.
- Verify the role-specific raw-source RLS policies let the aggregate owner read
  both tenants for refresh/backfill without tenant membership or BYPASSRLS.
- Verify `app_role`, `svc_ingest`, and `nms_auth` remain denied direct access to
  views, materializations, and chunks.
- Force inserts that create future raw chunks and refreshes that create future
  aggregate chunks; verify raw-chunk inheritance/ACL, aggregate-chunk
  ownership/ACL, and that the dedicated owner can refresh/read again
  afterward. Determine whether aggregate chunk creation requires `CREATE` on
  `_timescaledb_internal`; if it does, stop for owner direction.
- Verify the checkpoint table grants the dedicated owner only `SELECT`/`INSERT`.
- Verify direct login is refused under the proposed configuration and that
  Timescale background jobs still start. If either fails, stop for owner
  direction.
- Verify the full privileged/unprivileged ACL matrix, not only the probe path.

Test cases:

- `A10` dedicated owner role attributes, no password, no memberships, and the
  proposed connection limit are recorded.
- `A11` current cagg/materialization ownership and `app_tenant_owner`
  view-only aggregate access match the approved model, while its raw ownership
  remains unchanged.
- `A12` `app_role`, `svc_ingest`, and `nms_auth` are denied direct `SELECT` on
  views, materializations, and chunks.
- `A13` dedicated-owner refresh succeeds after future raw/aggregate chunks
  exist; future raw chunks inherit the source `SELECT`; future aggregate
  chunks have the expected owner/ACL; and no undeclared schema `CREATE` grant
  is needed.
- `A14` no global `_timescaledb_internal` revoke is used; per-object denial
  preserves parent queries.
- `A43` raw-source RLS policies permit cross-tenant aggregate-owner reads while
  tenant row visibility remains unchanged; direct raw-chunk access stays
  aggregate-owner-only because Stage 11 does not propagate RLS to chunks.
- `A44` a direct connection as the dedicated owner is refused.
- `A45` checkpoint `SELECT`/`INSERT` is limited to the dedicated owner; other
  roles have no access.

### 5.4 Tenant isolation and functions

Previously verified `[V]`:

- `SECURITY DEFINER` tenant functions with explicit org/site predicates
  returned zero rows without context or with tampered context.
- Direct access was denied; `svc_ingest` lacked `EXECUTE`; admin without
  context returned zero rows.

Still required `[T]`:

- Re-verify on all six aggregates and all tenant query functions.
- Verify hardened `search_path` and no direct tenant grants.
- Verify tenant A cannot read tenant B rows through any aggregate path.
- Verify context failure returns zero rows rather than leaking an error or
  data.

Test cases:

- `A15` no-context calls return zero rows.
- `A16` tampered-context calls return zero rows.
- `A17` tenant A cannot read tenant B aggregate rows.
- `A18` direct view/materialization/chunk access is denied.
- `A19` only approved roles hold `EXECUTE` on tenant query functions.
- `A20` function `search_path` is hardened.

### 5.5 Retention and frozen hourly tail

Approved target `[O]`: raw 14 days, 5-minute 90 days, hourly 1 year. Hourly
history older than 90 days is frozen and not recomputable from retained
5-minute data.

Required `[T]`:

- Verify retention policies/jobs for all three tiers.
- Verify 5-minute retention drops only data older than 90 days.
- Verify hourly refresh uses a recent bounded window entirely newer than 90
  days.
- Verify no job attempts to refresh the frozen hourly tail after 5-minute
  source expiry.
- Verify dropping raw partitions does not drop the registered aggregates.

Test cases:

- `A21` 14-day raw retention behavior is correct.
- `A22` 90-day 5-minute retention behavior is correct.
- `A23` 1-year hourly retention behavior is correct.
- `A24` hourly refresh never reads beyond the retained 5-minute source.
- `A25` frozen hourly rows older than 90 days remain readable and unchanged.
- `A26` raw partition drops do not remove the continuous aggregates.

### 5.6 Bounded refresh and invalidation

Previously verified `[V]`:

- Dropping raw partitions did not drop the registered aggregates; forward
  refresh continued.
- Inserting only into the 1-hour aggregate did not invalidate it or force a
  refresh.
- Parent-only insert-select restored the 1-hour aggregate.
- Dropping raw data registered invalidation for the 5-minute aggregate.

Still required `[T]`:

- Verify bounded refresh windows and `materialized_only`/invalidation behavior
  in the actual Stage 12 definitions.
- Verify no unbounded refresh is scheduled by migration or retry.
- Verify stale/frozen windows are not silently reported as current.

Test cases:

- `A27` bounded refresh covers only the approved recent window.
- `A28` invalidated 5-minute rows are refreshed from retained raw data.
- `A29` hourly refresh derives from the refreshed 5-minute aggregate.
- `A30` a failed refresh does not advance the checkpoint or claim success.

### 5.7 Backfill recovery and checkpoints

Required `[T]`:

- Bounded, resumable backfill with durable checkpoints.
- 5-minute tier before 1-hour tier.
- Interruption at each checkpoint phase.
- Completed rerun is a no-op.
- Source data changed after a checkpoint is documented as not retroactively
  applied unless a separately approved recomputation path exists.

Test cases:

- `A31` backfill processes bounded batches.
- `A32` interruption after a 5-minute batch resumes without gaps/duplicates.
- `A33` interruption during checkpoint write is atomic.
- `A34` completed checkpoint makes rerun a no-op.
- `A35` 1-hour backfill waits for complete 5-minute source coverage.
- `A36` source mutation after checkpoint is not silently backfilled into a
  frozen window.

### 5.8 Aggregate moments and hierarchical preservation

Required `[T]`:

- Verify all six aggregates (`metric_if_5m_v1`, `metric_host_5m_v1`,
  `metric_sensor_5m_v1`, `metric_if_1h_v1`, `metric_host_1h_v1`,
  `metric_sensor_1h_v1`) contain the approved dimensions: organization/site, the applicable entity
  key (device, interface, or sensor), metric, and time bucket.
- Verify `sample_count`, `sum`, `min`, `max`, first value/timestamp, and last
  value/timestamp are present with the approved semantics and types.
- Verify uptime moments are present only where the source table provides
  `sys_uptime`; do not synthesize them for sources without it and do not
  assume width, units, or wrap behavior (C8).
- Verify hierarchical hourly aggregates preserve the 5-minute sum/count and
  min/max, and derive first/last value/timestamp from the earliest/latest
  source samples without loss or double counting.
- Verify the same moments remain correct after refresh/invalidation and after
  new chunks appear.

Test cases:

- `A37` all six aggregates expose the approved dimensions.
- `A38` all required moments exist with correct semantics and types.
- `A39` uptime moments match source-table applicability; none are synthesized.
- `A40` hourly sum/count/min/max match the corresponding 5-minute rollup.
- `A41` hourly first/last value/timestamp match the earliest/latest source
  samples.
- `A42` moments remain correct after refresh/invalidation and new chunks.

## 6. Counter-rate verification [T]

### 6.1 Metadata and units

- `interfaces.speed_bps` is the canonical speed source (C1).
- Keep poller normalization changes out of Stage 12.
- Missing/unknown speed yields a computed rate with `cap_unknown` (C2/C9).
- No bytes-to-bits conversion or speed cap is applied to an octet metric until
  its exact allow-list is separately approved (C3).
- `monitoring_profiles.interval_sec` is used for gap enforcement only where
  its applicability is established (C4). Otherwise gap status is
  `gap_unknown` and no strict gap compliance is claimed.
- Do not infer metric units or octet status from metric names,
  `counter_bits`, or test fixtures.
- Do not assume `sys_uptime` width, units, or wrap behavior (C8).

### 6.2 Counter arithmetic definitions

For a pair of consecutive samples:

```text
M = 2^counter_bits
observed_decrease = last_value < first_value

if observed_decrease:
    D = last_value - first_value + M    -- one-wrap candidate
    additional = D + M                 -- additional-wrap candidate
else:
    D = last_value - first_value       -- no-wrap candidate
    additional = D + M                 -- possible additional full wrap

max_bytes = speed_bps * 1.05 * elapsed_seconds / 8
```

`max_bytes` is valid only for an octet metric with an approved allow-list and
a known speed. For non-octet or unapproved metrics, there is no valid
`max_bytes` bound.

Classification with a valid bound:

- `D > max_bytes` → `invalid_delta` or `cap_exceeded`, rate `NULL`.
- `D + M <= max_bytes` → `ambiguous_wrap`, rate `NULL` (C5).
- `D <= max_bytes < D + M`:
  - `observed_decrease = true` → `counter_wrap`, rate from `D`.
  - `observed_decrease = false` → ordinary/no-wrap `ok`, rate from `D`.

A single observed wrap additionally requires a decrease. A no-decrease pair
within the bound is ordinary and must not be labeled a wrap.

Classification without a valid bound:

- For 32-bit counters, return `NULL` with `ambiguous_wrap`; do not infer zero
  or an ordinary rate from equal or increasing endpoints.
- A decrease without a valid bound is ambiguous, not a definitive single wrap.
- For 64-bit counters with no valid `max_bytes` bound, additional wraps cannot
  be ruled out by the rate bound. Return `NULL` with `ambiguous_wrap`; do not
  return an ordinary or zero rate as reliable. This applies to equal,
  increasing, and decreasing endpoints.
- Exact 64-bit modulus arithmetic is covered only by numeric-unit tests.
  End-to-end database tests use status/tolerance assertions only and must not
  claim exact recovery beyond the 53-bit `DOUBLE PRECISION` significand.

Counter-wrap uncertainty and gap evidence are independent. `ambiguous_wrap`
describes an unresolved wrap count; `gap_unknown` describes missing
intermediate-gap evidence. One status must not be used as a substitute for the
other, and each test asserts the relevant deterministic outcome.

Special cases:

- Missing/invalid first or last value, time, or `counter_bits` → rate
  unavailable.
- Missing `sys_uptime` → uptime status unknown; never infer a reboot.
- Under C10, a decrease produces `uptime_discontinuity` and a `NULL` rate; do
  not set `confirmed_reboot`.
- A gap greater than `2.5 × expected polling interval` on consecutive raw
  samples → `gap_exceeded`, rate `NULL`, when interval applicability is
  established.
- If interval applicability is not established → `gap_unknown`; no strict gap
  compliance claim.
- Aggregate first/last endpoints cannot prove the maximum intra-bucket gap;
  set `gap_unknown` and do not use those endpoints to claim strict gap
  compliance.

### 6.3 Counter test matrix

| ID | Scenario | Expected |
|---|---|---|
| `R1` | Counter evaluation disabled or metadata unavailable | Disabled/unavailable, no fabricated rate |
| `R2a` | 32-bit single wrap, numeric-unit exact test: `first = 4294967295` (`M - 1`), `last = 1`, `M = 2^32` | `counter_wrap`; exact `D = 2` |
| `R2b` | Same single wrap through database `DOUBLE PRECISION` | `counter_wrap`; rate within approved tolerance |
| `R3` | Observed decrease, valid bound, `D <= max_bytes < D + M` | `counter_wrap`, rate from `D` |
| `R3b` | No decrease, valid bound, `D <= max_bytes < D + M` | Ordinary/no-wrap `ok`, rate from `D` |
| `R4a` | Observed decrease, valid bound, `D > max_bytes` | `invalid_delta`/`cap_exceeded`, `NULL` |
| `R4b` | Observed decrease, valid bound, `D + M <= max_bytes` | `ambiguous_wrap`, `NULL` |
| `R5` | 64-bit no-wrap, small exactly representable values, valid `max_bytes` bound | Ordinary `ok` and expected rate |
| `R6` | 64-bit large values beyond exact `DOUBLE PRECISION` precision | Numeric-unit exact; database status/tolerance only |
| `R7` | Decreasing non-wrapped gauge | `invalid_delta`, `NULL` |
| `R8` | Equal 32-bit endpoints, no valid bound | `ambiguous_wrap`, not zero |
| `R9a` | Equal 32-bit endpoints, valid bound with `max_bytes < M` | Ordinary zero rate |
| `R9b` | Equal 64-bit endpoints, valid bound | Ordinary zero rate |
| `R10` | Increasing 32-bit `D = M`, valid bound with `max_bytes >= D + M` | `ambiguous_wrap`, `NULL` |
| `R11` | Missing `counter_bits` | Unavailable, no rate |
| `R12` | Missing/invalid raw value | Unavailable, no rate |
| `R13` | Missing/invalid first or last timestamp | Unavailable, no rate |
| `R14` | Missing `sys_uptime` | Uptime unknown; not `confirmed_reboot` |
| `R15` | Unknown/missing speed with otherwise valid rate | Rate computed, `cap_unknown` |
| `R16` | Raw gap `> 2.5 × interval` with applicable interval | `gap_exceeded`, `NULL` |
| `R17a` | 32-bit increasing endpoints, no valid bound | `ambiguous_wrap`, `NULL` |
| `R17b` | 32-bit equal endpoints, no valid bound | `ambiguous_wrap`, not zero |
| `R18` | 32-bit observed decrease, no valid bound | `ambiguous_wrap`; not definitive single wrap |
| `R19` | Uptime decrease under C10 mode | `uptime_discontinuity`, `NULL`, not `confirmed_reboot` |
| `R20` | Reboot-specific classification | `[B]` until collector contract |
| `R21` | Uptime-wrap-specific classification | `[B]` until collector contract |
| `R22` | `sys_uptime` missing/zero/invalid | Unknown status, `NULL` uptime delta |
| `R23` | Counter unchanged across 5-minute and 1-hour tiers with `max_bytes < M` | Ordinary zero rate, not wrap |
| `R24` | Invalid delta outside plausible bound | `invalid_delta`/`cap_exceeded`, `NULL` |
| `R25` | No valid `max_bytes` bound on a 1-hour aggregate; counter wrap count unresolved | `NULL`, `ambiguous_wrap` |
| `R26` | Missing/not-applicable interval; no intermediate-gap evidence | `gap_unknown`; no strict gap compliance |
| `R27` | 64-bit counter, no valid `max_bytes` bound, additional wraps cannot be ruled out | `NULL`, `ambiguous_wrap`; no exact recovery claim |
| `R28` | Octet conversion/cap before allow-list approval | `[B]`; no bytes-to-bits conversion or cap |
| `R29` | Non-octet metric | Native-unit rate only; no bytes conversion |
| `R30` | Aggregate endpoints used for gap proof | `gap_unknown`; no strict gap compliance |

`R2a` arithmetic: `M = 2^32 = 4294967296`, `first = M - 1 = 4294967295`,
`last = 1`; `D = last - first + M = 2`.

### 6.4 End-to-end tenant caller (D10)

- `app_tenant.metric_if_counter_rate_query` is the only approved Stage 12
  counter-rate caller.
- It validates tenant context and joins the selected 5-minute or 1-hour
  aggregate to `interfaces.speed_bps` and
  `devices.monitoring_profile_id` → `monitoring_profiles.interval_sec`.
- It calls `public.metric_counter_rate` without `max_bytes` until the octet
  allow-list is approved; aggregate-endpoint gap status is `gap_unknown`.
- Direct aggregate/materialization/chunk access remains denied for
  `app_role` and `svc_ingest`; `svc_ingest` also lacks caller and helper
  `EXECUTE`.
- Add cases: caller returns correct 5-minute metadata and status; caller
  returns correct 1-hour metadata and `gap_unknown`; empty/no-context and
  tampered-context calls fail closed; invalid tier is rejected;
  `svc_ingest` is denied caller and helper `EXECUTE`.

## 7. Blocked assertions

The following are explicitly blocked and must not be reported as passing:

- Octet-specific bytes-to-bits conversion, speed capping, and octet allow-list
  behavior until the exact metric allow-list is separately approved (C3).
- `confirmed_reboot` and uptime-wrap classification until the collector
  contract is established (C8/C10). `uptime_discontinuity` mode is approved and
  may be tested.
- Exact 64-bit database arithmetic beyond the `DOUBLE PRECISION` significand.
- Claims that aggregate endpoints provide strict gap detection.
- Claims that hourly history older than 90 days can be recomputed from
  retained 5-minute data.
- Aggregate compression testing and compression-setting changes are deferred
  and out of scope for Stage 12 because compression is disabled initially.
- Any verification result that depends on modifying migrations `01`–`11`,
  using the protected environments, or creating the Stage 12 environment
  without authorization.

## 8. Pass/fail criteria and evidence [O]

A verification case passes only when:

- The preflight guard used the correct mode and identity.
- The observed result matches the expected status/rate within the stated
  tolerance.
- The relevant negative case also fails safely, where specified.
- No protected resource was accessed or changed.
- The evidence is sufficient for an independent reviewer to reproduce the
  result.

Evidence requirements:

- Record command, timestamp, environment mode, project/container/volume/
  database/port identity, and result.
- Preserve external SHA-256 manifests for migrations `01`–`11` and the
  targeted diff.
- Preserve redacted logs and query outputs; never record keys, HMAC material,
  passwords, tokens, or unredacted connection strings.
- Record aggregate definitions, job definitions, checkpoint state, and ACL
  matrices needed to substantiate pass/fail.
- Distinguish `[V]` prior probe findings from new `[T]` results.
- A missing or ambiguous result is a failure, not a pass.
- A blocked assertion is reported as blocked, never as passed.

## 9. Verified versus untested

Previously verified `[V]`:

- In-transaction `WITH DATA` creation fails; in-transaction refresh fails;
  `WITH NO DATA` under RLS disable/restore works.
- PostgreSQL RLS policy DDL transaction behavior for the exercised policies.
- Aggregate view ownership transfer works; direct materialization ownership
  transfer fails; TimescaleDB 2.15.3 source indicates the supported cagg
  transfer propagates to internal views/materialization. The NOLOGIN-owner
  background-job failure was observed; ownership change did not break a
  pre-existing probe refresh job.
- Global internal revoke denies direct access but breaks parent queries;
  per-object denial is required.
- Tenant-function isolation and direct-access denial on the probe.
- Raw-partition drops preserve aggregates; forward refresh; 1-hour
  invalidation behavior; parent-only insert-select restoration.
- `schema_migrations.checksum` exists and the runner stores/checks checksums.
- Historical advisory-lock key `nms-migrations-01-11`.

Still requiring verification `[T]`:

- Entire isolated environment and all preflight modes.
- Fresh migration `12`, checksum/frozen-file checks, completed rerun,
  incomplete resume, failure/retry, and lock compatibility.
- Dedicated aggregate-owner attributes/no memberships, `CONNECTION LIMIT 0`
  compatibility, direct-login refusal, and raw-source RLS visibility.
- Future raw-chunk inheritance, future aggregate-chunk ownership/ACLs, any
  required internal-schema `CREATE`, and the full ACL matrix.
- TimescaleDB refresh-policy registration, separately from RLS policy DDL.
- 5-minute retention with the hourly child, bounded refresh, and frozen tail.
- Aggregate moments and hierarchical hourly preservation (§5.8).
- Backfill interruption/recovery and checkpoint atomicity.
- Counter tests, including C10 `uptime_discontinuity` and the D10
  end-to-end caller.
- Performance/volume behavior sufficient for the owned environment only.

Blocked `[B]`:

- Octet conversion/capping until the exact allow-list.
- Reboot/uptime-wrap assertions until the collector contract.
- Exact 64-bit database arithmetic.
- Strict gap compliance from aggregate endpoints.
- Aggregate compression testing and compression-setting changes; compression
  remains disabled and is out of scope for Stage 12.

## 10. Go/no-go checklist

Before execution:

- [ ] Owner approval for C1–C10, D1–D10, and this plan is recorded.
- [ ] Explicit production execution authorization is given. The G2 probe-only
  approval does not satisfy this item.
- [x] G2 probe-only exception `LOCAL-G2-RPROV01-001` is recorded for
  `R-PROV-01`; the local `7f8201b` baseline is non-independent, and no
  independent manifest is claimed. This exception does not authorize
  production.
- [x] G2 disposable probe controls are implemented in the working tree:
  isolated Compose identity, fail-closed guard, scoped migration runner,
  P0–P4 probe, sanitized evidence capture, scoped teardown, and offline static
  tests. This is implementation, not runtime verification.
- [ ] The G2 approval UTC timestamp is captured.
- [ ] G2 execution-time guard passes, including Docker context, inherited
  overrides, protected ports/resources, and exact target identity.
- [ ] Target project/container/volume/database/port are confirmed absent for
  first use.
- [ ] Protected shared, Stage 11, and port-55435 probe resources are confirmed
  untouched.
- [ ] Environment mode is selected and matches the approved guard.
- [ ] Octet allow-list is either separately approved or octet tests remain
  blocked.
- [ ] `sys_uptime` contract is either established or reboot/uptime-wrap tests
  remain blocked under C10.
- [ ] Runner-failure mode has separate explicit approval if it will be used.
- [ ] No commit/push is planned as part of verification.

Stop immediately if:

- A protected name/port/volume matches.
- A rerun identity check fails.
- A first-use target already exists.
- Migration `01`–`11` checksums differ.
- The migration transaction attempts a refresh.
- A future chunk or direct access bypasses the approved ACL model.
- A blocked assertion would be required to declare success.

## 11. Outstanding blockers and status

- Stage 12 environment: created; existence is not verification evidence.
- Migration `12`: implemented in the working tree, not committed.
- Verification tests: not executed.
- Verification evidence: template created at
  `docs/STAGE_12_VERIFICATION_EVIDENCE.md`; no results recorded.
- Octet allow-list: not approved; C3 blocks octet conversion/capping tests.
- `sys_uptime` collector contract: not established; C8/C10 block
  reboot/uptime-wrap tests while approving `uptime_discontinuity`.
- Dedicated aggregate-owner role/attributes, direct-login refusal, and
  `CONNECTION LIMIT 0` compatibility: untested.
- Future raw/aggregate chunk privileges and any required internal-schema
  `CREATE`: untested.
- Aggregate moments and hierarchical hourly preservation: untested.
- Aggregate compression: deferred/out of scope; compression remains disabled
  and settings must not be changed.
- 5-minute retention with hourly child: untested.
- Refresh-policy registration: untested.
- Backfill/checkpoint recovery: untested.
- Runner compatibility with migration `12`: untested.
- Counter-rate tests: untested.
- Prior probe logs: absent; durable evidence must be recreated or accepted by
  the owner.
- Migrations `01`–`11`: frozen byte-for-byte.
- Advisory-lock key: `nms-migrations-01-11`.
- Commit/push: not performed.
