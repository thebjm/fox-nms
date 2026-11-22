# Stage 12 — Aggregates + Counter-Rate Decision Record (OWNER-APPROVED)

Repo at approval: `master@7f8201b5550b2716cca578baa0f05e3cd9932ea0`.
Approval date: `2026-10-19`.
Migrations `01`–`11` remain frozen byte-for-byte.

This record documents owner approval only. It does not create the Stage 12
environment, implement migration `12`, modify migrations `01`–`11`, execute
verification tests, or authorize a commit.

Legend:
- `[A]` authoritative (`DATABASE_DESIGN` / `DATABASE_DESIGN_REV4` /
  `ARCHITECTURE` / existing migrations).
- `[O]` owner approval recorded by this file.
- `[V]` empirically verified on the pinned platform in a prior disposable
  probe/session.
- `[T]` approved requirement that still requires implementation and
  verification.
- `[B]` blocked pending a separate owner approval or collector contract.

## 0. Scope, environment, and safety [O]

- Stage 12 scope is the six metric continuous aggregates, counter-rate
  evaluation for 5-minute and 1-hour tiers, bounded/resumable backfill and
  checkpoints, and the verification plan in
  `docs/STAGE_12_VERIFICATION_PLAN.md`.
- Isolated environment (created; its existence is not verification evidence):
  database `nms_stage12_test`, host port `55436`, Compose project
  `nms-stage12-test`, container `nms-db-stage12-test`, service
  `db-stage12-test`, volume `nms-pgdata-stage12-test`, Compose file
  `docker-compose.stage12-test.yml`, env file `.env.stage12-test`, and image
  `timescale/timescaledb:2.15.3-pg16`.
- Protected environments and resources remain untouched:
  - Shared: `nms_test`, `nms-db-test`, `nms-pgdata-test`, host port `55433`,
    `docker-compose.db-test.yml`.
  - Stage 11: `nms_stage11_test`, `nms-db-stage11`, `nms-pgdata-stage11`,
    host port `55434`, `docker-compose.stage11-test.yml`.
  - Port-55435 probe: `nms_stage12_probe`, `nms-db-stage12`,
    `nms-pgdata-stage12`, project `nms-stage12-probe`, host port `55435`.
    The probe container/volume are exited and must not be reused or deleted.
- The future Stage 12 environment must support distinct first-use, rerun, and
  runner-failure modes:
  - First use requires the project, container, and volume to be absent. If the
    target volume or project/container already exists, preflight fails closed;
    it must not auto-reuse or delete it.
  - Rerun requires positive identity verification: expected project/container/
    volume labels, the expected database name, and the expected Compose
    identity. Any mismatch fails closed.
  - Runner-failure mode is restricted to the explicit allow-listed database
    `nms_stage12_test_runner_fail`, uses the same project/container/volume/port,
    and must leave `nms_stage12_test` untouched. It is not a general-purpose
    destructive mode.
- The historical advisory-lock key remains `nms-migrations-01-11`; it must not
  be renamed to `nms-migrations-01-12`.

## 1. Owner-approved decisions C1–C10 [O]

All decisions below were explicitly approved by the project owner on
`2026-10-19`. They are recorded as authoritative for Stage 12.

- **C1 — Interface-speed source.** Use the existing `interfaces.speed_bps` as
  the canonical interface-speed value. Keep poller normalization changes out
  of Stage 12.
- **C2 — Unknown speed.** When speed is unknown, compute an otherwise valid
  rate but mark the cap as unknown.
- **C3 — Octet conversion and capping deferred.** Defer octet-specific
  bytes-to-bits conversion and speed capping until an exact metric allow-list
  is separately approved. Do not guess metric units.
- **C4 — Polling interval applicability.** Use
  `monitoring_profiles.interval_sec` only where its applicability is
  established. Otherwise, gap status is unknown and the rate must not claim
  strict gap compliance.
- **C5 — Additional 32-bit wrap.** Return `NULL` with `ambiguous_wrap` when an
  additional 32-bit wrap cannot be ruled out.
- **C6 — Gap enforcement.** Enforce the `2.5 × expected polling interval` rule
  on consecutive raw samples. Do not claim strict gap detection from aggregate
  endpoints.
- **C7 — Retention.** Retain the target raw/5-minute/hourly retention of
  `14 days / 90 days / 1 year`, accepting that hourly history older than 90
  days is frozen and not recomputable from retained 5-minute data.
- **C8 — Uptime contract.** Do not assume `sys_uptime` width, units, or wrap
  behavior without evidence.
- **C9 — Missing speed history.** Use the available `interfaces.speed_bps` and
  document the limitation caused by missing speed history.
- **C10 — Uptime-discontinuity mode.** Approve `uptime_discontinuity` mode
  until the collector contract is established: a decrease produces
  `uptime_discontinuity` and a `NULL` rate; do not label it
  `confirmed_reboot`. Reboot- and uptime-wrap-specific assertions remain
  blocked until the contract is established.

Any recommendation not explicitly covered by C1–C10 remains unapproved.

## 1.1 Owner-approved implementation decisions D1–D10 [O]

Approved on `2026-10-20` for implementation in the working tree only; no
verification, migration execution, refresh, backfill, commit, or push is
authorized by these decisions.

- **D1 — Versioned names.** SQL identifiers are the six `_v1` views.
  Abbreviated `metric_*_5m` / `metric_*_1h` names are documentation aliases,
  not schema objects.
- **D2 — Refresh policies.** Migration `12` does not register refresh jobs.
  `stage12-refresh-policies.sh`/`.sql` register exactly six bounded policies
  outside an explicit transaction with caller-supplied windows and schedules,
  idempotent for identical jobs and fail-closed on duplicates/drift.
  `timescaledb.materialized_only = true` is a view property set by `ALTER
  MATERIALIZED VIEW`, never a policy-registration argument.
- **D3 — Backfill executor.** `stage12-backfill.sh` is the production
  bounded/resumable path. It requires explicit `--from`, `--to`,
  `--five-batch`, and `--hour-batch`; holds a session advisory lock; completes
  all 5-minute tiers before hourly; verifies 5-minute checkpoint coverage
  before hourly refresh; and records checkpoints only after successful
  refreshes. Completed ranges are not refreshed again.
- **D4 — Runner target.** `db/scripts/migrate.sh` accepts explicit
  `--target stage11|stage12`; Stage 11 remains the default. Stage 12 appends
  migration `12`, uses the matching preflight, and preserves the historical
  lock key and ledger semantics.
- **D5 — Least privilege / aggregate owner.** Refresh and backfill execute as
  `app_tenant_cagg_owner`, a dedicated LOGIN role that owns the Stage 12
  aggregate views and materializations. It has no password, no
  tenant/security-role membership, no superuser/createdb/createrole/replication/
  bypassrls/inherit, and a proposed `CONNECTION LIMIT 0`. `app_tenant_owner`
  remains NOLOGIN and receives only `SELECT` on the aggregate views. The
  dedicated owner receives raw-source `SELECT` with a role-specific RLS policy,
  required schema `USAGE`, and checkpoint `SELECT`/`INSERT`. No broad `ALTER
  DEFAULT PRIVILEGES` is used. `CONNECTION LIMIT 0` compatibility, future raw
  chunk inheritance, future aggregate chunk ownership/ACLs, and whether future
  aggregate chunk creation requires `CREATE` on `_timescaledb_internal` remain
  release-blocking verification items. If schema `CREATE` is required, stop for
  owner direction rather than granting it silently.
- **D6 — Indexes.** Migration `12` adds no custom aggregate indexes. The
  actual TimescaleDB default index inventory is documented and verified before
  any evidence-backed index proposal.
- **D7 — Regression.** Stage 11 live suites are target-aware and can run
  unchanged against the Stage 12 environment; migration files `01`–`11` stay
  byte-for-byte frozen.
- **D8 — Counter-rate privilege.** `svc_ingest` loses `EXECUTE` on
  `public.metric_counter_rate`; only `app_role` (tenant) and
  `app_tenant_owner` (internal caller owner) retain it.
- **D9 — Evidence.** Release-blocking probe evidence will be recreated in a
  separately authorized verification stage and recorded in
  `docs/STAGE_12_VERIFICATION_EVIDENCE.md`; no prior log is treated as
  present.
- **D10 — Counter-rate caller.** Add
  `app_tenant.metric_if_counter_rate_query` as an end-to-end tenant caller. It
  joins aggregate moments to `interfaces.speed_bps` and
  `devices.monitoring_profile_id` → `monitoring_profiles.interval_sec`, calls
  `metric_counter_rate`, returns speed/profile metadata, leaves `max_bytes`
  unset until an octet allow-list exists, and reports `gap_unknown` for
  aggregate endpoints. Only `app_role` receives tenant `EXECUTE`.

## 2. Approved aggregate and access architecture [O]

- Six versioned continuous aggregates:
  - `metric_if_5m_v1`, `metric_host_5m_v1`, `metric_sensor_5m_v1` derive from
    their respective raw hypertables.
  - `metric_if_1h_v1`, `metric_host_1h_v1`, `metric_sensor_1h_v1` derive from
    the corresponding 5-minute continuous aggregate.
- Continuous aggregates are created `WITH NO DATA`. Initial population and all
  later refreshes occur outside migration transactions.
- Migration creation must temporarily disable RLS on the affected raw
  hypertable as required, create the aggregate without data, and restore RLS
  before the migration transaction completes.
- The approved verification plan (§5.8) requires every aggregate to contain
  the approved dimensions and metric identity, `counter_bits` where
  applicable, `sample_count`, sum/min/max, first and last value/timestamp, and
  the uptime moments applicable to each source table. Hierarchical hourly
  aggregates must preserve those approved moments from the 5-minute tier.
  Exact column DDL is implemented in migration `12`. Migration `12` adds no
  custom aggregate indexes; actual TimescaleDB default indexes are recorded
  during verification before any evidence-backed index proposal (D6).
- Tenant access is through `SECURITY DEFINER` tenant query functions with
  explicit organization/site predicates, a hardened `search_path`, and
  `validate_context()` on every call. No direct tenant grants are permitted on
  aggregate views, materialization tables, or chunks.
- A dedicated `app_tenant_cagg_owner` owns the aggregate views and
  materializations so TimescaleDB background jobs have a LOGIN-capable owner.
  `app_tenant_owner` remains the NOLOGIN owner of the raw tables and
  `SECURITY DEFINER` functions and receives only `SELECT` on the aggregate
  views. The dedicated owner receives raw-source `SELECT` with a role-specific
  parent-table RLS policy, required schema `USAGE`, and checkpoint
  `SELECT`/`INSERT`; it gets no tenant/security-role membership. Stage 11 does
  not propagate RLS to chunks, so the trusted owner's inherited raw-chunk
  `SELECT` bypasses chunk RLS; this is not tenant access and the role must stay
  non-interactive. `app_role`, `svc_ingest`, and `nms_auth`
  must not receive direct `SELECT` on aggregate views, materializations, or
  chunks. Future raw-chunk inheritance, future aggregate-chunk
  ownership/ACLs, and any internal-schema `CREATE` requirement for aggregate
  chunk creation remain release-blocking verification requirements; do not
  assume future chunks need no manual grants or that `USAGE` alone is
  sufficient.
- Backfill is bounded and resumable through `stage12-backfill.sh`, with
  durable checkpoints. The 5-minute tier is populated before the 1-hour tier.
  An incomplete checkpoint resumes only the missing ranges; a completed rerun
  is a no-op and must not refresh, rewrite checkpoints, mutate aggregate rows,
  change jobs, or change checksum state.
- Migration `12` is added to the runner later without changing migrations
  `01`–`11`. The runner retains advisory-lock compatibility with the
  historical key `nms-migrations-01-11`.
- Raw, 5-minute, and hourly retention targets are 14 days, 90 days, and 1 year
  respectively. Hourly refresh must use a recent bounded window entirely newer
  than 90 days; older hourly history is retained but frozen.
- RLS remains enabled on raw hypertables. RLS policy DDL is distinct from
  TimescaleDB continuous-aggregate refresh-policy registration; approval of
  one does not verify the other.

## 3. Previously verified findings [V]

These findings come from prior disposable probe/session work on the pinned
platform. They are evidence for planning, not a claim that the full Stage 12
plan has been executed.

- `WITH DATA` continuous-aggregate creation fails inside a transaction on the
  probed hypertables; `refresh_continuous_aggregate` also fails inside a
  transaction; `WITH NO DATA` under temporary RLS disable/restore works.
- PostgreSQL RLS policy DDL inside a transaction was verified for the
  exercised policies. TimescaleDB continuous-aggregate refresh-policy
  registration was not verified.
- Hierarchical continuous aggregates can use a fixed 1-hour alias with an
  ordinal `GROUP BY`; the exercised definition was accepted.
- A global `_timescaledb_internal` revoke denied direct aggregate/
  materialization/chunk access and left owner refresh working, but it broke
  parent queries in the Stage 11 exercise. The approved approach is per-object
  denial, not global revocation.
- `ALTER MATERIALIZED VIEW … OWNER TO` works for the continuous aggregate
  view. TimescaleDB 2.15.3 source indicates this supported transfer propagates
  to the partial/direct views and the materialization hypertable; direct
  alteration of the internal materialization remains unsupported. Future
  chunks remain untested.
- Registering a retention policy while the cagg was owned by the NOLOGIN
  `app_tenant_owner` failed with `permission denied to start background process
  as role "app_tenant_owner"` / `Hypertable owner must have LOGIN permission to
  run background tasks.` The dedicated-owner remediation has not yet been
  executed.
- Changing aggregate ownership did not break the registered refresh job in the
  probe.
- `SECURITY DEFINER` tenant functions with explicit org/site predicates
  returned zero rows without context or with tampered context. Direct
  aggregate/materialization/chunk access was denied, `svc_ingest` lacked
  `EXECUTE`, and an admin role without tenant context returned zero rows.
- Dropping raw partitions did not drop the registered continuous aggregates;
  forward refresh continued. Inserting only into the 1-hour aggregate did not
  invalidate it and did not force a refresh; inserting into the 1-hour
  aggregate through a parent-table select restored it. Dropping raw data did
  register invalidation for the dependent 5-minute aggregate.
- `schema_migrations` has a `checksum TEXT NOT NULL` column; the runner reads,
  checks, and stores migration checksums.
- The historical advisory-lock key is `nms-migrations-01-11`.

Not verified: dedicated-owner background-job startup, `CONNECTION LIMIT 0`
compatibility with Timescale workers, direct-login refusal, raw-source RLS
visibility for cross-tenant refresh, future aggregate chunks after refresh,
5-minute retention with a dependent hourly aggregate, continuous-aggregate
refresh-policy registration inside or outside transactions, bounded
refresh-window behavior after 90 days, backfill interruption/recovery, runner
compatibility with migration `12`, or the full privileged/unprivileged ACL
matrix.

## 4. Behaviors still requiring verification [T]

- The complete isolated environment, preflight modes, first-use/rerun guards,
  and runner-failure database allow-list.
- Fresh migration through `12`, completed-rerun no-op behavior, incomplete
  checkpoint resume at each phase, failure/retry behavior, and advisory-lock
  compatibility with mixed runner versions.
- External SHA-256 verification of migrations `01`–`11` before and after a
  run, plus targeted diffs restricted to those files. A whole-directory
  cleanliness check is not valid once migration `12` is untracked.
- Continuous-aggregate creation/refresh transaction boundaries and the
  `WITH NO DATA` RLS disable/restore path.
- TimescaleDB refresh-policy registration and its transactional behavior,
  separately from PostgreSQL RLS policy DDL.
- Dedicated aggregate-owner role attributes, no memberships/password,
  `CONNECTION LIMIT 0` compatibility with background workers, and refusal of
  direct logins.
- Raw-source RLS visibility for the aggregate owner, without granting tenant
  memberships or bypassing RLS.
- Current and future chunk ownership/privilege behavior after refresh, and
  direct access denial for tenant roles.
- Tenant-query-function isolation, explicit predicates, hardened
  `search_path`, and absence of direct tenant grants.
- 5-minute retention with a dependent hourly aggregate, hourly refresh windows
  entirely newer than 90 days, and the frozen hourly tail.
- Aggregate moments and hierarchical hourly preservation as specified in
  verification plan §5.8.
- Bounded/resumable backfill, checkpoint recovery, completed-rerun no-op, and
  runner retry semantics.
- Counter-rate behavior with approved metadata. Octet-specific conversion and
  capping remain blocked by C3 until the exact allow-list is separately
  approved; missing speed produces a valid rate with an unknown cap.
- 64-bit exact counter arithmetic at the database boundary. Stored values are
  `DOUBLE PRECISION`; exact modulus arithmetic beyond the 53-bit significand
  must be covered by numeric-unit tests rather than end-to-end database
  assertions. When no valid maximum-rate bound exists and additional wraps
  cannot be ruled out, the deterministic outcome is `NULL` with
  `ambiguous_wrap`; an ordinary or zero rate must not be reported as reliable.
- Gap evidence from aggregate endpoints. When aggregate endpoints cannot
  establish intermediate polling gaps, the deterministic gap status is
  `gap_unknown`, not `ambiguous_wrap`; the two conditions are independent.
- Reboot classification and uptime-wrap tests. C10 approves
  `uptime_discontinuity` with a `NULL` rate; `confirmed_reboot` and uptime-wrap
  assertions remain blocked until the `sys_uptime` contract is established.

## 5. Exclusions and deferred items [O]

The following remain out of Stage 12 scope:

- FastAPI/API database wiring, pooler integration, authentication/RBAC
  integration, Redis/Streams, scheduler, poller, listener, and notifier.
- WinRM collection.
- `metric_defs` and any metric registry.
- Aggregates for `log_raw` or `metric_icmp`.
- Flow, SLA, PDF, or correlation features.
- Changes to migrations `01`–`11`.
- Changes to the shared `nms_test` environment or
  `docker-compose.db-test.yml`.
- K1/K2, B2, I2, R1/R3, `write_system_audit`, and human-attribution work,
  which remain deferred from prior stage records.
- Aggregate compression testing is deferred and out of scope for Stage 12
  because compression is disabled initially. Do not run compression tests or
  change compression settings.
- Test execution, refresh, backfill, verification evidence, commit, or push.
  Environment creation and migration `12` implementation were separately
  authorized and are recorded in the working tree only.

## 6. Verification status and approval record

- Owner approval: `2026-10-19` for C1–C10 and the Stage 12 Verification Plan;
  D1–D10 approved `2026-10-20` for working-tree implementation.
- Verification plan: `docs/STAGE_12_VERIFICATION_PLAN.md` (approved).
- Environment: created (not verification evidence).
- Migration `12`: implemented in the working tree, not committed.
- G2 disposable probe: controls implemented in the working tree for
  `nms-s12gate2` under `LOCAL-G2-RPROV01-001`; see
  `docs/STAGE_12_G2_PROBE_IMPLEMENTATION.md`. Not executed. The UTC approval
  timestamp still requires capture; production remains blocked.
- Verification tests: not executed.
- Evidence: prior P1–P5 probe logs are absent; the findings above remain
  session-history evidence until durable evidence is recreated or the owner
  accepts the recorded findings.
- Migrations `01`–`11`: frozen byte-for-byte.
- Advisory-lock key: `nms-migrations-01-11`.
- Commit/push: not performed.
