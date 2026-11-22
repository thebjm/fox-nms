# Stage 12 Isolation Plan — Design Document

Status: DESIGN DOCUMENT ONLY — NOT EXECUTABLE

## Checkpoint

Repository: /home/nmsadmin/projects/nms
Branch: master
HEAD: 7f8201b5550b2716cca578baa0f05e3cd9932ea0

## Current resource inventory — read-only

Containers (ps -a):
- nms-db-stage11 Exited
- nms-db-stage12-test Exited
- nms-db-stage12 Exited
- nms-web-dev Exited
- nms-api-dev Exited
- nms-db-test Exited

Volumes:
- nms-pgdata-stage11
- nms-pgdata-stage12
- nms-pgdata-stage12-test
- nms-pgdata-test

Networks:
- nms-stage11-test_default
- nms-stage12-probe_default
- nms-stage12-test_default

Host listeners on candidate ports 55433-55437: none observed at inspection time. Availability is time-sensitive and marked UNVERIFIED for future use.

Note: resources named nms-db-stage12-test and nms-pgdata-stage12-test exist as exited containers/volumes. They must not be reused without explicit approved reason.

## Risk and authorization boundaries

Owner decision recorded 2026-10-25: ACCEPT WITH CONDITIONS for R-PROV-01 provenance risk, limited to isolated, disposable Stage 12 development testing. Formal signature pending.

R-PROV-01 remains OPEN / NOT VERIFIED. Residual risk accepted with conditions; provenance is not verified and risk is not closed.

This document does not authorize:
- Creation of runnable harness or Compose configuration
- Offline validation or execution of validation scripts
- Database/runtime operations
- Migration 12 or Stage 4
- Backfills, refresh-policy changes, or test execution
- Cleanup, volume removal, or changes to protected resources

## Proposed A/B isolated test environments

Intent: Compare scheduled background-worker behavior with variation in `app_tenant_cagg_owner` USAGE on `_timescaledb_internal`. All other roles, policies, definitions, data, and configuration identical.

Design principle: Sharing host port, database name, volume, or mutable container between A and B would invalidate comparison via cross-contamination, shared state, or port collision. Each environment must be fully isolated.

Proposed names — candidates only, availability UNVERIFIED for future use:

Environment A:
- Compose project: nms-stage12-iso-a
- Container name: nms-db-stage12-iso-a
- Database name: nms_stage12_iso_a
- Host port: 55436 — UNVERIFIED
- Volume name: nms-pgdata-stage12-iso-a
- Network name: nms-stage12-iso-a_default

Environment B:
- Compose project: nms-stage12-iso-b
- Container name: nms-db-stage12-iso-b
- Database name: nms_stage12_iso_b
- Host port: 55437 — UNVERIFIED
- Volume name: nms-pgdata-stage12-iso-b
- Network name: nms-stage12-iso-b_default

Both environments use image timescale/timescaledb:2.15.3-pg16 and identical initialization aside from the single experimental variation.

## Gates

### Design-time prerequisites
- Resource naming and isolation map defined above
- A/B parity criteria: identical roles, policies, definitions, data seeding, refresh windows except experimental variation
- Explicit approved resource boundary: Stage 11 resources and existing work preserved, no reuse of existing Stage 12 names
- Evidence checklist defined below
- Fail-closed conditions: any name/port/volume collision → stop
- Preservation of Stage 11 resources confirmed

### Pre-harness checks
- Read-only collision inventory of containers, volumes, networks, host listeners
- Confirmation of unique proposed names and candidate ports
- Review of proposed environment definitions and approval requirements
- No runnable artifacts created

### Pre-runtime checks
- Repeat collision inventory immediately before any separately authorized runtime activity
- Verify environment identity, resource names, volume mappings, database identity, effective configuration
- Verify passfiles and sensitive inputs handled safely without exposing contents
- Stop if any resource, permission, configuration, identity, or scope check fails

## T1 — ownership transfer test design

Assertions required:
- session_user and current_user before and after transfer
- Superuser status check
- Ownership of aggregates before transfer, after transfer to app_tenant_cagg_owner
- Temporary membership and schema privileges during transfer
- Post-revocation privileges for previous owner
- No direct tenant grants on aggregate views

Evidence required at runtime under separate authorization.

## T2 — aggregate behavior test design

Use actual dynamic fixtures from source:
- Fixture generation: bucket = now - 4h rounded to hour; values 10.0,20.0,30.0,40.0 at offsets +1m, +2m, +3m, +6m
- 5-minute bucket covering bucket to bucket+5m contains three samples: +1m, +2m, +3m
- Next 5-minute bucket bucket+5m contains the +6m sample
- Following 5-minute bucket after bucket+5m is empty
- Hourly aggregate for hour bucket includes all four samples

Source-derived expectations are verified from test_12_aggregates.py and migration 12_aggregates.sql. No fixed historical-date requirements exist in source. T2 historical expectations are NOT APPLICABLE.

## T3 — scheduled worker evidence design

Evidence required for pass:
- Timestamped proof of TimescaleDB background worker execution for the specific continuous aggregates
- Worker identity matches aggregate owner app_tenant_cagg_owner
- Refresh occurs on schedule without manual intervention

Job metadata alone or foreground refresh is insufficient.
Result must be INCONCLUSIVE if runtime observation cannot establish worker identity.

T3 is runtime evidence requiring separate authorization.

## Formal risk record confirmation

Risk acceptance document docs/STAGE_12_RPROV01_RESIDUAL_RISK_ACCEPTANCE_DRAFT.md records owner decision with conditions. Formal signature remains pending. This design does not verify provenance, prove isolation, or close technical risk.

---
DESIGN DOCUMENT ONLY — NO RUNNABLE HARNESS CREATED — R-PROV-01 REMAINS OPEN / NOT VERIFIED — NO VALIDATION, DATABASE, MIGRATION, STAGE 4, RUNTIME, OR CLEANUP AUTHORIZATION GRANTED.
