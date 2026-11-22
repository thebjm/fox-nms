# Stage 12 Harness Creation Record

Status: HARNESS CONFIGURATION CREATED ONLY — NO CONTAINERS STARTED

Repository: /home/nmsadmin/projects/nms
Branch: master
HEAD: 7f8201b5550b2716cca578baa0f05e3cd9932ea0

## Owner authorization

Owner authorization received for creation of isolated, disposable Stage 12 A/B test harness configuration files only. This authorization does not permit running the harness, database/runtime operations, migrations, tests, or cleanup.

Formal signature on R-PROV-01 risk acceptance remains pending.

R-PROV-01 remains OPEN / NOT VERIFIED. Residual risk accepted by owner under conditions for isolated disposable Stage 12 development testing only.

## Files created

1. docker-compose.stage12-iso-a.yml
2. docker-compose.stage12-iso-b.yml
3. docs/STAGE_12_HARNESS_CREATION_RECORD.md

No existing files were modified.

## A/B resource map

Environment A
- Compose project: nms-stage12-iso-a
- Container: nms-db-stage12-iso-a
- Database: nms_stage12_iso_a
- Host port: 127.0.0.1:55436
- Volume: nms-pgdata-stage12-iso-a
- Network: nms-stage12-iso-a_default

Environment B
- Compose project: nms-stage12-iso-b
- Container: nms-db-stage12-iso-b
- Database: nms_stage12_iso_b
- Host port: 127.0.0.1:55437
- Volume: nms-pgdata-stage12-iso-b
- Network: nms-stage12-iso-b_default

Intended experimental difference: whether app_tenant_cagg_owner has USAGE on _timescaledb_internal. All other configuration identical.

## Required environment variables

Both Compose files require:
- POSTGRES_USER
- POSTGRES_PASSWORD — must be set and non-empty, no default provided
- POSTGRES_DB

No secret values are embedded. No .env files are created.

## Isolation safeguards and fail-closed criteria

- Missing or empty POSTGRES_PASSWORD → configuration fails closed via ${VAR:?}
- Container/database/volume/network/port collision → stop and investigate
- Missing approval evidence → stop
- Unintended A/B configuration difference → stop
- Risk to existing Stage 11 or Stage 12 resources → stop
- Scope exceedance → stop and obtain separate approval

Resource availability remains unverified until pre-runtime checks.

## Notes

No containers were started. No database connections were opened. No migrations, tests, SQL, or validation scripts were executed. No cleanup was performed.

The design document explains that sharing database, container, volume, or mutable test resource invalidates comparison, and privilege difference will be established only during separately authorized runtime phase.

---
HARNESS CONFIGURATION CREATED ONLY — NO CONTAINERS STARTED — NO DATABASE CONNECTIONS OR TESTS EXECUTED — R-PROV-01 REMAINS OPEN / NOT VERIFIED — NO MIGRATION, STAGE 4, VALIDATION, RUNTIME, OR CLEANUP AUTHORIZATION GRANTED.
