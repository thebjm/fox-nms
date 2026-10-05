# NMS – Technical Product Plan

## 1. Requirements Analysis

### What was requested, restated as buildable domains

| # | Domain | Core objects to model early |
|---|--------|-----------------------------|
| 1 | Device monitoring (Cisco, ZTE, Fortinet, generic SNMP v1/v2c/v3, ICMP, SSH) | `Device, Interface, Sensor (CPU/mem/temp), PollJob` |
| 2 | Agentless Windows (WinRM/WMI, workgroup/domain) | `Credential (domain/user/NTLM/Kerberos), WindowsHost` |
| 3 | Server/Virtualization (Linux, Windows, vCenter/ESXi, future Hyper-V) | `Host, Hypervisor, VM` |
| 4 | Discovery & Topology (IP range, SNMP, CDP/LLDP, ARP, FDB/MAC, maps) | `Subnet, DiscoveryRun, Link, Topology` |
| 5 | Traffic (SNMP util, NetFlow/sFlow/IPFIX) | `FlowRecord (aggregated, not raw)` |
| 6 | Network management (backup/diff/change, vendor CLI, compliance) | `RunningConfig, Diff, ComplianceRule` |
| 7 | Monitoring infra (syslog/traps, events, rules, correlation/escalation, email/webhook) | `Event, Alert, AlertRule, NotificationChannel` |
| 8 | Dashboard/Reporting (live dash, inventory, history, maps, SLA, PDF/CSV/XLSX) | `Dashboard, Report, SLA` |
| 9 | Enterprise (auth, RBAC, audit, API, multi-site, future multi-tenancy) | `User, Role, Site/Poller, AuditLog` |
| 10 | Security (vault, least-privilege, TLS, authz, auditability) | Cross-cutting |

This is 3 products in one if built naively: 1) poller/metrics, 2) log/trap/event pipeline, 3) config/compliance. The plan must decouple them behind stable APIs.

## 2. Missing Requirements – Must Decide Before Implementation

Functional scope exists, but no non-functional targets. These drive architecture:

1. **Scale target:** 50 devices vs. 5,000? 1k vs. 100k interfaces? Metrics/sec and polling interval (1m vs. 5m) determines TSDB + poller design.
2. **Retention:** raw 5-min for 90d? 1-year rollups? Flow raw for 7d? Without this, storage will explode.
3. **Polling model:** central poller only, or remote site pollers behind NAT/firewall from day 1? Affects queue + TLS design.
4. **Linux agentless protocol:** SSH+SNMP only, or require agent (node_exporter/checkmk agent)? Decision needed.
5. **Windows scale/transport:** WinRM HTTP/HTTPS, Kerberos vs. NTLM, WMI polling interval? WinRM is chatty and firewall-sensitive.
6. **SNMP trap/syslog volume:** expected EPS? Storm handling / dedup rules?
7. **Flow scale:** sampled vs. 1:1? 100 flows/sec vs. 50k? Raw storage is infeasible at scale.
8. **Config backup transport:** SSH/Telnet/SCP? Enable secrets? ZTE/Fortinet CLI variance is large.
9. **Compliance scope:** CIS? Custom regex rules? Or just diff/change detection in V1?
10. **RBAC granularity:** per-site/per-device-group? Read-only vs. admin? API tokens per user?
11. **Multi-site:** V1 single-site + forward-compatible, or distributed from start?
12. **IPv6, SNMPv3 authPriv only?, SSH key auth?**
13. **Deployment:** Docker Compose on single VM for V1? K8s later? Offline/air-gapped requirement?
14. **Licensing/tenancy:** single-org now, tenant isolation later means `org_id/site_id` must be in schema from day 1 even if unused.

> Assumption for this plan: V1 = single-site, <500 devices, <15k interfaces, 5-min SNMP, 90d metrics, Docker Compose. If target is >2k devices, Phase 0 changes (see §5).

## 3. Technical Risks

| Risk | Why it hurts | Mitigation |
|------|--------------|------------|
| **MIB/vendor variance** – Cisco/ZTE/Fortinet CPU/mem/temp OIDs differ, generic devices lack HOST-RESOURCES | Poller returns gaps/wrong values | Vendor profile YAML + `generic` fallback; per-OID timeout; integration test devices/SNMP simulator (`snmpsim`) |
| **TSDB cardinality explosion** – per-interface HC counters + per-disk + per-service | Slow queries, disk growth | Timescale/VictoriaMetrics + downsampling (raw 14d, 1h rollups 1y); drop idle interfaces by default |
| **WinRM/WMI fragility** – auth, DCOM, firewall, workgroup double-hop | Flaky monitoring, support load | Isolate Windows collector; HTTPS WinRM; Kerberos docs; default to SNMP for Windows net-if, WMI only for OS details |
| **Trap/syslog flood** – storms create 10-100x event spike | DB/queue overload, alert fatigue | UDP listeners -> queue -> dedup/throttle before DB; severity mapping table; never write every syslog synchronously |
| **Flow volume** – NetFlow/IPFIX can be GB/day | Storage + query cost | Separate flow pipeline (dedicated collector + 5-min aggregates); no raw flows in main DB |
| **Config parsing** – vendor CLI output unstable | False diffs | Store raw text + normalized hash; ignore timestamps/secrets in diff; NAPALM/Netmiko templates per vendor |
| **Credential sprawl** – SNMP communities, SSH, WinRM in DB | Breach = network takeover | Vault abstraction (Env file -> HashiCorp Vault / Fernet envelope); least-privilege docs; audit every credential use |
| **Distributed polling clock skew / NAT** | Duplicate/missing polls | Poller pulls jobs, pushes results (no inbound to site); job lease + idempotency keys |
| **Frontend map perf** – 1k-node SVG/canvas | Browser freeze | React Flow + virtualization, server-side topology aggregation, max 300 nodes/view |

## 4. Proposed Modular Architecture

Avoid microservices sprawl. Start as **modular monolith (API+UI) + stateless distributed workers**.

```
[React UI] --> [API Gateway / FastAPI] --> [Postgres (inventory/config/events/audit)]
     ^                |                         |
     |                +--> [Redis cache]        +--> [TimescaleDB or VictoriaMetrics (metrics)]
     |                +--> [NATS/Redis Stream] --> [Poller Workers] --> Devices (SNMP/ICMP/SSH/WinRM/vCenter)
[Remote Poller] --outbound TLS--> [Queue/API]  (same worker image, site_id tagged)
[Syslog/Trap listener] --> Queue --> [Event/Alarm Engine] --> [Notifier: email/webhook]
[Flow Collector] --> aggregates --> TSDB (separate retention)
[Config Backup svc] --> Object store / Postgres text + diff
```

Services (separate Python/Go packages, one deployable initially, splittable later):

1. `core-api`: auth, RBAC, inventory, credentials meta, discovery orchestration, alert rules CRUD, reports.
2. `poller`: SNMP/ICMP/SSH/WMI/vSphere. Stateless, horizontally scalable, `site_id` aware.
3. `discovery`: IP sweep + SNMP sysObjectID + ARP/FDB + CDP/LLDP parsers -> `Link` proposals.
4. `collector-syslog-trap`: UDP/TCP listeners, normalize, dedup.
5. `event-engine`: rule evaluation, flap dampening, correlation (parent/child by topology), escalation state machine.
6. `notifier`: email SMTP + webhook with retry/backoff.
7. `config-mgr`: backup scheduler, diff, change event emission.
8. `flow-collector`: placeholder interface in V1, implementation in Phase 3.
9. `frontend`: dashboards, inventory, graphs, maps, reports.

Key principles:

* API-first (`/api/v1`), OpenAPI, token + session auth.
* `site_id`, `org_id` columns in every table from day 1 (unused until multi-site/tenancy).
* Credential vault interface, not direct DB reads by pollers.
* All ingestion via queue; API never blocks on polling.
* Vendor profiles as data (`yaml/mib map`), not code branches.

## 5. Technology Comparison & Recommendation

| Layer | Options | Recommendation for V1 | Rationale |
|-------|---------|----------------------|-----------|
| **Backend API** | FastAPI (Python) vs. Django vs. Spring Boot vs. NestJS | **FastAPI + SQLAlchemy + Pydantic** | Best SNMP/Netmiko/pywinrm ecosystem; OpenAPI free; team velocity. Go only for hot pollers if needed later. |
| **Poller workers** | Python asyncio vs. Go | **Python asyncio in V1, Go rewrite for trap/flow if bottleneck** | Python has `pysnmp/gosnmp` maturity + easier MIB handling; avoid two languages until proven need. |
| **Frontend** | React+TS+Vite vs. Next.js vs. Vue | **React + TS + Vite + TanStack Query + ECharts/uPlot + React Flow** | SPA fits NMS; Next SSR adds ops complexity with no benefit for dashboards. |
| **Relational DB** | PostgreSQL vs. MySQL/MariaDB | **PostgreSQL 16** | JSONB for sensor blobs, CTEs for topology, Timescale extension path, robust RBAC/audit. |
| **Time-series** | TimescaleDB vs. InfluxDB vs. VictoriaMetrics vs. Prometheus vs. ClickHouse | **TimescaleDB (same Postgres) for V1; abstraction layer to swap to VictoriaMetrics** | One DB to operate; SQL known; retention policies built-in. InfluxQL/Flux learning + cardinality pain; Prometheus pull-model poor fit for SNMP; ClickHouse overkill for <500 devices. Abstract behind `MetricStore` interface. |
| **Queue** | NATS vs. RabbitMQ vs. Kafka vs. Redis Streams | **NATS or Redis Streams in V1** | Low ops; Kafka/RabbitMQ too heavy for MVP. Use Redis anyway for cache/locks, so Redis Streams = zero extra infra. Migrate to NATS/Kafka at multi-site scale. |
| **Cache/locks** | Redis vs. Valkey | **Redis/Valkey** | Rate-limit, poller leader election, dashboard cache. |
| **Syslog/Trap** | rsyslog/syslog-ng + custom parser vs. Go listener | **Custom lightweight UDP listener (Python/Go) -> queue; rsyslog optional forwarder** | Need structured parsing + dedup before DB; don't let syslog write directly to DB. |
| **Flow** | goflow2 / pmacct / ElastiFlow | **Defer; when needed: goflow2 -> aggregate -> TSDB** | Do not build flow storage in V1. |
| **Config mgmt** | Netmiko/NAPALM/Ansible vs. Oxidized/RANCID fork | **Netmiko + NAPALM templates + Oxidized concepts (not fork)** | Reuse vendor drivers; store in own schema for diff/audit linkage. |
| **Auth/RBAC** | Keycloak/Authentik vs. built-in JWT | **Built-in JWT + RBAC tables in V1, OIDC interface reserved for Keycloak** | External IdP is Phase 4; don't block MVP on SSO. |
| **Deploy** | Docker Compose vs. K8s | **Docker Compose + single versioned worker image** | K8s premature; Compose gives single-VM demo + remote poller via same image with `SITE_ID`. |
| **Exports** | ReportLab/WeasyPrint (PDF), openpyxl (XLSX) | **Server-side CSV/XLSX first, PDF from HTML template** | PDF layout is time sink; defer pixel-perfect SLA PDFs. |

Do not introduce in V1: Kafka, ClickHouse, K8s operator, own TSDB, ELK/Loki for syslog search (use Postgres full-text + retention limit).

## 6. Implementation Strategy (Avoid Premature Complexity)

1. **Monorepo, modular packages, one Compose stack.** Split containers only when scaling demands.
2. **Interface behind contracts:** `MetricStore.write/query`, `CredentialProvider.get`, `Notifier.send`. Lets you swap Timescale->Victoria, file->Vault without rewrites.
3. **SNMP-first.** ICMP+SNMP v2c/v3 + interface/CPU/mem covers 70% value. WinRM/vCenter/SSH backup are adapters on same `PollJob` model.
4. **Seed with simulators.** `snmpsim` + containerized syslog generator + fake vCenter fixtures. No hardware needed for CI.
5. **Event pipeline throttled by default.** Default flap-delay (e.g., 3x poll), dedup window, per-device alert suppression. Prevents MVP alert storm.
6. **Topology as proposal, not truth.** Auto-discovered links require user confirm; store `confidence` + `source (CDP/LLDP/FDB)`.
7. **Security baseline, not gold-plate:** Fernet-envelope encryption for secrets, TLS everywhere, audit log for authz-relevant actions, least-privilege runbooks. HSM/Vault integration is interface-ready, not V1-mandatory.

## 7. Phases, Deliverables, Dependencies

```
P0 Foundation --> P1 MVP (usable) --> P2 OS/Virt+Config+Topo --> P3 Flows+SLA+Correlation --> P4 Multi-site/Enterprise/Hardening
```

**Phase 0 – Foundation (must precede all)**
* Deliverables: Postgres+Redis+Compose, auth (login/JWT), RBAC skeleton (admin/operator/viewer), inventory CRUD, credential vault v1 (encrypted at rest), `/api/v1` + OpenAPI, audit log table, CI (lint/test), SNMP simulator fixtures.
* Dependency: none. Exit criteria: create user -> add device with credential -> API lists it.

**Phase 1 – First Usable Release (MVP) – *ship this***
* Scope: ICMP ping, SNMP v2c/v3 (system, ifTable/ifXTable, Cisco/Fortinet CPU/mem generic HOST-RESOURCES), interface utilization graphs, basic IP-range + SNMP discovery, syslog + SNMP trap ingest (store + filter), simple threshold alert rules + email, live dashboard + inventory + history graphs, CSV export.
* Explicitly out: WinRM/WMI, vCenter, flows, config backup, maps auto-layout, SLA/PDF, correlation/escalation, webhooks, multi-site.
* Exit criteria: 100 devices @5-min poll on single VM, dashboard <2s, alert email on down/high-util.

**Phase 2 – Servers, Virtualization, Config & Topology**
* Deliverables: Linux SSH/SNMP host metrics, Windows WinRM/WMI (CPU/mem/disk/svc/proc/eventlog), vCenter/ESXi inventory + VM status, SSH config backup/diff/change alert (Cisco/Fortinet/ZTE), CDP/LLDP/ARP/FDB topology + React Flow map (confirm workflow).
* Depends on: P1 poller + event engine.
* Risk: WinRM + CLI variance – timebox per vendor.

**Phase 3 – Traffic, Correlation & Reporting**
* Deliverables: NetFlow/sFlow/IPFIX collector + top-talkers, SNMP util baselining, alert correlation (dependence on topology parent), escalation policies, webhook notifier, availability/SLA engine, Excel/PDF exports, historical downsampling jobs.
* Depends on: P2 topology (for correlation), TSDB retention jobs.

**Phase 4 – Enterprise & Security Hardening**
* Deliverables: remote pollers (site_id, outbound-only), OIDC/SSO, fine-grained RBAC (device-group/site), API tokens + rate limits, Vault/KMS integration, TLS mutual for pollers, backup/restore, HA docs, Hyper-V, tenant-isolation prep (`org_id` enforcement).
* Depends on: stable P1-P3 contracts.

**Phase 5 (future) – Scale & Analytics**
* HA (active/active API, partitioned pollers), VictoriaMetrics/ClickHouse migration path, anomaly detection/baselining, NCM compliance rules engine, self-service tenant portals.

## 8. V1 vs. Later – Recommendation

**Include in first usable release (P0+P1):**
SNMP v1/v2c/v3 + ICMP, interface stats/util, CPU/mem (generic + Cisco/Fortinet), inventory, IP/SNMP discovery basic, syslog/trap receive/store, threshold alerts + email, live dashboard/history, auth + basic RBAC, audit skeleton, CSV export, Docker Compose install.

**Explicitly defer:**
WinRM/WMI depth, vCenter/ESXi, Hyper-V, flows, config backup/compliance, auto topology maps (show list first, map in P2), correlation/escalation, webhooks, SLA/PDF, multi-site pollers, SSO, Vault integration, HA.

Rationale: MVP proves polling + TSDB + events at scale – the hardest risk. Everything else is adapters on that core.

## 9. Open Questions for Review

1. Target scale and retention for V1 (devices/interfaces/poll interval)?
2. Single-site Docker Compose acceptable for MVP, or must remote poller be in V1?
3. SNMPv3 mandatory in MVP or v2c sufficient + v3 skeleton?
4. Windows: SNMP fallback acceptable initially to defer WinRM complexity?
5. Flow analysis: sampled NetFlow must-have early, or SNMP util suffices for 6 months?
