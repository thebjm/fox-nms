# STAGE 12 A/B ISOLATION DESIGN REFERENCE

**Document Purpose and Scope:** This document consolidates the A/B PostgreSQL isolation design findings from Phases 4A.27–4A.30 into one authoritative reference. It records selected design decisions, unresolved technical uncertainties, runtime verification requirements, and governance restrictions. This is a planning document only — no implementation or runtime activity is authorized by this document.

**Document Status:** DOCUMENTATION CONSOLIDATED — A/B DESIGN FROZEN FOR PLANNING  
**Execution Status:** NOT READY FOR EXECUTION — SEPARATE GOVERNANCE AND RUNTIME AUTHORIZATION REQUIRED

**Last Updated:** Phase 4A.31  
**Review Basis:** Phases 4A.27, 4A.28, 4A.29, 4A.30 static analyses

---

## 1. Decision Summary

This document records design decisions made through static analysis. Many items are design-specified but not runtime-verified. No items are marked as implemented.

**Decision Status Legend:**
- `SELECTED` — Design choice made and recorded
- `DESIGN SPECIFIED` — Design specified but not implemented or verified
- `UNKNOWN` — Cannot be determined from available static evidence
- `UNVERIFIED` — Requires separately authorized runtime assessment
- `NOT AUTHORIZED` — Explicitly prohibited

---

## 2. A/B Environment Configuration Matrix

### Environment A (nms-stage12-iso-a)
| Item | Value | Status |
|---|---|---|
| Project | `nms-stage12-iso-a` | SELECTED |
| Default network | `nms-stage12-iso-a_default` (implicit, generated via `-p`) | SELECTED |
| Host port (published) | `127.0.0.1:55438` | DESIGN SPECIFIED |
| Database name | `nms_stage12_iso_a` | SELECTED |
| Explicit volume name | `nms-pgdata-stage12-iso-a` | SELECTED |
| Explicit container name | `nms-db-stage12-iso-a` | SELECTED |

### Environment B (nms-stage12-iso-b)
| Item | Value | Status |
|---|---|---|
| Project | `nms-stage12-iso-b` | SELECTED |
| Default network | `nms-stage12-iso-b_default` (implicit, generated via `-p`) | SELECTED |
| Host port (published) | `127.0.0.1:55439` | DESIGN SPECIFIED |
| Database name | `nms_stage12_iso_b` | SELECTED |
| Explicit volume name | `nms-pgdata-stage12-iso-b` | SELECTED |
| Explicit container name | `nms-db-stage12-iso-b` | SELECTED |

**Note:** These are design values, not runtime-verified values.

---

## 3. Compose Resource Naming Rules

| Resource Type | Naming Rule | Project-Scoped? | Notes |
|---|---|---|---|
| Default network (implicit) | Generated from project name via `-p` flag: `<project>_default` | Yes (derived from project) | Preferred approach — no redundant custom network declaration required |
| Custom network (if declared) | Depends on declaration; explicit `name:` used as-is | Depends | Not required in preferred design |
| Top-level volume key | Logical reference in compose file | No | Reference only |
| Explicit volume `name:` | Used as-is from compose `name:` field | **No** — not auto-prefixed | Critical: explicit names are used exactly as specified |
| Generated volume name (no explicit name) | `<project>_<key>` when no explicit `name:` supplied | Yes | Not the case in this design — explicit names used |
| Explicit `container_name:` | Used as specified from compose `container_name:` field | **No** — not auto-prefixed | Critical: explicit names used exactly as specified |
| Generated container name (no explicit name) | `<project>_<service>_<replica>` when no explicit `container_name:` supplied | Yes | Not the case in this design — explicit names used |
| Compose project labels | Metadata attached by Docker Compose | Metadata only | Distinct from resource names, not name prefixes |

**Important:** Explicit volume and container names are **not automatically project-prefixed or project-scoped**. Different resource names do not prove that existing resources are unused or disposable.

---

## 4. Network Isolation Design and Limitations

### Preferred Design
- Use separate implicit Compose default bridge networks generated from explicit project names via `-p`
- Environment A: `nms-stage12-iso-a_default` (project `nms-stage12-iso-a`)
- Environment B: `nms-stage12-iso-b_default` (project `nms-stage12-iso-b`)

### Isolation Characteristics (Baseline)
- **A/B container network separation:** Containers on different default bridge networks cannot communicate by default
- **Published host ports:** Separate ports (`127.0.0.1:55438`, `127.0.0.1:55439`) provide host-level port separation
- **Compose project grouping:** Separate projects provide resource grouping

### Limitations (Not Absolute)
- **Additional network attachments:** If both environments attach to a common external network, isolation breaks
- **Host networking:** `network_mode: host` would bypass network isolation entirely
- **Host firewall and Docker daemon configuration:** iptables rules, Docker daemon settings affect actual connectivity
- **Container-to-host communication:** Different from host-to-container; container's `127.0.0.1` is its own namespace
- **Outbound internet access:** Default bridge networks allow outbound connectivity by default
- **Docker Engine version:** Localhost publishing behavior differs pre/post 28.0.0 (see Section 5)

### internal: true
- **What it does:** Blocks external connectivity and doesn't provide external gateway; containers on same internal network can still communicate
- **What it doesn't do:** Does not prevent intra-network container communication; behavior re: host access varies
- **Status:** Optional egress-isolation design consideration, not an automatic requirement. Vague "host access blocked in most cases" claims are not universally true.

**Conclusion:** The design provides **baseline Compose resource and network separation, not an independently verified or absolute security boundary**.

---

## 5. Volume Preservation and PostgreSQL Initialization Rules

### Volume Naming
- Explicit volume `name:` values are used as-is (e.g., `nms-pgdata-stage12-iso-a`)
- These are **not proof of empty or disposable volumes**
- Volume contents remain **UNKNOWN** until separately authorized review

### Preservation Requirements
- **Volume metadata:** Can be inspected separately, but `docker volume inspect` metadata does not establish whether volume contents are empty or disposable
- **Actual volume contents:** Requires separately authorized preservation review — cannot be assumed empty
- **Prior-run data:** Must be considered; PostgreSQL initialization variables like `POSTGRES_DB` do **not** reinitialize an existing populated data directory
- **Disposal:** Volume deletion requires separate explicit authorization. Never authorize automatic volume deletion or blanket Docker pruning

### PostgreSQL Initialization
- `POSTGRES_DB` initialization applies **only** to an **empty** PostgreSQL data directory
- If data directory already contains data, changing `POSTGRES_DB` has **no reinitialization effect**
- Do **not** connect to PostgreSQL to investigate volume contents
- Do **not** assume any existing volume is empty

---

## 6. Resource-Control Design

| Resource | Design Intent | Configuration | Runtime Evidence Required | Adequacy |
|---|---|---|---|---|
| CPU | Limit configured | `deploy.resources.limits.cpus: '1.0'` | `docker stats` enforcement verification (runtime, separately authorized) | UNPROVEN — no measured workload data |
| Memory | Limit configured | `deploy.resources.limits.memory: 512M` | `docker stats` enforcement verification (runtime, separately authorized) | UNPROVEN — no measured workload/retention data |
| Swap | Unspecified (not intentionally disabled) | No `memswap_limit` or `deploy.resources.limits.swap` | N/A — default runtime behavior; do not claim disabled | UNVERIFIED |
| Storage/Disk | No generic Compose quota | Not enforceable via Compose config | Track actual PostgreSQL data directory growth over full retention cycle | UNPROVEN — 2 GB adequacy unestablished |

**Distinction:** Configuration intent ≠ runtime enforcement ≠ capacity adequacy. `docker stats` usage alone is not proof of configured or enforced limits.

---

## 7. Selected Environment-Variable Resolution Decision

**SELECTED APPROACH: A — Separate Compose `--env-file` selection for Environment A and Environment B**

### Resolution
- **Environment A:** Must resolve `POSTGRES_DB=nms_stage12_iso_a`
- **Environment B:** Must resolve `POSTGRES_DB=nms_stage12_iso_b`

### Compose Interpolation Precedence
1. Shell environment variables (highest)
2. Explicit `--env-file` (via `--env-file` flag)
3. Default project `.env` (when `--env-file` absent)
4. Service-level `env_file:` supplies container environment only — **not** used for Compose interpolation

### Safeguards
- Actual environment-file names and paths remain **NOT ESTABLISHED** — do not invent them
- Shell environment variables take precedence over `--env-file` values
- Any future authorized execution must prevent unintended exported `POSTGRES_DB` from overriding intended A/B values
- Never expose passwords, tokens, or resolved secret values in logs or terminal output
- This is a **SELECTED DESIGN DECISION**, not an implemented configuration

---

## 8. Lifecycle Design Requirements

### Required Consistency
All future authorized lifecycle procedures must consistently specify:
- Explicit `-p` project identity
- Exact `-f` Compose file path
- Corresponding environment-specific `--env-file`
- Same project, Compose file, and interpolation source for matching `up` and `down` operations

### Command Template (NOT FOR EXECUTION)
```bash
# NOT FOR EXECUTION — DESIGN ILLUSTRATION ONLY
# Environment A
docker compose -p nms-stage12-iso-a -f <compose-file-a> --env-file <env-file-a> up -d
docker compose -p nms-stage12-iso-a -f <compose-file-a> --env-file <env-file-a> down

# Environment B  
docker compose -p nms-stage12-iso-b -f <compose-file-b> --env-file <env-file-b> up -d
docker compose -p nms-stage12-iso-b -f <compose-file-b> --env-file <env-file-b> down
```

Note: Exact paths/file names not established. Volume deletion requires separate explicit authorization. Never run blanket pruning.

---

## 9. Outstanding Unknowns and Verification Requirements

| Item | Status | Verification Required |
|---|---|---|
| Host ports 55438/55439 availability | UNKNOWN | Runtime check on target host |
| Docker Engine version | UNVERIFIED | Check version (pre-28.0.0 has localhost publishing concerns on same L2) |
| Localhost-publishing protection | UNVERIFIED | Assess based on Docker version and host network config |
| A/B network isolation at runtime | UNVERIFIED | Network connectivity tests between projects |
| Volume contents and disposability | UNKNOWN | Separately authorized preservation review (metadata != content) |
| Resource-limit enforcement | UNVERIFIED | `docker stats` monitoring during runtime (separately authorized) |
| Capacity adequacy (512MB/2GB) | UNKNOWN | Measured workload/growth over full retention cycle |
| Actual environment-file paths | NOT ESTABLISHED | Must be specified in future authorized procedure |
| Actual POSTGRES_DB resolution | UNVERIFIED | Test with selected mechanism |
| Host-to-container and container-to-host connectivity | UNVERIFIED | Environment-specific testing |
| IPAM suitability | UNKNOWN | Network-overlap assessment; prefer automatic allocation |

**None of these items have been converted to PASS based on static documentation.**

---

## 10. Governance Restrictions

### Status (Unchanged)
- **R-PROV-01:** OPEN / NOT VERIFIED
- **T2:** UNRESOLVED
- **T3:** INCONCLUSIVE
- **A43:** UNRESOLVED SECURITY CONCERN
- **Migrations 01–11:** FROZEN
- **Migration 12:** UNAUTHORIZED
- **Stage 4:** NOT AUTHORIZED
- **PostgreSQL A/B startup:** NOT AUTHORIZED
- **Database/runtime execution:** NOT AUTHORIZED

The owner-approved residual-risk acceptance remains limited to its documented scope and does **not** close R-PROV-01 or grant additional execution authority.

---

## 11. Final Readiness Determination

**DOCUMENTATION CONSOLIDATED — A/B DESIGN FROZEN FOR PLANNING**  
**NOT READY FOR EXECUTION — SEPARATE GOVERNANCE AND RUNTIME AUTHORIZATION REQUIRED**

The A/B isolation design has been consolidated from Phases 4A.27–4A.30 into this authoritative reference. All critical technical corrections have been incorporated. The design provides baseline Compose resource and network separation suitable for planning purposes.

**However, execution is not authorized.** Multiple items remain UNKNOWN or UNVERIFIED, governance blockers persist (R-PROV-01 open, T3 inconclusive, migrations frozen, etc.), and documentation freeze does **not** constitute authorization to start PostgreSQL or implement Stage 12.

**Offline review completed:** The document was created at `docs/STAGE_12_AB_ISOLATION_DESIGN_REFERENCE.md`, read back, checked for internal consistency, confirmed selected decisions not represented as implemented/verified, and confirmed all governance restrictions preserved. No other files modified or created. No Docker commands, PostgreSQL access, or runtime operations performed.
