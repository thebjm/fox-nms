# Stage 12 G2 Disposable Probe — Implementation Status

Status: **IMPLEMENTED IN THE WORKING TREE — NOT EXECUTED**

Production migration 12, refresh-policy registration, and backfill remain
blocked. This document records implementation only; it is not verification
evidence and does not claim any runtime result.

## 1. Approval and scope

- Local tracking reference: `LOCAL-G2-RPROV01-001`.
- Approver: Bhaskar J Mudoi, Owner.
- Approval source: explicit approval in the ChatGPT conversation recorded in
  `docs/STAGE_12_VERIFICATION_EVIDENCE.md` §1.1.
- Scope: disposable `nms-s12gate2` probe only; migrations `01`–`12` inside that
  environment; P0–P4 verification, sanitized evidence, and teardown.
- Validity: single-use; expires after the probe attempt or immediately on any
  stop condition.
- UTC approval timestamp: **REQUIRES CAPTURE**. The guard refuses `init`,
  `probe`, `capture`, and `status` until the evidence record contains a
  captured UTC timestamp and the status line no longer says probe creation is
  blocked. The owner captures the value; no tooling infers, generates, or
  back-dates it. A captured timestamp is accepted for at most 24 hours and
  at most 5 minutes in the future.
- Single use: a probe attempt consumes the approval atomically and records
  the consumption in the local gitignored ledger
  `.s12gate2-approval-ledger.jsonl` (mode 0600). A second attempt is refused.
  Tooling performs no reset of the ledger, and the reference
  `LOCAL-G2-RPROV01-001` is fixed rather than rotated, so recovery from a
  consumed approval is an owner-reviewed, manually recorded decision.
- Freshness applies to starting work only: `init` and `probe` require a
  current timestamp. `capture`, `status`, and teardown require the approval
  content and scope but not a recent timestamp, so an expired approval cannot
  strand a disposable target. Every other capture and teardown gate is
  unchanged, and an expired approval never re-enables a probe attempt
  because reuse is blocked by the recorded consumption.
- Independent migration manifest: unavailable. The local `7f8201b` baseline is
  non-independent; `R-PROV-01` is accepted only for this disposable probe.
- Not authorized: production retry, protected Stage 11/main Stage 12/existing
  probe access or modification, refresh-policy registration, backfill,
  migrations `01`–`11` changes, credential/grant/default-privilege changes,
  commit, push, or release.

## 2. Implemented controls

| Control | Path | Purpose |
|---|---|---|
| Isolated Compose stack | `docker-compose.s12gate2.yml` | Project `nms-s12gate2`, service `db-s12gate2`, container `nms-db-s12gate2`, volume `nms-pgdata-s12gate2`, network `nms-s12gate2_default`, port `127.0.0.1:55437`, image `timescale/timescaledb:2.15.3-pg16`. |
| Environment template | `.env.s12gate2.example` | Exact gate2 identity; copy to mode-0600 `.env.s12gate2` and replace the placeholder password. |
| Environment validator | `db/tests/s12gate2_env.py` | Strict key set, identity, password, URL, Compose, passfile, approval-record, and `PSQL_CMD` validation, plus the single-use approval ledger. |
| Fail-closed guard | `db/tests/s12gate2_guard.py` | Docker context/override checks, protected port/resource checks, exact target identity, approved-wrapper binding, protected-resource snapshots, and teardown checks. |
| Migration runner | `db/scripts/s12gate2-migrate.sh` | Applies migrations `01`–`12` only to the guarded gate2 database, using a passfile and a distinct advisory-lock key. |
| P0–P4 probe | `db/tests/s12gate2_probe.py` | Gate execution, sanitized evidence, ledger verification, and teardown catalog capture. |
| PSQL wrapper | `db/scripts/s12gate2-psql-docker.sh` | Validates the local image ID/digest, runs psql by image ID with `--pull=never`, caller UID, read-only root, dropped capabilities, and only exact passfile/SQL-file mounts. |
| Control entry point | `scripts/s12gate2-run.sh` | `init`, `probe`, `capture`, `down`, and `status`; teardown is scoped to the exact project. |
| Static checks | `db/scripts/s12gate2-static-check.sh`, `db/tests/test_s12gate2_controls.py` | Non-mutating wrapper, migration, guard, runtime-override, approval, ledger, and source-contract checks. The older `test_s12gate2_static.py` suite is not part of the sanctioned validation path; it may only be run in an isolated temporary directory. |
| Migration-12 owner approval (separate scope) | `db/tests/stage12_migration12_approval.py` | Validates the owner artifact for the isolated `nms_stage12_test` migration-12 path. It is NOT `LOCAL-G2-RPROV01-001` and never authorizes the disposable probe or production. |

The existing main Stage 12 Compose stack, preflight, runner, guard, suite, and
`.env.stage12-test` are not reused or modified.

## 3. P0–P4 mapping

- **P0 — wrapper and passfile:** validates `PSQL_CMD` as the one approved
  absolute wrapper (owner/mode/SHA-256), creates a mode-0600 passfile in the
  repository temporary path, mounts only that file and the SQL file read-only,
  runs two psql commands without a password in argv or output, verifies
  identity, and removes the passfile in `finally`.
- **P1 — background retention job:** checks the aggregate-owner role attributes
  and zero memberships, confirms the 5-minute retention job owner, schedules
  the job every 5 seconds, waits up to 120 seconds for a successful background
  run, and restores the original job schedule.
- **P2 — retention interactions:** inserts synthetic raw data at 400, 100, and
  1 day, refreshes 5-minute and hourly aggregates, then runs the raw, 5-minute,
  and hourly retention jobs. It verifies old raw and 5-minute chunks are
  dropped, hourly data survives the 5-minute drop, 400-day hourly data is
  dropped by the 1-year policy, and 100-day hourly data survives it. The
  evidence reports measured values only: the before/after chunk counts and
  the observed row counts are read back from the database and assembled by
  the pure `_p2_summary` helper. No outcome label is hardcoded.
- **P3 — future chunks, ACLs, and RLS:** creates recent synthetic data for two
  tenants across raw interface, host, and sensor tables; refreshes all six
  aggregate views; checks raw/aggregate chunk ownership and ACLs; checks the
  checkpoint table grants; rejects PUBLIC/tenant grants; verifies
  internal-schema limits; confirms the aggregate owner sees both tenants under
  RLS; denies direct tenant reads of all six views; and exercises all six
  tenant-context query functions. P3 additionally verifies, for all six
  aggregates, that the materialization hypertable is readable by the aggregate
  owner and unreachable by the tenant owner; that the three
  `<table>_select_cagg_owner` RLS policies keep their exact shape; that the
  aggregate owner cannot reach `app_crypto` or `app_crypto.signing_keys`
  (these reachability checks apply when the schema and table exist — both
  are created by migration `11_rls`; when they are absent the aggregate owner
  cannot reach them by definition and the check is vacuously satisfied); that
  no PUBLIC or tenant default privileges exist on `_timescaledb_internal`; that
  all six tenant functions stay `SECURITY DEFINER` with a pinned
  `search_path=pg_catalog, pg_temp`; and that the counter-rate helper is not
  executable by `svc_ingest` or `nms_auth` and carries no PUBLIC grant.
- **P4 — direct-login barrier:** sets an ephemeral password for
  `app_tenant_cagg_owner`, requires direct login to fail with SQLSTATE `53300`
  and `CONNECTION LIMIT 0`, installs SIGTERM/SIGINT handlers, restores
  `PASSWORD NULL` using the original connection and a fresh connection if
  needed, verifies restoration, and reports an operator recovery instruction if
  cleanup cannot be verified. Uncatchable termination cannot be guaranteed to
  run cleanup.

## 4. Evidence and teardown

- `probe` writes `s12gate2-evidence.json` with per-gate status and sanitized
  details. It never writes passwords, connection strings, or raw environment
  contents. The attempt identifier and the approval-consumption state are
  recorded in the evidence file.
- `capture` performs the same guard and approval validation as `probe` and
  additionally verifies the exact `01`–`12` migration ledger and checksums
  against the reviewed migration files. A ledger drift records an incomplete
  capture (`capture_status="incomplete"`, non-zero exit) instead of a
  complete capture, so a capture can never be produced against a drifted or
  incomplete migration state. Capture validates the approval content and
  scope but not its freshness, so an expired approval cannot block a safe
  teardown capture; every other capture and teardown gate is unchanged.
- `down` requires an absolute evidence directory, writes
  `s12gate2-teardown.json`, snapshots protected resources, runs only
  `docker compose --env-file ... -f ... -p nms-s12gate2 down -v`, and verifies
  protected resources are unchanged. A failed or incomplete capture stops
  teardown and leaves the target for owner-directed cleanup.
  - Approval-content validation for the sanctioned teardown comes from the
    **capture step**: `down` refuses to continue unless `capture` succeeds,
    and `capture` validates the approval content and scope, the exact target
    identity, and the `01`–`12` ledger. The guard's teardown phase
    (`db/tests/s12gate2_guard.py`) independently enforces the protected-resource
    snapshot, the target-identity checks, and the protected-port matrix. A
    direct `s12gate2_guard.py teardown` invocation is not a sanctioned entry
    point and performs no approval check of its own; it must not be used to
    bypass the capture requirement.
- Teardown refuses to remove unrelated resources. The guard permits a stopped
  target or a partially created target volume/network only after exact label
  and identity checks, but `down` still requires a complete evidence capture;
  an uncapturable stopped/partial target stops for owner-directed cleanup.
- The evidence directory must already exist, be owned by the caller, have mode
  `0700` or stricter, and be empty for `probe`; it is never created or chmodded.
  `capture` permits only the known evidence filenames. Evidence files are mode
  `0600`. Direct `capture` performs the same target and approval validation as
  `probe`.
- If P4 password cleanup cannot be verified, the probe prints the operator
  recovery instruction to stderr, records it in the evidence file, appends a
  `p4_recovery_required` entry to the local approval ledger, and the control
  script surfaces the same instruction with a non-zero exit. Uncatchable
  termination (SIGKILL) can still prevent cleanup.

## 5. Implemented versus unverified

Source-reviewed and covered by non-mutating controls checks:

- Exact gate2 identity and Compose semantics.
- Strict env-file parsing, ownership, mode, and URL checks.
- Fail-closed Docker context, inherited-override, protected-port, and
  protected-resource checks.
- Approved-wrapper binding, image identity checks, and read-only mounts.
  The guard also requires `PSQL_CMD` to resolve to the approved wrapper, so a
  direct probe invocation cannot bypass the binding.
- Init ledger/checksum gate, direct-capture guard/approval checks, all-six P3
  coverage (including materialization access, raw RLS policy shape, signing-key
  inaccessibility, internal default privileges, `SECURITY DEFINER` plus pinned
  `search_path` on all six tenant functions, and counter-rate helper
  privileges), P4 password cleanup, P2 measured chunk and row counts, and
  evidence-directory restrictions.
- Scoped migration runner and scoped teardown source contracts.
- No broad default privileges or migrations `01`–`11` changes were introduced.
- The Stage 12 migration runner requires a separate owner approval artifact
  before any preflight, Docker, or psql call, and no longer places the
  database URL in a process argument list.

Unverified until execution:

- P0 `PSQL_CMD`/passfile compatibility with the actual approved wrapper.
- P1 compatibility of TimescaleDB background workers with `CONNECTION LIMIT 0`.
- P2 actual retention drops and interaction behavior.
- P3 future aggregate chunk creation across all six views; if TimescaleDB
  requires `CREATE` on `_timescaledb_internal`, stop for owner direction
  instead of granting it.
- P3 tenant-context query execution for all six functions and all-six ACL/RLS
  matrices.
- P4 signal-safe cleanup and the fresh-connection recovery path.
- P4 exact SQLSTATE `53300` and role connection-limit message.
- Docker/Compose runtime behavior and health-check timing.
- Any claim that the probe passed.

## 6. Execution prerequisites

1. Capture the original UTC approval timestamp in
   `docs/STAGE_12_VERIFICATION_EVIDENCE.md` §1.1 using ISO 8601 with a UTC
   offset (for example `2026-10-21T12:00:00Z`) and update its status line.
   The owner supplies the value; no tooling may infer, generate, or back-date
   it. The capture is valid for at most 24 hours and is consumed by the first
   probe attempt.
2. Create `.env.s12gate2` from `.env.s12gate2.example`. Owner procedure, run
   with `umask 077`:
   - `cp .env.s12gate2.example .env.s12gate2` then `chmod 600 .env.s12gate2`;
     the file must be a regular file owned by the effective user, never a
     symlink, and never contain an `export` line.
   - Replace the placeholder password with a unique value of at least 16
     characters that matches the accepted character set (letters, digits and
     `. _ ~ ! ^ & * + = -`; no `$`, no whitespace, no `change-me`). The
     `DATABASE_URL` value must match the same password and the exact gate2
     identity, host `127.0.0.1`, port `55437`, database `nms_s12gate2`.
   - Never display, echo, log, or commit the file. Validate it without
     printing secrets:
     `python3 -B db/tests/s12gate2_env.py --env-file .env.s12gate2 --check`
     (add `--validate-approval` to check the approval record). The
     `--print-psql-cmd` output is a filesystem path, not a secret.
3. Set `PSQL_CMD` to the approved absolute wrapper
   `db/scripts/s12gate2-psql-docker.sh`; arbitrary executables and `/bin/sh` are
   refused. The wrapper owner, mode, and SHA-256 must match the reviewed values.
   If the wrapper file is ever changed, the reviewed SHA-256 in
   `db/tests/s12gate2_env.py` must be re-approved before use.
4. Confirm Docker context is `default` and no inherited `DOCKER_*`, `COMPOSE_*`,
   `PG*`, `PSQL*` (except `PSQL_CMD`), `PYTHON*`, or `DATABASE_URL` override is
   present.
5. Confirm ports `55433`–`55437` are free. At implementation review time, port
   `55436` was listening, so the guard refuses to start. During an existing
   target check, only exact target port `55437` is permitted, and only when it
   belongs to the exact running target.
6. Confirm the protected Stage 11, main Stage 12, and existing probe resources
   are identified and must remain untouched.
7. Run the non-mutating controls check, `bash -n` checks, Python AST checks,
   and `git diff --check`; review the source diff before any execution. Do not
   run the legacy file-creating static suite as runtime proof.
8. The Stage 12 migration-12 path is separate and is not exercised by the
   probe. `db/scripts/migrate.sh --target stage12` refuses to do anything
   until a valid owner artifact (`.stage12-migration12-approval`, mode 0600,
   keys `database`, `scope`, `approved_at`, `approved_by`) is present and valid.
   That artifact is not `LOCAL-G2-RPROV01-001`; neither one authorizes
   production execution.

## 7. Stop conditions

Stop and report rather than proceeding if:

- The approval timestamp, identity, scope, or local reference is missing or
  inconsistent, the captured timestamp is outside the 24-hour window, or the
  approval ledger already records a consumption for this reference.
- Docker context, inherited overrides, protected ports, or protected resources
  do not match the guard.
- The target container/volume/network/port/database identity differs.
- A migration checksum drifts or migrations `01`–`11` need changes.
- P0 cannot use the approved wrapper and a mode-0600 passfile safely.
- P1 cannot run the background retention job under `CONNECTION LIMIT 0`.
- P2 retention behavior differs from the expected raw/5-minute/hourly
  interactions.
- P3 requires a broad grant, default privilege, or migration change.
- P4 does not fail with SQLSTATE `53300` and the role connection-limit message.
- Teardown would touch a resource outside the exact `nms-s12gate2` project.
- Any production retry, refresh registration, backfill, or scope expansion is
  requested.

## 8. Static validation

Current remediation checks are recorded by the final task report. The
`db/scripts/s12gate2-static-check.sh` pass covers bash syntax, Python AST,
wrapper integrity, migration checksums, runtime overrides, port/image guards,
source contracts, ignore rules, absent `.env.s12gate2`, and `git diff --check`.
It also runs `db/tests/test_s12gate2_controls.py`, whose non-mutating cases
cover the approval validity window, the single-use consumption ledger, the
ledger fail-closed behavior, the pure migration-ledger verification, the pure
P2 summary builder, the migration-12 owner artifact, the credential-safe
passfile helper, the evidence-directory rules, the signal-safe cleanup
contract, the scoped stale-temp cleanup, the ledger-lock descriptor-close
behavior, and the declared AST-list membership of the stale-temp helper.

Ordering evidence is textual only. The runner-order assertions parse
`db/scripts/migrate.sh` and compare the positions of the migration-12
approval gate, the stale-temp sweep, the preflight, and the passfile
creation. They establish the ordering written in the source; they do not
execute the runner and therefore do not prove the execution order, the
filesystem behavior of the sweep, or any runtime effect. No runtime
validation was performed for this ordering, and the sweep's behavior after an
interrupted run remains unverified.

The older `test_s12gate2_static.py` suite writes only inside a temporary
directory and may be run in isolation, but it is not part of the sanctioned
validation path and its historical counts are not evidence for the hardened
controls.

No Docker container, PostgreSQL connection, SQL statement, migration, probe,
refresh job, or backfill was executed for this implementation.

## 9. Commands not executed

```text
scripts/s12gate2-run.sh init
scripts/s12gate2-run.sh probe --evidence-dir /absolute/path
scripts/s12gate2-run.sh capture --evidence-dir /absolute/path
scripts/s12gate2-run.sh down --evidence-dir /absolute/path
```
