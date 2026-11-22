# Stage 12 — Residual Risk Addendum

Read-only scope audit and documentation cleanup record.

- Repository checkpoint: branch `master`, HEAD
  `7f8201b5550b2716cca578baa0f05e3cd9932ea0`.
- Audit date: `2026-10-20`.
- Baseline date: `2026-10-20`.
- Purpose: preserve the useful safety-hardening information that was
  temporarily appended to the two owner-approved Stage 12 documents, after
  those appended sections were removed in the owner-approved documentation
  cleanup. This file is the separate addendum authorized for residual-risk
  documentation; it does not alter any approved decision or verification
  criterion.

## 1. Trusted single-user VM assumption and residual exposure

- The VM is assumed to be used by a single trusted interactive account.
- Even with owner-only file permissions, any process running as that same
  user can read `.env.stage12-test` and the process environments of pipeline
  children (for example, credential-bearing environment variables used by the
  live database check) through `/proc/<pid>/environ`.
- Existing mitigations: the env file is mode 600, owned by the effective
  user, not a symlink, not tracked by Git, and covered by a deny rule in
  `.gitignore`; child processes receive only an explicit allow-list
  environment that never includes the main database URL or credential
  variables; credentials are never written to argv, stdout, or logs.
- Requirement: do not run untrusted same-UID workloads during live
  verification. Protection against same-UID exfiltration is not claimed.

## 2. Credential protections in place

- Env and approval files are opened once with `O_NOFOLLOW` (required on this
  Linux VM) and validated with `fstat` on the same descriptor that is read:
  regular file, owner equal to the effective user, and env mode with no
  group/other bits while remaining owner-readable; approval mode exactly 0600.
  There is no lstat-then-open fallback.
- Approval files must contain exactly `database=nms_stage12_test_runner_fail`
  and a UTC ISO-8601 `approved_at` no more than 24 hours old; no supported
  entrypoint creates approval files.
- Parsing is bounded and non-executable, and refusals never echo file
  contents, approval contents, connection strings, or credentials.

## 3. Main-database fingerprint: coverage, exclusions, limitations

- The read-only fingerprint captures, per run: the migration ledger
  (`public.schema_migrations`), schemas, relations, columns, default
  expressions, indexes, constraints, functions/procedures, triggers,
  policies, types, views/materialized views, extensions, sequences, and every
  row of every base table and materialized view in non-system schemas
  (including Timescale chunks and materialization tables), streamed through
  server-side named cursors and hashed incrementally.
- Excluded global or non-database state: roles and role membership,
  tablespaces, database-level settings, large objects, system catalogs, TOAST
  physical storage, planner statistics, WAL, replication slots, transaction
  IDs, comments, and physical row layout.
- Concurrency limitation: each capture runs in a read-only REPEATABLE READ
  transaction, giving a consistent snapshot per capture, but concurrent DML,
  DDL, sequence use, maintenance, Timescale background jobs, or server-version
  changes can change the fingerprint between the pre-check and post-check.
- A matching fingerprint detects persistent changes visible to these queries;
  it does not prove that the main database was never accessed.
- The session and transaction `search_path` are pinned to
  `pg_catalog,public` so no object is resolved through an inherited or
  environment-controlled search_path.

## 4. Subprocess timeout behavior and remaining limitations

- The guard preflight is bounded at 300 seconds; the suite parent preflight is
  bounded at 300 seconds; each suite test is bounded at 1800 seconds.
- Children run in their own process group; on timeout the runner sends
  SIGTERM, waits a 10-second grace period, then sends SIGKILL, and always
  reaps the child.
- In runner-failure mode, a child failure, timeout, or exception never skips
  the main-database post-check (it is attempted in a `finally` block).
- Remaining limitations: termination covers the child's process group, but a
  process that deliberately daemonizes into a new session could escape group
  termination; timeout durations are fixed constants and would need owner
  review to change; only the guard and suite entrypoints are timeout-bounded
  in this way.

## 5. Static/offline validation results (as reported)

These results were produced by static/offline validation only; they were not
re-run during the documentation cleanup and they are not live verification.

- Static checker: OK across bash syntax (3 scripts), Python AST/syntax,
  10/10 offline tests, empty-manifest refusal, semantic Compose validation,
  strict env-example key set, env file safety metadata, 11/11 frozen
  migrations unchanged, empty targeted migration diff, historical lock key
  `nms-migrations-01-11` preserved, no `nms-migrations-01-12`, and
  `git diff --check`.
- Offline tests cover the env parser, env identity, approval validator, env
  file safety (single-open `fstat` validation), child environment allow-list,
  manifest parser, Compose allowlists, fingerprint helpers, timeout handling
  (bounded child termination), and live-check argument refusals.
- Refusal paths returned rc=2 as expected: suite empty manifest, bootstrap
  empty manifest, missing approval file, invalid live-check arguments, invalid
  preflight mode, and control-script unexpected arguments.

## 6. Outstanding live-only checks

The following still require live execution and separate explicit
authorization; they were not executed and must not be reported as passing:

- Read-only psycopg live database identity check against PostgreSQL 16.
- Docker/Compose acceptance of the hardened Compose validator.
- Real timeout/termination behavior with a hung child process.
- Fingerprint SQL validity and performance against the live database.
- Approval timestamp/path behavior under the live clock.
- Guard import-time enforcement during a live preflight.

## 7. Restoration baseline and limits

- The two owner-approved documents were restored by deleting the uniquely
  identified appended sections "Safety-hardening audit addendum [A]", leaving
  257 lines in the decision record and 697 lines in the verification plan;
  no earlier content was changed.
- The complete original pre-append document bytes were unavailable: both
  documents are untracked, with no Git history, stash entry, or backup copy.
  Restoration was therefore achieved by removing the known appended sections,
  and exact cryptographic restoration against the entire original files
  cannot be claimed.
- Post-cleanup SHA-256 baselines (`2026-10-20`):
  - `docs/STAGE_12_DECISION_RECORD.md`:
    `ccb5947f46338899d2bf4cfac20f2d6714164245d117d6a139d14f836d9bf728`
  - `docs/STAGE_12_VERIFICATION_PLAN.md`:
    `42a4fcf532b2bf5b9d166b4f1d33ff9f911db6a956077103520030d06d202a5e`

## 8. Post-audit Stage 12 implementation changes

The Stage 12 source implementation was added after the audit above. These
changes have **not** been fully statically validated, executed, or live-verified;
section 5 therefore describes the earlier hardening baseline, not the current
Stage 12 diff. Non-mutating controls checks cover the approved-wrapper binding,
migration checksums, runtime overrides, port/image guards, and source contracts;
they are not runtime evidence.

Residual items introduced or made explicit by the implementation:

- Refresh-policy registration and backfill now execute as
  `app_tenant_cagg_owner`, a dedicated LOGIN role that owns the caggs and
  materializations. `app_tenant_owner` remains NOLOGIN and receives only view
  `SELECT`. The following are unverified and release-blocking: dedicated-owner
  background-job startup; `CONNECTION LIMIT 0` compatibility; direct-login
  refusal; raw-source RLS visibility for cross-tenant refresh; no unintended
  role memberships; future raw-chunk inheritance; future aggregate-chunk
  ownership/ACLs; and whether aggregate chunk creation requires `CREATE` on
  `_timescaledb_internal`.
- The dedicated owner is intentionally allowed to read all three raw metric
  sources for refresh/backfill via role-specific parent-table RLS policies.
  Stage 11 established that RLS is not propagated to chunks, so the owner's
  inherited raw-chunk `SELECT` can read all tenants directly; this is an
  accepted trusted-owner risk, not tenant access. If the policy proves too
  broad or the role becomes interactively reachable, the isolation model fails
  and requires an owner-approved correction.
- No broad `ALTER DEFAULT PRIVILEGES` is used for `_timescaledb_internal`.
  If future chunks are not owned/ACL'd as expected, or if future aggregate
  chunk creation requires schema `CREATE`, the design fails closed and requires
  an owner-approved correction; silent broad grants are not an acceptable
  fallback.
- Migration `12` adds no custom aggregate indexes. TimescaleDB default-index
  behavior and access paths remain unmeasured; no performance claim is made.
- The new D10 caller, D8 privilege revocation, policy/backfill scripts, and
  target-aware runner/test changes are untested. The earlier static/offline
  results did not cover them.
- No database, Docker, preflight, or live test was executed during
  implementation.

## 9. `R-PROV-01` — Missing independent migration checksum baseline

- **Risk ID:** `R-PROV-01`.
- **Description:** No independent, owner-approved SHA-256 manifest, signed
  release tag/commit, or archived release artifact is available for migrations
  `01`–`11`. The local Git checkpoint `7f8201b` is unsigned and is not an
  independently trusted historical baseline.
- **Local evidence only:** Migrations `01`–`11` are recorded as unchanged
  against `HEAD`, and their local hashes are recorded as matching the database
  ledger. This is local consistency evidence, not independent provenance.
- **What would close the gap:** an owner-approved, independently verifiable
  SHA-256 manifest for migrations `01`–`11` (and for `12` once it is
  baselined) that carries an issuer identity, an issue timestamp, and an
  out-of-band verification channel — for example a signed release tag or an
  archived release artifact whose digest the owner verified from a separate
  system. A manifest generated from the current working tree, or from the
  local `7f8201b` checkpoint, does **not** satisfy this requirement and must
  never be presented as independent provenance.
- **Impact:** Probe results may not be attributable to an owner-approved
  historical release. The provenance gap remains unresolved.
- **Probe-only acceptance:** The G2 approval recorded in
  `docs/STAGE_12_VERIFICATION_EVIDENCE.md` §1.1, under locally assigned
  reference `LOCAL-G2-RPROV01-001`, accepts this risk for the disposable
  `nms-s12gate2` probe only. The approval is single-use and expires after the
  probe attempt or immediately on any stop condition. Its UTC approval
  timestamp requires capture.
- **Production status:** Not accepted. A production migration-12 retry remains
  blocked pending a separate release authorization that explicitly addresses
  `R-PROV-01`.
- **Conditions:** No independent manifest may be manufactured or represented as
  authoritative. The probe must remain confined to `nms-s12gate2`; production
  retry, refresh-policy registration, and backfill remain separately
  unauthorized.
- **Scope separation:** the owner approval artifact for the isolated Stage 12
  migration-12 path (`.stage12-migration12-approval`, validated by
  `db/tests/stage12_migration12_approval.py`) is a separate authorization
  with a separate scope. It never grants the disposable probe, and
  `LOCAL-G2-RPROV01-001` never authorizes a migration against
  `nms_stage12_test` or any production target. Neither artifact accepts
  `R-PROV-01` for production.
- **Implementation status:** The isolated gate2 Compose, guard, migration
  runner, P0–P4 probe, evidence capture, scoped teardown, and offline static
  tests are implemented in the working tree under
  `docs/STAGE_12_G2_PROBE_IMPLEMENTATION.md`. No probe or database command was
  executed. Runtime acceptance of `R-PROV-01` remains pending, and the UTC
  approval timestamp still requires capture.
- **Documentation effect:** This section records a residual risk and its
  probe-only acceptance. It does not alter approved decisions or verification
  criteria.

## 10. Post-review residual limitations (static only)

Recorded by an independent source review of the W1–W6 hardening. These are
**source-level** observations: no runtime validation was performed, nothing
below is runtime evidence, and Gate 2 execution remains unauthorized.

### 10.1 Closed by the remediation

- **Approval ledger read** is now performed through a single `O_NOFOLLOW`
  descriptor that is validated with `fstat` on that same descriptor, so the
  content cannot be swapped between a stat call and the read.
- **Approval ledger durability** now fsyncs the file *and* its parent
  directory. A durability failure is fatal: the consumption is never reported
  as recorded, and the caller must treat the approval as consumed, because
  the entry may already be on disk. Single-use consumption is not claimed to
  be durable unless both operations succeed.
- **Approval timestamp parsing** requires exactly one
  `- UTC approval timestamp:` field and matches the value with a strict
  full-expression parse. Duplicate fields and trailing text are refused
  instead of being silently truncated.
- **The Gate 2 approval content validator carries no clock parameter.**
  The 24-hour/5-minute window lives in a separate freshness helper, so the
  content path cannot widen or narrow the window, and an expired approval no
  longer blocks teardown capture. This is scoped to the Gate 2 validator
  (`db/tests/s12gate2_env.py`); the separate Stage 12 runner-failure approval
  validator (`db/tests/stage12_env.py`) is a different artifact with its own
  validation and its own test-only clock parameter, and is unaffected.
- **Passfile URL parsing** converts malformed URL and port values into
  sanitized `PassfileError` messages that never echo the URL, the host, or
  the password.

### 10.2 Retained limitations

- **The migration-12 owner artifact is Unix-UID scoped, not owner-identity
  scoped.** Any process running as the same user can produce a conforming
  artifact. This matches the single-trusted-user assumption in section 1 and
  is not an identity control.
- **`MIGRATIONS_DIR` remains an environment override** in the main Stage 12
  runner, so the applied migration bytes are operator-chosen. The Gate 2
  runner pins its migration directory. This affects content provenance, not
  the migration-12 approval gate.
- **The Stage 12 preflight still exports `PGPASSWORD`** into a child
  process environment. It is not placed in an argument list, but it remains
  readable through `/proc/<pid>/environ` by a same-UID process, as recorded in
  section 1.
- **Teardown requires `PSQL_CMD`** because the guard binds the approved
  wrapper. A teardown run in a shell that has not exported it fails closed
  and leaves the target for owner-directed cleanup.
- **`PSQL_CMD` in the main Stage 12 runner is not bound** to the approved
  Gate 2 wrapper, which cannot be reused there because it hard-codes the
  gate2 host, port, and database identity.
- **The single-use approval has no automated reset and no reference
  rotation.** After a recorded consumption, further attempts are refused
  until an owner-reviewed ledger review is recorded manually.
- **The `app_crypto` reachability check in P3 is conditional**: it applies
  when the schema and table exist. Both are created by migration `11_rls`, so
  in a Gate 2 database the check is meaningful; when they are absent the
  aggregate owner cannot reach them by definition.
- **A torn ledger write blocks all approvals.** A malformed ledger is refused
  as ambiguous and requires owner review; there is no automated repair.
- **The runner-order assertions are textual source-order evidence only.**
  They compare statement positions in `db/scripts/migrate.sh`; they do not
  demonstrate the execution order, the filesystem behavior of the stale-temp
  sweep, or any runtime effect, and the runner was never executed.
