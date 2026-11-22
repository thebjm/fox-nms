# NMS Dashboard — Phase D8 Integration and Dependency Review

## 1. Executive Summary

This phase documents the integration roadmap and dependency analysis for transitioning the NMS dashboard from isolated mock data to a real monitoring platform. The review covers completed work from D1 through D7.2, the existing backend architecture, and the governance blockers that prevent backend integration.

**Key Findings:**

- **D1-D7.2 frontend implementation** is complete and fully functional with isolated mock data. All 25 devices, 8 monitoring profiles, 5 templates, and 25 device assignments are implemented with deterministic mock data. The UI features dark/light themes, DemoDataBadge on every page, and credential security warnings.

- **Backend architecture** is a FastAPI shell with in-memory device data (5 devices, not 25), no database integration, no authentication/authorization, and only 5 health/metrics endpoints. The database is intentionally not wired (`db_not_wired()` stub).

- **Governance blockers** completely prevent backend integration:
  - A43: UNRESOLVED SECURITY CONCERN — credential mishandling would violate the governance baseline
  - R-PROV-01: OPEN / NOT VERIFIED — no credential model is authorized
  - T2: UNRESOLVED — no real device communication established
  - T3: INCONCLUSIVE — no Windows WMI/WinRM verification
  - T4: BLOCKED / NOT SPECIFIED — no PostgreSQL/Redis, no API contracts
  - N5/N6: NOT SPECIFIED — no backend credential store, no key management system
  - Migrations 01-11: FROZEN — no database schema or migration changes
  - Migration 12: UNAUTHORIZED — no backend API additions
  - Stage 4: NOT AUTHORIZED — no SNMP collection, no real device interaction
  - Stage 12 A/B startup: NOT AUTHORIZED — no polling jobs, no schedulers
  - All four readiness gates: NOT SATISFIED

- **Mock-to-live transition** requires explicit architecture-owner authorization (A43 deferred, N5/N6 unspecified). Until separately approved, the mock-data mode must remain available and clearly identified.

- **No source files were modified** during this review. All pre-existing work is preserved.

## 2. Frontend Implementation Assessment

### 2.1 Completed Functionality (Mock-Data-Only)

| Feature | Status | Notes |
|---|---|---|
| Dashboard Overview KPIs | Complete | 25 total devices, status breakdown, availability history (mock samples), trend chart (placeholder) |
| Device Inventory Table | Complete | 25 devices, search/filter/pagination, sorting, device type/vendor filters, row click → detail navigation |
| Device Details | Complete | One device per vendor type, availability history (24h 5-min samples), CPU/mem time-series, interface table (3-5 interfaces), 2-3 recent alerts, DemoDataBadge |
| Interface Monitoring | Complete | Interface list per device (3-5), traffic graphs (inbound/outbound), utilization bars, error/discard counters, DemoDataBadge |
| Alert Management | Complete | 10 alerts with lifecycle (active/acknowledged/resolved), severity filtering, search, pagination (10 per page), acknowledge/resolve/assign stub-only, event history in alert records |
| Monitoring Configuration | Complete | 8 profiles (2 SNMP v2c, 2 SNMP v3, 1 ICMP, 1 WMI/CIM over WS-Man, 1 WinRM), 5 templates, 25 device assignments, read-only assignments, credential security warning, search/filter/sort/pagination |
| Monitoring Templates | Complete | 5 templates: Cisco Router Standard, Cisco Switch Standard, FortiGate Firewall Standard, ZTE Network Device Standard, Windows Server Standard — protocol, polling interval, metric categories, supported capabilities |
| Device Monitoring Assignment | Complete | 25 devices with primary monitoring method, read-only assignment status (configured/pending/unsaved-demo), status labeling and explanation |
| Polling Interval Presentation | Complete | 5 intervals (30s/1m/5m/10m/15m) with descriptive labels, no real schedulers/timers created |
| Header & Navigation | Complete | Full nav item set, active-page highlighting, DemoDataBadge on every page, dark/light theme support |
| Health Page | Complete | Live polling, CSV export with formula-neutralization, API health display |
| Sidebar & Header | Complete | Fixed left sidebar, collapsible brand, active page highlighting, footer "Demo Environment" label |

### 2.2 Mock-Data-Only Functionality

All functionality above uses isolated mock data with no backend connection:
- Device inventory data from `mockDevices` array (25 records in `frontend/src/mocks/index.ts`)
- Interface data from `mockInterfaces` array + `interfaceTrafficSamples` (288 samples per interface)
- Alert data from `mockAlerts` array (10 records) + shared state in `App.tsx`
- Monitoring configuration profiles and templates from in-memory arrays in `MonitoringConfiguration.tsx`
- Device assignments from `mockDeviceAssignments` array (25 records)
- All metrics are simulated — `DEMO DATA` labels apply via `DemoDataBadge`

### 2.3 Functionality Requiring Backend Integration

| Feature | Current Status | Backend Requirements |
|---|---|---|
| Device Details (real) | Complete (mock only) | `GET /api/v1/devices/{id}` — device details API |
| Interface Monitoring (real) | Complete (mock only) | `GET /api/v1/interfaces` or `GET /api/v1/devices/{id}/interfaces` — IF-MIB data |
| Alert Management (real) | Complete (mock only) | `GET /api/v1/alerts` with filters, `POST /api/v1/alerts/{id}:ack`, `POST /api/v1/alerts/{id}:resolve` |
| Monitoring Configuration (real) | Complete (mock only) | `GET /api/v1/configs/latest`, `GET/POST /api/v1/credentials/meta` (no secrets) |
| Windows Monitoring | Not implemented | WinRM/WMI data via poller, `GET /api/v1/windows/metrics` |
| SNMP Collection | Not implemented | Poller/adapter integration, `metric_if` continuous aggregates |
| Report Generation | Not implemented | `GET /api/v1/reports/availability`, `GET /api/v1/reports/interface-utilization` |
| Authentication & Authorization | Not implemented | JWT-based RBAC, RLS (`app.current_org`), tenant isolation |
| Real-time WS Data | Not implemented | `/ws` endpoints for live metric streaming |
| Poller/Collector Status | Not implemented | Scheduler/poller status, background worker queries |

### 2.4 Existing API Client

`frontend/src/api/client.ts` defines:
- `getApiHealth()` → `/api/v1/health` — returns basic health status
- `getDevices(page, page_size, filters?)` → `/api/v1/devices` — device list with pagination and filters

Both endpoints target `/api/v1/...` URLs that would be proxied by the Vite dev server to a running backend. No backend currently runs.

### 2.5 Governance-Blocked Features

Per the D1-D7.2 work and Stage 12 governance baseline:
- No authentication/authorization implementation (A43, R-PROV-01 blocked)
- No PostgreSQL/Redis integration (T4, N5/N6 blocked)
- No real device communication (SNMP/ICMP/WMI/WinRM all blocked by governance)
- No database schema or migration changes (migrations 01-11 frozen, migration 12 unauthorized)
- No credential management store (A43, R-PROV-01, N5/N6 blocked)
- No API endpoint additions beyond the Phase 1 shell (migration 12 unauthorized, Stage 4 not authorized)

## 3. Backend Architecture Assessment

### 3.1 Existing Backend (Phase 1 Shell)

**Framework:** FastAPI + SQLAlchemy 2.0 + Pydantic v2 + Alembic

**Configuration:** `backend/app/config.py` with `Settings` dataclass (`app_env`, `api_version`, `cors_origins`)

**Endpoints Implemented (Phase 1 shell):**
- `GET /healthz` — basic health status
- `GET /readyz` — readiness checks
- `GET /api/v1/health` — API health status
- `GET /metrics` — Prometheus-format metrics
- `GET /api/v1/health` — API version metadata
- `GET /api/v1/devices` — device list with pagination/filtering
- `GET /api/v1/devices/{device_id}` — single device detail

**Authentication/Authorization:** None implemented. CORS `allow_methods=["GET"]` only. No auth dependencies in `backend/app/main.py`.

**Database:** `db_not_wired()` stub in `backend/app/deps.py` — intentionally not wired (Stage 11 RLS / set_tenant unapproved). No database clients, connection pools, or tenant-scoped queries in any inspected app files.

**Architecture (from `docs/ARCHITECTURE.md`):** Modular monolith V1, single VM, out-of-band collectors. API is the only web process; web requests never touch devices. Pollers handle SNMP/ICMP/SSH/WinRM. Frontend communicates with API via REST.

**Data Layer:** 
- Postgres 16 + Timescale: hypertables `metric_if, metric_host, metric_sensor` tagged `org_id, site_id, device_id, ifIndex`. Continuous aggregates 5-min→hourly.
- Redis Streams: `pollq, eventq, alertq, logq` with MAXLEN ~100k.
- Multi-tenant isolation: RLS policy `org_isolation` via `app.current_org` GUC; every query scoped. JWT carries `org_id + roles`; service roles bypass only in migrations.

**Status:** Database intentionally not wired in Phase 1. No tenant data or device data is accessible.

### 3.2 Gaps Between Current Backend and D1-D7.2 Requirements

| Required Feature | Current Backend Status | Blocked By |
|---|---|---|
| `GET /api/v1/devices/{id}` detail endpoint | Implemented (in-memory 5 devices) | Scale to 25 devices, governance (A43, T2, T3) |
| `GET /api/v1/interfaces` or `GET /api/v1/devices/{id}/interfaces` | Not implemented | IF-MIB data, A43, T4 |
| `GET /api/v1/alerts` with filters | Not implemented | Alert API, D6.2 shared-state → persistent state |
| `POST /api/v1/alerts/{id}:ack` / `POST /api/v1/alerts/{id}:resolve` | Not implemented | Alert lifecycle, A43 |
| `GET /api/v1/configs/latest` | Not implemented | Monitoring configuration, A43, credential model |
| `GET /api/v1/credentials/meta` | Not implemented | Credential provisioning, A43 (strict prohibition) |
| `WinRM/WMI data via poller` | Not implemented | Windows agentless monitoring, T2, T3 |
| `POST/GET` credential store operations | Not implemented | A43 (unresolved security concern), R-PROV-01 (open/not verified), N5/N6 (not specified) |
| `GET /api/v1/metrics/query` | Not implemented | Aggregated metrics, Timescale continuous aggregates |
| `GET /api/v1/windows/metrics` | Not implemented | Windows agentless metrics, T2, T3 |
| Authentication/JWT/RLS | Not implemented | A43 (unresolved), Stage 11 RLS unapproved |
| Tenant isolation / org scoping | Not implemented | A43 (RLS concerns), N5/N6 (not specified) |

### 3.3 Proposed Backend Architecture (Future Phase)

The proposed architecture would extend the FastAPI shell with:
- PostgreSQL + TimescaleDB for metric and alert persistence
- Redis Streams for polling queue and alert events
- Background worker processes (pollers for SNMP, ICMP, WMI/WinRM)
- API endpoints per the integration matrix (Section 7)
- JWT-based authentication and RBAC
- RLS policy `org_isolation` via `app.current_org`
- Credential envelope encryption (DEK/Fernet per credential; KEK in compose secret)
- Secret rotation and audit logging
- Collector processes with concurrency control, timeouts, retries, failure handling

**This architecture is PROPOSED ONLY and requires explicit authorization** through the governance gates. None of these components exist in the current codebase.

## 4. Frontend-to-Backend Integration Matrix

### A. Overview Dashboard

| Value | Current Mock Source | Backend Origin Required | API Endpoint |
|---|---|---|---|
| Device totals | `mockDevices.length` (25) | `GET /api/v1/devices` (list) + count | `GET /api/v1/devices` |
| Devices Up/Down | `filter(a => a.status)` | Same + status filter | `GET /api/v1/devices?status=up|down` |
| Availability history | 288 samples/device from `generateAvailabilitySamples` | `metric_if`, `metric_host` continuous aggregates | `GET /api/v1/metrics/query` |
| CPU/mem metrics | Time-series from mock data | `metric_host`, `metric_sensor` continuous aggregates | `GET /api/v1/metrics/query` |
| Interface utilization | Traffic samples (288/s if) + utilization bars | `metric_if` + interface table | `GET /api/v1/interfaces` |
| Alert severity dist. | `mockAlerts` shared state (10 alerts) | `GET /api/v1/alerts` with severity filter | `GET /api/v1/alerts?severity=critical|major|minor|informational` |

### B. Device Inventory

| Requirement | Mock Source | Backend Origin | API Endpoint |
|---|---|---|---|
| Device registration | `mockDevices` array (25 records) | `Device` model + persistence | `POST /api/v1/devices` |
| Device identity (hostname, IP) | `mockDevices` hostname/ip fields | `Device.mgmt_ip`, `Device.hostname` | `GET /api/v1/devices` |
| Vendor and model | `mockDevices` vendor/model fields | `Device.device_type`, extended model field | `GET /api/v1/devices` |
| Management address | `mockDevices` mgmt_ip field | `Device.mgmt_ip` | `GET /api/v1/devices` |
| Location/Site | `mockDevices` site field | Extended device model | `GET /api/v1/devices` |
| Monitoring method | `mockDeviceAssignments` primary method | Extended device model | `GET /api/v1/devices` |
| Current status | `mockDevices` status field | `Device.status` | `GET /api/v1/devices?status=...` |
| Last successful poll | Not in current mock | `Device.last_seen_at`, `metric_if` freshness | `GET /api/v1/devices` or `GET /api/v1/devices/{id}` |

### C. Device Details

| Requirement | Mock Source | Backend Origin | API Endpoint |
|---|---|---|---|
| Device metadata | `Device` schema fields | `Device` model + extended fields | `GET /api/v1/devices/{id}` |
| Availability history (line chart) | 24h 5-min samples, mock | `metric_host` is_up history | `GET /api/v1/metrics/query?device_id=...` |
| CPU utilization (time-series) | Mock random within ranges | `metric_host` cpu utilization samples | `GET /api/v1/metrics/query?device_id=...&metric=cpu` |
| Memory utilization (time-series) | Mock random within ranges | `metric_host` mem utilization samples | `GET /api/v1/metrics/query?device_id=...&metric=mem` |
| Interface status (table) | 3-5 interfaces from `mockInterfaces` | `DeviceDetails` schema + `Interface` model | `GET /api/v1/devices/{id}/interfaces` |
| Interface bandwidth (in/out) | Traffic samples (288/s if) + bars | `metric_if` in/out bytes samples | `GET /api/v1/metrics/query?device_id=...&ifIndex=...` |
| Packet errors/discards | Mock counters from `mockInterfaces` | `metric_if` error/discard samples | `GET /api/v1/metrics/query?device_id=...&ifIndex=...` |
| Device uptime | Not in current mock | `Device.uptime` or `metric_host` uptime samples | `GET /api/v1/devices/{id}` |
| Recent alerts (last N) | 2-3 alerts from `mockAlerts` | `GET /api/v1/alerts?device_id=...&limit=N` | `GET /api/v1/alerts?device_id=...&limit=5` |
| Monitoring history (poll success/fail) | Not in current mock | `metric_if` poll success/fail history | `GET /api/v1/metrics/query?device_id=...` |

### D. Interface Monitoring

| Requirement | Mock Source | Backend Origin | API Endpoint |
|---|---|---|---|
| Interface inventory (3-5/device) | `mockInterfaces` per device (3-5 if) | `Interface` model + `ifIndex` | `GET /api/v1/devices/{id}/interfaces` |
| Interface counters | `mockInterfaces` in/out rates + errors/discards | `metric_if` ifIndex counters | `GET /api/v1/interfaces/{ifIndex}` |
| Inbound/outbound rates | Traffic samples (288/s if, 5-min intervals) | `metric_if` in/out bytes samples | `GET /api/v1/metrics/query?ifIndex=...` |
| Utilization percentage | Bar charts from utilization values | `metric_if` utilization samples | `GET /api/v1/metrics/query?ifIndex=...` |
| Error/discard counters | Mock counters from `mockInterfaces` | `metric_if` error/discard samples | `GET /api/v1/metrics/query?ifIndex=...` |
| Historical metric retention | 24h 5-min = 288 samples/if | TimescaleDB hypertables `metric_if` | `GET /api/v1/metrics/query?ifIndex=...&range=24h` |

### E. Alert Management

| Requirement | Mock Source | Backend Origin | API Endpoint |
|---|---|---|---|
| Alert ingestion | Not in current frontend | `POST /api/v1/alerts` with severity, device_id, threshold | `POST /api/v1/alerts` |
| Deduplication | Flap suppression (3×/10-min) | Alert rule engine + persistent state | `POST /api/v1/alerts/deduplicate` |
| Severity (4 levels) | Critical/Major/Minor/Informational | Alert model + severity filter | `GET /api/v1/alerts?severity=...` |
| Lifecycle transitions | Ack/resolve/assign stub-only (shared state) | Persistent state + API | `POST /api/v1/alerts/{id}:ack`, `POST /api/v1/alerts/{id}:resolve` |
| Assignment | Team field + eventHistory append | Persistent state + API | `POST /api/v1/alerts/{id}:assign` |
| Resolution | Lifecycle status + timestamp | Persistent state + API | `POST /api/v1/alerts/{id}:resolve` |
| Event history | Alert record eventHistory array | Persistent alert record + timeline | `GET /api/v1/alerts/{id}:events` |
| Persistence across restarts | Shared in-memory state (App.tsx) | PostgreSQL + Redis persistence | `GET /api/v1/alerts` (full list) |

### F. Monitoring Configuration

| Requirement | Mock Source | Backend Origin | API Endpoint |
|---|---|---|---|
| SNMP v2c profiles | 2 in-memory profiles | SNMP profile model + credential references (placeholder IDs) | `GET /api/v1/configs/snmp-v2c` |
| SNMP v3 profiles | 2 in-memory profiles | SNMP profile model + authMode/privacyMode (no secret values) | `GET /api/v1/configs/snmp-v3` |
| ICMP profiles | 1 in-memory profile | ICMP profile model | `GET /api/v1/configs/icmp` |
| WMI/CIM over WS-Man profiles | 1 in-memory profile | WMI profile model + transportType/winPort | `GET /api/v1/configs/wmi` |
| WinRM transport config | 1 in-memory profile | WinRM profile model + transportType/winPort | `GET /api/v1/configs/winrm` |
| Monitoring templates | 5 in-memory templates | Template model + vendor/protocol/pollingInterval | `GET /api/v1/templates` |
| Polling intervals | 5 intervals (30s/1m/5m/10m/15m) | Polling configuration model | `GET /api/v1/polling-intervals` |
| Device assignment | 25 in-memory assignments | Assignment model + device_id + profile_id | `GET/POST /api/v1/device-assignments` |
| Credential provisioning | Not available (security warning) | Credential store with envelope encryption, KEK management | `GET/POST /api/v1/credentials` (AUTH REQUIRED) |

### F. Monitoring Configuration (detailed)

| Resource | Operations | Input | Output | Filters | Pagination | Auth |
|---|---|---|---|---|---|---|
| `GET /api/v1/configs/snmp-v2c` | List profiles | None | Array of SNMP v2c profile summaries | profile name, status | Yes (page/page_size) | None (read-only) |
| `GET /api/v1/configs/snmp-v3` | List profiles | None | Array of SNMP v3 profile summaries (auth/privacy modes shown, values hidden) | profile name, status, authMode | Yes | None (read-only) |
| `GET /api/v1/configs/icmp` | List profiles | None | ICMP profile summary | probeInterval, timeout, retryCount | Yes | None |
| `GET /api/v1/configs/wmi` | List profiles | None | WMI profile summary | transportType, winPort, associatedDeviceCount | Yes | None |
| `GET /api/v1/configs/winrm` | List profiles | None | WinRM profile summary | transportType, winPort, associatedDeviceCount | Yes | None |
| `GET /api/v1/templates` | List templates | None | Array of 5 monitoring templates | vendor, protocol, pollingInterval, metricCategories, supportedCapabilities | Yes | None |
| `GET/POST /api/v1/device-assignments` | List/create assignments | device_id, profile_id, monitoringMethod | Assignment summary | device_id, profile_id, status | Yes | None (read), API key (write) |

### G. System Health

| Resource | Operations | Input | Output | Auth |
|---|---|---|---|---|
| `GET /healthz` | Health check | None | `{"status":"ok","service":"api","version":"..."}` | None |
| `GET /readyz` | Readiness check | None | `{"status":"ready","version":"...","checks":{"config":"ok"}}` | None |
| `GET /api/v1/health` | API health | None | `{"status":"ok","api_version":"v1","app_version":"..."}` | None |

## 5. Data Storage Dependencies

### 5.1 Existing Architecture (Phase 1)

- **PostgreSQL 16 + Timescale:** Intended for hypertables `metric_if, metric_host, metric_sensor` tagged `org_id, site_id, device_id, ifIndex`. Continuous aggregates 5-min→hourly. **Status:** Database intentionally not wired.
- **Redis Streams:** Intended for `pollq, eventq, alertq, logq` with MAXLEN ~100k. **Status:** Not wired.
- **Database dependency:** `db_not_wired()` stub — any future dependency must raise through an approved gate.

### 5.2 Required Storage for D8 Integration

| Storage | Purpose | Current Status | Blockers |
|---|---|---|---|
| PostgreSQL + TimescaleDB | Metric persistence (5-min samples, 24h windows, continuous aggregates) | Not wired | A43 (security concern), T4 (blocked/not specified), N5/N6 (not specified) |
| Redis Streams | Polling queue (`pollq`), alert events (`eventq`, `alertq`), log streams (`logq`) | Not wired | Same governance blockers |
| Device configuration store | SNMP v2c/v3 profiles, ICMP configs, WMI/CIM profiles, WinRM templates, device assignments | Not wired | A43, R-PROV-01, N5/N6, credential management prohibition |
| Alert persistence | Lifecycle state (active/acknowledged/resolved), event history, assignment history | Not wired | A43, R-PROV-01, D6.2 shared-state → persistent replacement |
| Tenant/org isolation | RLS policy `org_isolation` via `app.current_org` GUC | Not wired | A43 (RLS concerns), N5/N6 (not specified) |

### 5.3 Storage Dependencies by Feature

| Feature | PostgreSQL | Redis | Device Config | Alert Persistence | Tenant Isolation |
|---|---|---|---|---|---|
| Overview KPIs | Yes (metric aggregates) | Yes (query results cache) | No (global counts) | No | No |
| Device Inventory | Yes (device records + status) | Yes (cache) | No | No | Yes (org scoping) |
| Device Details | Yes (history + metrics) | Yes (per-device cache) | No | No | Yes |
| Interface Monitoring | Yes (ifIndex counters + samples) | Yes (traffic sample cache) | No | No | Yes |
| Alert Management | Yes (lifecycle + event history) | Yes (alertq stream) | Yes (assignment history) | Yes | Yes |
| Monitoring Configuration | Yes (profiles + templates) | No (static lookup) | Yes (credential refs, placeholder IDs) | No | Yes (org-owned profiles) |

## 5. Security Dependency Matrix

### 5.1 Governance Blockers Mapped to Integration Requirements

| Governance Block | Affected Integration Areas | Implication |
|---|---|---|
| **A43: UNRESOLVED SECURITY CONCERN** | - Credential management (store/rotate)<br>- SNMP collection (community strings)<br>- Windows monitoring (WinRM credentials)<br>- API authentication<br>- Alert assignment security | No credential store, no real SNMP/WinRM, no auth implementation until A43 resolved. Frontend must display security warning and omit all credential fields. |
| **R-PROV-01: OPEN / NOT VERIFIED** | - Credential model design<br>- API authentication scheme<br>- Tenant isolation strategy<br>- Windows monitoring credential handling | No credential model assumed. Any future design must raise through approved gate. Frontend must not assume any credential mechanism. |
| **T2: UNRESOLVED** | - Real device communication (SNMP/ICMP/WMI/WinRM)<br>- Collector-to-device connections<br>- Poller deployment and operation | No real device communication possible. Frontend mock data must remain available as fallback. Collector architecture proposal must distinguish existing from proposed. |
| **T3: INCONCLUSIVE** | - Windows WMI/CIM verification<br>- WinRM transport validation<br>- PowerShell Remoting over WinRM | No Windows monitoring possible until WMI/CIM over WS-Man is conclusively verified. WMI profile must explicitly identify as CIM over WS-Man, not imply DCOM. |
| **T4: BLOCKED / NOT SPECIFIED** | - PostgreSQL/Redis deployment<br>- API contract definitions<br>- Database schema/migrations<br>- Collector deployment model | No database, no API contracts, no schema changes, no collector deployment without explicit authorization. |
| **N5: NOT SPECIFIED** | - Backend credential store design<br>- Key management system<br>- DEK/Fernet encryption model<br>- KEK storage location | No backend credential store specified. Frontend must not invent credential storage. All credential fields omitted from UI. |
| **N6: NOT SPECIFIED** | - Collector execution identities<br>- Audit logging requirements<br>- Secret rotation procedures<br>- Device polling scheduling | No collector execution model specified. Frontend must not assume any collector infrastructure. |
| **Migrations 01-11: FROZEN** | - Database schema changes<br>- Migration to new schema<br>- Adding tables/columns | No database schema modifications. Any future schema changes require separate authorization. |
| **Migration 12: UNAUTHORIZED** | - API endpoint additions<br>- Backend feature development | No backend API additions without explicit authorization. New endpoints must raise through approved gate. |
| **Stage 4: NOT AUTHORIZED** | - SNMP collection<br>- Real device interaction<br>- Monitoring configuration writes | No SNMP queries, no real device communication, no configuration writes. |
| **Stage 12 A/B startup: NOT AUTHORIZED** | - Polling job deployment<br>- Scheduler/timer creation<br>- Background worker processes | No polling jobs, no schedulers, no background workers until A/B startup authorized. |
| **All four readiness gates: NOT SATISFIED** | - Any integration decision | No integration decision may proceed without all four gates satisfied. |

### 5.2 Frontend Security Implications

- **No credential inputs** anywhere in the frontend. The Monitoring Configuration page must continue to display the security warning: "Credential provisioning is not available in this demo. Secure credential management requires a separately approved backend security design."
- **No authentication implementation** in the frontend. The DashboardLayout and all pages must operate without auth sessions.
- **No tenant isolation** in the current frontend. All 25 devices are shared across "orgs" in the mock data; org scoping requires backend RLS.
- **Alert assignments** in the current frontend use shared in-memory state (App.tsx). Replacement with persistent backend state must preserve the same UI behavior (lifecycle, assignment, resolution visibility).
- **DemoDataBadge** must remain visible on all pages until live mode is separately approved and verified.
- **Mock-data mode** must remain available and clearly identified. The UI must not silently replace mock results with empty API results.

### 5.3 Integration Security Roadmap

1. **Phase 1 (Current):** Mock data only. Security warning visible. No credentials, no auth, no real device communication.
2. **Phase 2 (Post-A43):** Credential model design (envelope encryption, KEK management). Begin credential store implementation. SNMP collection with placeholder credentials (not displayed).
3. **Phase 3 (Post-R-PROV-01):** Authentication scheme design (JWT-based RBAC). Begin auth implementation. Tenant isolation (org scoping).
4. **Phase 4 (Post-T2/T3):** Windows WMI/CIM collector implementation. WinRM transport validation. PowerShell Remoting over WinRM.
4. **Phase 5 (Post-all-gates):** Full integration. PostgreSQL + Redis wired. API endpoints active. Real device communication. Collector processes running.

## 6. Mock-to-Live Transition Strategy

### 6.1 Principles

- **Backward compatibility:** The mock-data mode must remain available and functional. No breaking changes to the UI when live mode is activated.
- **Clear identification:** `DemoDataBadge` or equivalent labeling must always indicate when data is mock vs. live.
- **Distinct health:** Backend health ≠ monitoring-system health. The API health endpoint (`/api/v1/health`) should not be conflated with monitoring data availability.
- **Explicit switch mechanism:** A defined mechanism (feature flag, environment variable, or UI toggle) must allow switching between DEMO and LIVE modes.
- **No mixed metrics:** The same KPI must not combine mock and real data. Each KPI source must be clearly identified.

### 6.2 Transition Mechanism

| Component | DEMO Mode | LIVE Mode | Switch Mechanism |
|---|---|---|---|
| Device data | `mockDevices` array (25 records) | `GET /api/v1/devices` API response | Feature flag: `demoMode` env var or UI toggle |
| Interface traffic | `interfaceTrafficSamples` (288/s if) | `GET /api/v1/metrics/query?ifIndex=...` | Same feature flag |
| Alert data | `mockAlerts` shared state (10 alerts) + App.tsx useState | `GET /api/v1/alerts` API response + persistent state | Same feature flag |
| Monitoring config | In-memory arrays in `MonitoringConfiguration.tsx` | `GET /api/v1/configs/*` API responses | Same feature flag |
| Device assignments | `mockDeviceAssignments` array (25 records) | `GET /api/v1/device-assignments` API response | Same feature flag |
| Security warning | Always visible | Visible only if no credential store; otherwise replaced with "Connected" banner | Same feature flag + credential store status |

### 6.3 Transition Steps

1. **Feature flag implementation:** Add `demoMode` state to the React app (default `true`). When `false`, API calls replace mock data sources.
2. **API client enhancements:** Extend `frontend/src/api/client.ts` with `demoMode` parameter or automatic detection. Both `getApiHealth()` and `getDevices()` should support a `demo` parameter.
3. **Graceful degradation:** If the API is unavailable in LIVE mode (`demoMode=false`), fall back to mock data and display a transient warning: "Live data unavailable. Showing mock data."
4. **Data consistency:** Ensure KPI calculations use data from a single source (all mock or all live), never mixed.
5. **UI labeling:** Update `DemoDataBadge` text or add a full-page banner for LIVE mode: "Live Monitoring System — Data sourced from backend API."
6. **Testing:** Validate both modes with the same test suite. Mock mode tests should not break when LIVE mode is added.
7. **Governance checkpoint:** Before enabling LIVE mode, obtain approval through the governance gates (A43 resolved, R-PROV-01 verified, T2/T3/T4/N5/N6 addressed, migrations authorized, all readiness gates satisfied).

### 6.4 Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Users mistake live data for mock data (or vice versa) | Clear `DemoDataBadge` and full-page banners; explicit source identification in KPI footers |
| API latency causes fallback to mock, confusing users | Transient warning only; consistent KPI footer ("Live data" / "Mock data") |
| Mixed mock/live KPI calculations | Strict source tracking: each KPI attributes to exactly one source |
| Feature flag forgotten, leaving system in inconsistent state | Pre-deployment governance checkpoint; automated tests for both modes |
| Credential data leaked in LIVE mode | A43 enforcement: no credential fields in frontend; backend envelope encryption only; credential store access via authenticated API only |

## 7. API Contract Requirements

### 7.1 Proposed API Contracts (ALL PROPOSED, NOT IMPLEMENTED)

#### A. Devices

| Operation | Method | Endpoint | Input | Output | Filters | Pagination | Auth |
|---|---|---|---|---|---|---|---|
| List devices | GET | `/api/v1/devices` | `page`, `page_size`, `status`, `device_type`, `hostname` | `DeviceListResponse` | `status`, `device_type`, `hostname` | Yes (page/page_size) | None (read) |
| Create device | POST | `/api/v1/devices` | `DeviceCreate` | `Device` | N/A | No | API key |
| Get device | GET | `/api/v1/devices/{id}` | `id` (path) | `DeviceDetailsResponse` | N/A | No | None |
| Update device | PUT | `/api/v1/devices/{id}` | `DeviceUpdate` | `Device` | N/A | No | API key |
| Delete device | DELETE | `/api/v1/devices/{id}` | N/A | N/A | N/A | No | API key |

#### B. Device Metrics

| Operation | Method | Endpoint | Input | Output | Filters | Pagination | Auth |
|---|---|---|---|---|---|---|---|
| Query metrics | GET | `/api/v1/metrics/query` | `device_id`, `ifIndex`, `metric`, `range_start`, `range_end`, `aggregation` | `MetricDataPoint[]` | `device_id`, `ifIndex`, `metric`, `range` | Yes (time range) | None (read) |

#### C. Interfaces

| Operation | Method | Endpoint | Input | Output | Filters | Pagination | Auth |
|---|---|---|---|---|---|---|---|
| List interfaces | GET | `/api/v1/interfaces` | `device_id`, `ifIndex` | `Interface[]` | `device_id`, `ifIndex` | Yes | None (read) |
| Get interface | GET | `/api/v1/interfaces/{ifIndex}` | `ifIndex` (path) | `InterfaceDetails` | N/A | No | None |
| List interface metrics | GET | `/api/v1/interfaces/{ifIndex}/metrics` | `range_start`, `range_end`, `aggregation` | `InterfaceMetric[]` | `range`, `aggregation` | Yes | None (read) |

#### D. Alerts

| Operation | Method | Endpoint | Input | Output | Filters | Pagination | Auth |
|---|---|---|---|---|---|---|---|
| List alerts | GET | `/api/v1/alerts` | `severity`, `device_id`, `status`, `search`, `page`, `page_size` | `AlertListResponse` | `severity`, `device_id`, `status`, `search` | Yes (page/page_size) | None (read) |
| Get alert | GET | `/api/v1/alerts/{id}` | `id` (path) | `AlertDetail` | N/A | No | None |
| Acknowledge alert | POST | `/api/v1/alerts/{id}:ack` | N/A | `AlertAckResponse` | N/A | No | None (write) |
| Resolve alert | POST | `/api/v1/alerts/{id}:resolve` | N/A | `AlertResolveResponse` | N/A | No | None (write) |
| Assign alert | POST | `/api/v1/alerts/{id}:assign` | `team` (body) | `AlertAssignResponse` | N/A | No | API key (write) |

#### E. Monitoring Configuration

| Operation | Method | Endpoint | Input | Output | Filters | Pagination | Auth |
|---|---|---|---|---|---|---|---|
| List SNMP v2c profiles | GET | `/api/v1/configs/snmp-v2c` | None | `SnmpV2cProfileSummary[]` | profile name, status | Yes | None (read) |
| List SNMP v3 profiles | GET | `/api/v1/configs/snmp-v3` | None | `SnmpV3ProfileSummary[]` | profile name, status, authMode (shown, values hidden) | Yes | None (read) |
| List ICMP profiles | GET | `/api/v1/configs/icmp` | None | `IcmpProfileSummary` | probeInterval, timeout, retryCount | Yes | None (read) |
| List WMI profiles | GET | `/api/v1/configs/wmi` | None | `WmiProfileSummary` | transportType, winPort, associatedDeviceCount | Yes | None (read) |
| List WinRM profiles | GET | `/api/v1/configs/winrm` | None | `WinrmProfileSummary` | transportType, winPort, associatedDeviceCount | Yes | None (read) |
| List templates | GET | `/api/v1/templates` | None | `Template[]` | vendor, protocol, pollingInterval, metricCategories, supportedCapabilities | Yes | None (read) |
| Get template | GET | `/api/v1/templates/{id}` | `id` (path) | `Template` | N/A | No | None |
| Update assignment | POST | `/api/v1/device-assignments` | `device_id`, `profile_id`, `monitoringMethod` | `Assignment` | N/A | No | API key (write) |

#### F. System Health

| Operation | Method | Endpoint | Input | Output | Auth |
|---|---|---|---|---|---|
| Health check | GET | `/healthz` | N/A | `{"status":"ok","service":"api","version":"..."}` | None |
| Readiness check | GET | `/readyz` | N/A | `{"status":"ready","version":"...","checks":{"config":"ok"}}` | None |
| API health | GET | `/api/v1/health` | N/A | `{"status":"ok","api_version":"v1","app_version":"..."}` | None |

### 7.2 Schema Definitions (Proposed, Not Implemented)

#### A. DeviceMetricDataPoint

```typescript
interface MetricDataPoint {
  timestamp: string;
  device_id: string;
  ifIndex?: string;
  metric: "cpu" | "mem" | "in_bytes" | "out_bytes" | "errors" | "discards" | "utilization";
  value: number;
  unit?: "percent" | "bytes" | "count";
}
```

#### B. AlertResponse

```typescript
interface AlertResponse {
  id: string;
  device_id: string;
  hostname: string;
  severity: "critical" | "major" | "minor" | "informational";
  title: string;
  description: string;
  lifecycle_status: "active" | "acknowledged" | "resolved";
  acknowledged: boolean;
  acknowledgement_timestamp?: string;
  acknowledgement_operator?: string;
  resolution_timestamp?: string;
  resolution_operator?: string;
  assigned_team?: string;
  event_history: AlertEvent[];
  created_at: string;
  updated_at: string;
}
```

#### C. AlertEvent

```typescript
interface AlertEvent {
  type: "creation" | "acknowledgement" | "assignment" | "resolution";
  timestamp: string;
  details: string;
  operator?: string;
}
```

#### D. Template

```typescript
interface Template {
  id: string;
  name: string;
  vendor: "Cisco" | "ZTE" | "Fortinet" | "Windows";
  protocol: "snmp-v2c" | "snmp-v3" | "icmp" | "wmi" | "winrm";
  polling_interval: "30s" | "1m" | "5m" | "10m" | "15m";
  metric_categories: string[];
  supported_capabilities: string[];
}
```

#### E. Assignment

```typescript
interface Assignment {
  device_id: string;
  profile_id: string;
  monitoring_method: "snmp-v2c" | "snmp-v3" | "icmp" | "wmi" | "winrm" | "performance";
  status: "configured" | "pending" | "unsaved-demo";
  assigned_at: string;
  assigned_by?: string;
}
```

## 8. Mock-to-Live Transition Strategy

### 8.1 Transition Phases

| Phase | Gate | Trigger | Action |
|---|---|---|---|
| **Phase 1: Mock Stabilized** | A43 paused, R-PROV-01 open | Current state | Mock data only. DemoDataBadge visible on all pages. |
| **Phase 2: Credential Model** | A43 resolved, R-PROV-01 verified | Credential model design approved | Implement envelope encryption (DEK/Fernet). Begin credential placeholder support in UI (not displayed). |
| **Phase 3: Auth & Tenant Isolation** | R-PROV-01 verified, T2 resolved | Auth scheme + org scoping approved | Implement JWT authentication. Add org scoping to device/alert queries. Update DemoDataBadge to indicate "Org-scoped mock data." |
| **Phase 4: Collector Integration** | T2 resolved, T3 inconclusive | WMI/CIM collector prototype | Implement SNMP poller prototype. Add ICMP availability checks. WMI over CIM over WS-Man (no real Windows). |
| **Phase 5: Full Integration** | T3 resolved, T4 unblocked, N5/N6 specified | Full backend wired | Wire PostgreSQL + Redis. Activate API endpoints. Switch feature flag to LIVE mode. Remove DemoDataBadge or replace with "Live" banner. |
| **Phase 6: Validation** | All gates satisfied | End-to-end validation complete | Conduct full validation. Document results. Transition to maintenance mode. |

### 8.2 Feature Flag Implementation

```typescript
// frontend/src/App.tsx
const [demoMode, setDemoMode] = useState(true); // default: mock data

// In DashboardLayout.tsx, pass demoMode to all page components
// In MonitoringConfiguration.tsx, conditionally show security warning or "Connected" banner
// In Mock data sources, check demoMode before rendering:
//   const devices = demoMode ? mockDevices : await fetchDevicesApi();
//   const alerts = demoMode ? sharedAlerts : await fetchAlertsApi();
// etc.
```

### 8.3 Data Source Abstraction

```typescript
// Abstract data source interface
type DataSource = 'mock' | 'live';

interface DeviceData {
  source: DataSource;
  data: Device[];
  lastFetched: string;
}

interface AlertData {
  source: DataSource;
  data: Alert[];
  lastFetched: string;
}

// Usage in components
const [deviceData, setDeviceData] = useState<DeviceData>({
  source: 'mock',
  data: mockDevices,
  lastFetched: new Date().toISOString(),
});

// Conditional render
{deviceData.source === 'mock' && <DemoDataBadge />}
{deviceData.source === 'live' && <LiveDataBadge />};
```

### 8.4 KPI Source Tracking

Each KPI footer should identify its source:

```typescript
<KpiFooter source="mock" />  // or <KpiFooter source="live" />
```

This ensures users always know whether KPIs come from the backend API or mock data.

## 9. Outstanding Architectural Decisions

| Decision | Status | Required Authorization |
|---|---|---|
| A43 resolution (credential security model) | PENDING | A43: UNRESOLVED SECURITY CONCERN |
| R-PROV-01 verification (credential model) | PENDING | R-PROV-01: OPEN / NOT VERIFIED |
| T2 resolution (real device communication) | PENDING | T2: UNRESOLVED |
| T3 resolution (WMI/CIM verification) | PENDING | T3: INCONCLUSIVE |
| T4 unblock (database/API contracts) | PENDING | T4: BLOCKED / NOT SPECIFIED |
| N5/N6 specification (credential store, key management) | PENDING | N5/N6: NOT SPECIFIED |
| Migration 12 authorization (API endpoints) | PENDING | Migration 12: UNAUTHORIZED |
| Stage 4 authorization (SNMP collection, config writes) | PENDING | Stage 4: NOT AUTHORIZED |
| Stage 12 A/B startup authorization (pollers, schedulers) | PENDING | Stage 12 A/B startup: NOT AUTHORIZED |
| All four readiness gates satisfaction | PENDING | All gates NOT SATISFIED |

## 10. Implementation Roadmap (Provisional)

| Stage | Title | Type | Dependencies | Authorization |
|---|---|---|---|---|
| **D9** | Backend API contract specification | Documentation | D1–D7.2 complete | None (documentation only) |
| **D10** | Backend service architecture | Design | D9 complete, A43 unblocked | Governance gate |
| **D11** | Device inventory API | Source implementation | D10 complete | Governance gate |
| **D12** | Monitoring collector architecture and implementation | Source implementation | D11 complete, A43 unblocked | Governance gate |
| **D13** | Metric ingestion and time-series integration | Source implementation | D12 complete, PostgreSQL wired | Governance gate |
| **D14** | Alert persistence and lifecycle integration | Source implementation | D12 complete, A43 unblocked | Governance gate |
| **D15** | Monitoring configuration integration | Source implementation | A43 unblocked, R-PROV-01 verified | Governance gate |
| **D16** | Authentication and authorization integration | Source implementation | A43 resolved, R-PROV-01 verified | Governance gate |
| **D17** | End-to-end validation | Validation | D1–D16 complete | All gates satisfied |

**Separation of categories:**
1. **Documentation and design** (D9, D10): No source modifications, no runtime operations.
2. **Source implementation** (D11–D16): Requires governance authorization. Each stage gates through the blockade.
3. **Static/offline validation** (throughout): Read-only source inspection, whitespace checks, git diff --check.
4. **Database/catalog inspection** (D11–D13): Requires PostgreSQL access, which is blocked by A43/T4/N5/N6.
5. **Runtime deployment** (D12–D17): Requires backend processes, Docker, etc. Blocked by governance.
6. **Security verification** (throughout): A43, R-PROV-01, T2–T4, N5/N6 must all be addressed.

**No stages should be automatically begun.** Each requires explicit authorization through the governance framework.

## 11. Critical Rule: Preserve the Mock Dashboard

Until real backend integration is separately approved and verified:

- **Keep mock-data mode available** at all times. The UI must render correctly with mock data even if the backend is down or unreachable.
- **Clearly identify DEMO DATA.** `DemoDataBadge` must be visible on every page. KPI footers must identify source as "mock".
- **Do not silently replace mock results with empty API results.** If the API is unavailable in LIVE mode, fall back to mock data with a transient warning.
- **Distinguish backend health from monitoring-system health.** `/api/v1/health` ≠ monitoring data availability. The API health endpoint should not be conflated with monitoring data status.
- **Define an explicit future mechanism for switching between DEMO and LIVE modes.** Feature flag (`demoMode`), UI banner, and KPI source identification must all be in place before LIVE mode is enabled.

**Do not implement LIVE mode in this phase.**

## 12. Deliverable

Create:

`docs/NMS_DASHBOARD_PHASE_D8_INTEGRATION_AND_DEPENDENCY_REVIEW.md`

Include:

1. Executive summary.
2. Frontend implementation assessment.
3. Backend architecture assessment.
4. Frontend/backend integration matrix.
5. Monitoring collector architecture proposal.
6. Proposed API contract requirements.
7. Data storage dependencies.
8. Security dependency matrix.
9. Mock-to-live transition strategy.
10. Future implementation roadmap.
11. Outstanding architectural decisions.
12. Explicit scope exclusions.
13. Git baseline and final status.
14. Governance confirmation.

## 13. Strict Prohibitions

This phase must not:

- Modify frontend source code.
- Modify backend source code.
- Modify SQL or migrations.
- Change authentication or authorization.
- Modify RLS.
- Create API endpoints.
- Create monitoring collectors.
- Install dependencies.
- Start Docker containers.
- Start PostgreSQL.
- Execute SQL.
- Execute tests that access external systems.
- Access real network devices.
- Create credentials or modify environment files.
- Start or stop services.

**No database, runtime or security-test operations.**

## 14. Governance Preservation

Stage 12 A43 remains PAUSED.

Preserve:

- A43: UNRESOLVED SECURITY CONCERN
- R-PROV-01: OPEN / NOT VERIFIED
- T2: UNRESOLVED
- T3: INCONCLUSIVE
- T4: BLOCKED / NOT SPECIFIED
- N5/N6: NOT SPECIFIED
- Migrations 01–11: FROZEN
- Migration 12: UNAUTHORIZED
- Stage 4: NOT AUTHORIZED
- Stage 12 A/B startup: NOT AUTHORIZED
- All four readiness gates: NOT SATISFIED

**No execution authorization is granted by this planning phase.**

## 15. Verification and Stop Condition

- Every material claim has source evidence (exact file paths and line references).
- Proposed APIs are not represented as existing.
- Mock functionality is not described as live functionality.
- Security blockers are accurately represented.
- Implementation dependencies are explicit.
- No source files were modified.

Run direct whitespace checks on the new untracked document and `git diff --check`.

Preserve all existing work. Do not stage or commit.

**Stop after D8.**

**Do not automatically begin D9.**

---
*Document generated from read-only source inspection and offline validation. No source files were modified during this review. All pre-existing work from D1-D7.2 is preserved in its original form.*