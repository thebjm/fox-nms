# NMS Dashboard Development Plan — Phase D1

**Mode:** DOCUMENTATION AND READ-ONLY INSPECTION ONLY  
**Date:** 2026-10-31  
**Status:** Complete

---

## 1. Executive summary

This phase delivers a practical development plan for the NMS web dashboard, based on inspection of the existing codebase at `/home/nmsadmin/projects/nms`. The dashboard will provide centralized network monitoring visibility for Cisco/ZTE/Fortinet SNMP devices, SNMP-enabled devices, and Windows servers via agentless WMI/WinRM.

The existing frontend is a React + TypeScript + Vite SPA with TanStack React Query, React Router, and base CSS. Parts of the dashboard (Overview, Device Inventory, Monitoring Alerts) are partially implemented with mock/demo data. No backend API integration is wired (database intentionally not connected). No authentication, authorization, or RLS is implemented in the current phase.

This D1 plan documents the gap analysis, requirements, UI/UX direction, mock-data strategy, and suggested implementation stages. No implementation work is authorized. All subsequent stages require explicit approval.

**Key findings:**
- Frontend: React+TS+Vite, 6 existing pages, mock data in DeviceInventory and DashboardOverview, API client with `getApiHealth()` and `getDevices()` (no backend).
- Backend: FastAPI shell with 5 health endpoints only, no DB integration, no auth, CORS GET-only.
- Gaps: Device details, interface monitoring, alert management, monitoring configuration, Windows monitoring, SNMP collection, WMI/WinRM support.
- Safe development path: isolated mock data, no PostgreSQL, no runtime operations.

---

## 2. Existing application architecture assessment

### 2.1 Frontend

- **Framework:** React 18 + TypeScript + Vite 5
- **State management:** TanStack React Query (QueryClient provided in `main.tsx`)
- **Routing:** React Router (implied by page-component mapping in `DashboardLayout`)
- **API client:** `frontend/src/api/client.ts` with `getApiHealth()` and `getDevices()` — both target `/api/v1/...` endpoints proxied by Vite dev server; no backend currently running.
- **UI components:** 
  - `App.tsx` — root with `DashboardLayout` and `Health` page, NAV_ITEMS defining expected navigation
  - `DashboardLayout.tsx` — sidebar + header + content area, conditional page rendering
  - `DashboardOverview.tsx` — KPI summary cards with demo devices, `DemoDataBadge`
  - `DeviceInventory.tsx` — table with search/filter/pagination, API fetch with demo fallback
  - `MonitoringAlerts.tsx` — metrics grid and alerts list with demo devices
  - `Header.tsx` — page title, breadcrumb, API health indicator
  - `SidebarNav.tsx` — navigation with active-page highlighting
  - `Badge.tsx` — small reusable badge component
- **Charting:** No charting library currently configured; `index.css` references ECharts and uPlot in architecture doc but not yet imported.
- **Styling:** CSS modules not used; global CSS in `index.css` with dark/light base (colors: `#f8f9fa`, `#ffffff`, `#343a40`, `#6c757d`, `#dc3545`, `#ffc107`).
- **Testing:** Vitest + React Testing Library; existing tests for DeviceInventory data fetching and Health CSV export.

### 2.2 Backend

- **Framework:** FastAPI + SQLAlchemy 2.0 + Pydantic v2 + Alembic
- **Configuration:** `backend/app/config.py` with `Settings` dataclass (`app_env`, `api_version`, `cors_origins`)
- **Endpoints implemented (Phase 1 shell):** `GET /healthz`, `GET /readyz`, `GET /api/v1/health`, `GET /metrics`, `GET /api/docs`, `GET /api/openapi.json`
- **Authentication/authorization:** None implemented. CORS `allow_methods=["GET"]` only. No auth dependencies in `backend/app/main.py`.
- **Database:** `db_not_wired()` stub in `backend/app/deps.py` — intentionally not wired (Stage 11 RLS / set_tenant unapproved). No database clients, connection pools, or tenant-scoped queries in any inspected app files.
- **Architecture (from `docs/ARCHITECTURE.md`):** Modular monolith V1, single VM, out-of-band collectors. API is the only web process; web requests never touch devices. Pollers handle SNMP/ICMP/SSH/WinRM. Frontend communicates with API via REST/WS.

### 2.3 Data layer

- **Postgres 16 + Timescale:** hypertables `metric_if, metric_host, metric_sensor` tagged `org_id, site_id, device_id, ifIndex`. Continuous aggregates 5-min→hourly.
- **Redis Streams:** `pollq, eventq, alertq, logq` with MAXLEN ~100k.
- **Multi-tenant isolation:** RLS policy `org_isolation` via `app.current_org` GUC; every query scoped. JWT carries `org_id + roles`; service roles bypass only in migrations.
- **Status:** Database intentionally not wired in Phase 1. No tenant data or device data is accessible.

### 2.4 Governance boundaries (confirmed preserved)

- A43: UNRESOLVED SECURITY CONCERN
- R-PROV-01: OPEN / NOT VERIFIED
- T2: UNRESOLVED
- T3: INCONCLUSIVE
- T4: BLOCKED / NOT SPECIFIED
- N5: NOT SPECIFIED
- N6: NOT SPECIFIED
- Migrations 01–11: FROZEN
- Migration 12: UNAUTHORIZED
- Stage 4: NOT AUTHORIZED
- Stage 12 A/B startup: NOT AUTHORIZED
- All four Stage 12 readiness gates: NOT SATISFIED

No SQL, database, Docker, runtime, test, migration, refresh, or backfill operations are authorized.

---

## 3. Implemented versus missing dashboard functionality

### Implemented (partial, mock-data prototyping):

| Section | Status | Details |
|---|---|---|
| Main dashboard KPI summary | Partial | `DashboardOverview.tsx` provides Total/Up/Down/Active Alerts/Availability from demo devices; includes `DemoDataBadge` |
| Device inventory table | Partial | `DeviceInventory.tsx` implements table with search/filter/pagination, API fetch with deterministic demo fallback; mapDeviceType and mapStatus helpers |
| Monitoring alerts grid | Partial | `MonitoringAlerts.tsx` implements metrics grid (CPU, Memory, Interface) and alerts list with demo devices; search filter |
| Header and navigation | Implemented | `Header.tsx`, `SidebarNav.tsx`, `DashboardLayout.tsx` provide full navigation and API health indicator |
| Health page | Implemented | `Health.tsx` with live polling, CSV export with formula-neutralization, API health display |

### Missing (require backend integration or design decisions):

| Section | Blocking issue |
|---|---|
| Device details | No API endpoint for `/api/v1/devices/{id}`; no backend; demo data limited to 5 devices |
| Interface monitoring | No IF-MIB data source; no API; metrics from `metric_if` continuous aggregates not exposed |
| Alert management | No alert API (`/api/v1/alerts`); no lifecycle (ack/resolve); severity models not defined |
| Monitoring configuration | No credential management API; SNMP v2c/v3, ICMP, WMI, WinRM configs not implemented |
| Windows monitoring | No WinRM/WMI API; no collector integration; agentless Windows support not wired |
| SNMP collection | No poller/adapter integration; `metric_if` data not exposed via API |
| Monitoring templates | No polling interval or template configuration UI |
| SNMP v3 / WinRM domain | No credential model or authentication workflow defined |
| Reports (availability, etc.) | No report-generation API; no data aggregation endpoints |

### Blocked by governance:

- Any component requiring PostgreSQL, Redis, or API authentication.
- Any component that would expose raw tenant data cross-org (A43 RLS concerns).
- Migration 12 or Stage 4 changes.
- Any RLS-policy bypass or cross-tenant data access.

---

## 4. Dashboard page and navigation structure

Based on the existing `App.tsx` NAV_ITEMS and `DashboardLayout.tsx` conditional rendering, the dashboard navigation structure is:

| Nav key | Label | Current status | Target phase |
|---|---|---|---|
| `dashboard` | Dashboard | Partially implemented (Overview KPIs) | D3 |
| `devices` | Devices | Implemented (DeviceInventory with mock data) | D3 |
| `monitoring` | Monitoring | Partial (Alerts grid with mock data) | D5 |
| `alerts` | Alerts | Skeleton only ("Coming in a future phase") | D6 |
| `reports` | Reports | Skeleton only ("Coming in a future phase") | Post-D8 |
| `settings` | Settings | Skeleton only ("Coming in a future phase") | Post-D8 |

The `DashboardLayout.tsx` already handles page routing. The `Header.tsx` and `SidebarNav.tsx` both support the full nav item set. New pages should follow the same pattern: React component, TanStack Query data fetching (or mock fallback), and demo-data badge where live data is not yet available.

**Proposed page hierarchy:**

1. **Dashboard** (`DashboardOverview`) — KPI summary, trend visualizations
2. **Device Inventory** (`DeviceInventory`) — table with search/filter/pagination
3. **Device Details** (new) — device-specific metrics and history
4. **Interface Monitoring** (new) — interface table with traffic/utilization
5. **Monitoring Alerts** (new) — alert list with lifecycle controls
6. **Monitoring Configuration** (new) — SNMP/WMI/WinRM config templates
7. **Reports** (new) — availability, interface utilization reports

Each page should include a `DemoDataBadge` where live data is not yet connected, and an API-fetch/data-fetch pattern that can be swapped for real data when the backend is available.

---

## 5. Functional requirements by section

### A. Main dashboard

- **KPI cards:** Total devices, Devices Up, Devices Down, Active Alerts, Availability %
- **Visualizations (mock data ok):**
  - Device availability trend (line chart, 24h window)
  - Alert distribution by severity (pie/bar)
  - Device health distribution (status badges)
  - Interface utilization overview (bar chart, top N interfaces)
  - CPU and memory utilization overview (bar/line chart)
- **Mock data requirement:** Realistic device set (at least 20 devices, mix of up/down/vendors); availability history (last 24h, 5-min intervals); alert stream (3-5 active alerts with severity and timestamps).
- **Completion criterion:** Dashboard renders with KPI cards and at least two trend visualizations using isolated mock data; `DemoDataBadge` clearly visible.

### B. Device inventory

- **Columns:** Device name, Management IP, Vendor, Device type, Location/Site, Monitoring method, Availability, Last successful poll, Current status
- **Interactions:** 
  - Search by hostname or IP (filters hostname/IP substring)
  - Filter by status (Up/Down/All)
  - Filter by device type (Switch/Router/Firewall/Server/Other/All)
  - Sort by any column (hostname default)
  - Navigate to device details on row click
- **Mock data requirement:** At least 20 devices with realistic vendor distribution (Cisco, ZTE, Fortinet, generic); sites (DC-01, Edge, etc.); mixed statuses; monitoring methods (SNMP, WMI, WinRM).
- **Completion criterion:** Table renders with all columns; search/filter/sort functional with mock data; row click navigates to device-details (stub).

### C. Device details

- **Sections:**
  - Device information (hostname, IP, vendor, type, site, contact, description)
  - Availability history (line chart: up/down transitions; histogram: downtime durations)
  - CPU utilization (time-series, last 24h; peak, average)
  - Memory utilization (time-series, last 24h; peak, average)
  - Interface status (table: name, description, admin status, operational status, speed)
  - Interface bandwidth utilization (inbound/outbound traffic, errors, discards)
  - Packet errors and discards (per-interface counters)
  - Device uptime
  - Recent alerts (last N, with severity, time, device association)
  - Monitoring history (poll success/failure timestamps)
- **Vendor-specific metrics:**
  - **Cisco:** interface counters via IF-MIB, CPU via CPU utilization OID, memory via ENTITY-MIB
  - **ZTE:** generic SNMP support, similar IF-MIB; fallback if specific OIDs unavailable
  - **FortiGate:** Fortinet-specific MIBs for interface and CPU; fall back to generic SNMP
  - **Windows (WMI/WinRM):** CPU, memory, disk, network interface, service status, eventlog tail
- **Mock data requirement:** One device per vendor type; availability history (24h, 5-min samples); CPU/mem time-series (random within realistic ranges); interface table (3-5 interfaces with traffic/error/discard counters); 2-3 recent alerts.
- **Completion criterion:** Device details page renders for a selected device; all sections populated with mock data; DemoDataBadge visible; no backend connection required.

### D. Interface monitoring

- **Columns/fields:** Interface name and description, Administrative status, Operational status, Inbound traffic, Outbound traffic, Bandwidth utilization, Errors, Discards, Interface speed
- **Visualizations:**
  - Traffic graphs (inbound/outbound over time, last 24h)
  - Utilization percentage bars
  - Error/discard counters
- **Mock data requirement:** Interfaces per device (3-5); traffic time-series (bytes per 5-min interval, last 24h); error rates (errors + discards per interval); interface speed values (varied: 1Gbps, 10Gbps, etc.).
- **Completion criterion:** Interface list renders per selected device; traffic graphs display with mock data; error/discard counters visible; DemoDataBadge visible.

### E. Alert management

- **Severity levels:** Critical, Major, Minor, Informational (4 levels)
- **Alert lifecycle:**
  - **Generated:** Auto-created by threshold crossings or device-down detection
  - **Acknowledged:** User marks as acknowledged; acknowledged timestamp recorded
  - **Resolved:** Issue cleared; resolution timestamp recorded
  - **Assignment:** Optional user/group assignment
- **Alert filtering:** By severity, by device, by status (active/acknowledged/resolved), by search term
- **Alert deduplication:** Same-condition alerts should be deduplicated with flap suppression (3× within 10-min window)
- **Mock data requirement:** At least 8-10 alerts with mixed severities; devices from the demo set; lifecycle states (some active, some ack’d, some resolved); timestamps spanning last 24h.
- **Completion criterion:** Alert list renders with filter controls; severity coloring; filter by status and severity functional with mock data; acknowledgment and resolution actions are stub-only (no backend).

### F. Monitoring configuration

- **SNMP v2c:** Community string, version, hostname, timeout, retries, enabled toggle
- **SNMP v3:** Username, auth protocol (MD5/SHA), auth password (protected — never displayed), priv protocol (AES/DES), priv password (protected), enabled toggle
- **ICMP availability monitoring:** Enabled toggle, timeout, retries, interval
- **Windows WMI:** Hostname, port (5985/5986), transport (HTTPS/HTTP), username (never displayed in clear), NTLM/negotiate toggle, fingerprint pinning toggle
- **Windows WinRM:** Same as WMI; additionally: fingerprint pinning, time-skew tolerance
- **Polling intervals:** Configurable per-monitor type (ICMP: 30s/1m/5m; SNMP: 1m/5m/15m; WMI/WinRM: 5m/15m/30m)
- **Monitoring templates:** Reusable config sets applied to device groups
- **Credentials management requirements:** Credentials never displayed or exposed in UI; referenced by ID only; envelope encryption (DEK/Fernet) per credential; KEK in compose secret; mlock best-effort; zeroed after use. UI shows "configured" status only, never raw secrets.
- **Mock data requirement:** Config templates for each vendor type; credentials referenced by placeholder ID; never raw values; template assignment to device groups.
- **Completion criterion:** Configuration form renders with fields per vendor; credential references shown as masked placeholders; template assignment UI functional; DemoDataBadge visible; no secrets exposed.

### G. Windows monitoring

- **CPU utilization:** Win32_Processor (percentage, 5-min samples)
- **Memory utilization:** Win32_OperatingSystem (total, free, percentage, 5-min samples)
- **Disk utilization:** Win32_LogicalDisk (total, free, used, percentage, per-drive); disk health where S.M.A.R.T. available
- **Network interface utilization:** Win32_NetworkAdapterConfiguration (inbound/outbound packets, bytes); interface speed
- **System uptime:** Win32_OperatingSystem (last boot time, uptime)
- **Service status:** Win32_Service (name, display name, state: running/stopped/paused, start type)
- **Windows event information:** Win32_NTLogEvent tail 15-min (Application, System channels); event ID, source, message summary
- **No Windows connection or credential testing authorized.** Mock data only.
- **Mock data requirement:** 2-3 Windows servers; CPU/mem/disk time-series (5-min samples, last 24h); disk health (OK/Warning/Fail per drive); network interface stats (packets, bytes, errors, discards); uptime (boot time); service list (3-5 services with states); eventlog tail (3-5 events with ID/source/summary).
- **Completion criterion:** Windows monitoring page renders with mock data; all metric sections populated; DemoDataBadge visible; no real WinRM connection.

---

## 6. UI/UX recommendations

### 6.1 Theme and layout

- **Dark and light themes:** Support both via CSS `prefers-color-scheme` media query and a manual toggle. Base colors from `index.css` (`#f8f9fa` light, `#212523` dark suggestion). Ensure contrast ratio >= 4.5:1 for text.
- **Responsive layout:** Sidebar collapses to hidden on `<768px` (already in `index.css`). Mobile-first approach: bottom-tab navigation on narrow screens.
- **Sidebar navigation:** Fixed left sidebar (200-250px), collapsible brand/logo. Active page highlighted. Footer shows "Demo Environment" label (consistent with existing `SidebarNav.tsx`).
- **Top navigation with global search:** Header includes breadcrumb and global search input (optional phase addition).
- **KPI cards:** Summary-grid layout (auto-fit minmax 140px 1fr). Hover state, subtle border emphasis. Summary-up/down color coding (green `#28a745`, red `#dc3545`).
- **Interactive charts:** Use ECharts or uPlot (lightweight, no heavy dependencies). Chart responsiveness (resize on container change). Data point tooltips. Loading skeleton while data fetches.
- **Device status indicators:** Color-coded badges (green up, red down, yellow unreachable/alert). Tooltip with last-seen timestamp.
- **Alert severity indicators:** Critical (red `#dc3545`), Warning (orange `#ffc107`), Minor (amber), Info (blue). Blinking pulse for new/unacknowledged alerts (CSS animation, 1s repeat).
- **Device detail tabs:** Pill-style tab navigation (Overview, Interfaces, Alerts, Monitoring History). Tab content areas with loading skeletons.
- **Empty states:** Clear illustration + action-oriented text (e.g., "No devices found. Add devices via monitoring configuration."). Illustration can be SVG or text-based.
- **Loading and error states:** Skeleton placeholders during data fetch. Error inline with dismiss action + retry button. Network error vs data error distinguished.

### 6.2 Readability at scale

- Design for hundreds or thousands of devices:
  - Table virtualization or scrollable tbody with fixed header for device inventory.
  - Chart aggregation: 24h view downsampled to hourly; zoom-to-detail for selected range.
  - KPI cards always visible regardless of device count.
  - Search and filter essential — raw lists must not be presented at scale.
  - Pagination or infinite scroll for device tables (pagination preferred for predictable UI).

### 6.3 Visual design constraints

- Avoid unnecessary visual complexity: no gradients, no glassmorphism, no excessive shadows.
- Use the existing color palette sparingly and consistently.
- All interactive elements must have clear focus states (:focus-visible).
- Color must not be the only means of conveying information (e.g., error state also includes text + icon).
- Text resize to 200% must not overflow or truncate cutoff content.
- CSS `prefers-reduced-motion` respected: chart animations reduced or disabled.

### 6.4 Dependency policy

- **Do not introduce a new frontend framework or major dependency without documenting the justification.**
- ECharts and uPlot are referenced in `docs/ARCHITECTURE.md` as the planned charting libraries. If used, they should be added via `package.json` devDependencies with version pinning.
- TanStack React Query and React Router are already dependencies (verified in `package.json`).
- Any new dependency must not increase the bundle size unreasonably and must have type definitions.
- Preferred approach: use existing CSS and minimal JS additions before adding new libraries.

---

## 7. Mock-data strategy

### 7.1 Principles

- **Isolated:** Mock data lives only in frontend components; no PostgreSQL, no API, no Docker, no runtime operations.
- **Realistic but clearly labeled:** Mock data resembles real monitoring results but includes `DemoDataBadge` or equivalent labeling.
- **Deterministic:** Same mock data produces same UI output; useful for development and testing without a running backend.
- **Versioned:** Mock datasets are documented and can be updated independently of backend changes.

### 7.2 Mock datasets required

| Dataset | Size | Key fields | Usage |
|---|---|---|---|
| **Devices** | 20-30 records | id, hostname, ip, vendor, type, site, status, cpu, mem, lastSeen | Dashboard KPI, DeviceInventory table, Device Details source |
| **Availability history** | 24h × 5-min = 288 samples per device | timestamp, device_id, is_up | Dashboard availability trend, device details history |
| **Performance metrics** | CPU/mem per device | timestamp, device_id, cpu_pct, mem_pct | Dashboard trend charts, device details CPU/mem |
| **Interfaces** | 3-5 per device | ifIndex, name, description, speed, admin_status, oper_status | Interface monitoring table, device details |
| **Interface traffic** | 24h × 5-min = 288 samples per if | timestamp, ifIndex, in_bytes, out_bytes, errors, discards | Interface traffic graphs, utilization percentage |
| **Alerts** | 8-12 records | id, device_id, severity, title, description, timestamp, acknowledged, resolved | Alerts list, alert filtering, alert lifecycle stubs |
| **Windows servers** | 2-3 records | hostname, ip, os_version, cpu_pct, mem_pct, disk_health, services, events | Windows monitoring page |
| **SNMP configs** | 1 per vendor type | hostname, version, communityOrUsername, timeout, retries, enabled | Monitoring configuration mock |
| **Credential references** | 1 per monitor type | placeholder ID, vendor, enabled | Configuration UI — never raw secrets |

### 7.3 Mock data design pattern

Each frontend component should follow this pattern:

```tsx
// Demo data constant
const demoDevices = [/* 20-30 records */];

// Component
export default function MyPage() {
  const [data, setData] = useState<Type[]>([]);
  const [useDemo, setUseDemo] = useState(true);

  useEffect(() => {
    async function load() {
      setUseDemo(true); // start with demo
      try {
        const resp = await fetchApi(); // real API call
        if (resp.data.length === 0) setUseDemo(false);
        else setData(resp.data);
      } catch (e) {
        setUseDemo(true); // fallback on error
        setData(demoItems);
      } finally {
        setIsLoading(false);
      }
    }
    load();
  }, []);

  return (
    <section>
      {useDemo && <DemoDataBadge />}
      {/* ... UI using data ... */}
    </section>
  );
}
```

### 7.4 Mock-data constraints

- Must not require PostgreSQL, production API access, or any Stage 12 database changes.
- Must not modify existing backend contracts (`backend/app/main.py`, `backend/app/config.py`, `backend/tests/test_health.py`).
- Must not alter API client types (`frontend/src/api/client.ts`).
- Must clearly distinguish mock data from real monitoring results (DemoDataBadge or equivalent).
- Datasets must be self-contained within the frontend `src/` directory or the `docs/` directory.

---

## 8. Frontend component breakdown

Components that can be developed independently with mock data:

| Component | Page | Mock data capable | Depends on |
|---|---|---|---|
| `Badge.tsx` | All | Yes | None |
| `DemoDataBadge` pattern | All | Yes | None (CSS class) |
| `Header.tsx` | Root | Yes (API health indicator with fallback) | None (uses /api/v1/health which is proxied) |
| `SidebarNav.tsx` | Root | Yes | NAV_ITEMS from App.tsx |
| `DashboardLayout.tsx` | Root | Yes | NAV_ITEMS, currentPage state |
| `DashboardOverview.tsx` | Dashboard | Yes | demoDevices array, summaryFromDevices helper |
| `DeviceInventory.tsx` | Devices | Yes | demoDevices array, Device interface, api/client.getDevices |
| `MonitoringAlerts.tsx` | Monitoring | Yes | demoDevices array, demo alert data |
| `DeviceDetails.tsx` (new) | Devices | Yes | selected device, availability history, CPU/mem mock data, recent alerts |
| `InterfaceMonitoring.tsx` (new) | Devices | Yes | selected device, interface table, traffic time-series mock |
| `AlertsList.tsx` (new) | Alerts | Yes | demo alerts array, severity filter, acknowledgment stub |
| `ConfigForm.tsx` (new) | Settings | Yes | template per vendor, credential placeholder references |
| `WindowsMonitoring.tsx` (new) | Monitoring | Yes | Windows server mock data |

Components requiring existing backend API:

| Component | Required API endpoint | Status |
|---|---|---|
| `DeviceDetails` (real) | `GET /api/v1/devices/{id}` | Not implemented |
| `InterfaceMonitoring` (real) | `GET /api/v1/interfaces` or `GET /api/v1/devices/{id}/interfaces` | Not implemented |
| `AlertsList` (real) | `GET /api/v1/alerts` with filters | Not implemented |
| `ConfigForm` (real) | `POST/GET /api/v1/credentials`, `GET /api/v1/configs/*` | Not implemented |
| `WindowsMonitoring` (real) | WinRM/WMI data via poller | Not wired |

Components blocked by authentication/RLS decisions:

- Any component that would display raw tenant data cross-org (A43 RLS concerns block cross-org data display).
- Any component invoking `/api/v1/*` endpoints without authenticated session (currently no auth, but governance requires separate authorization before API connection).

Components requiring future monitoring collectors:

- Any component that queries `metric_if`, `metric_host`, `metric_sensor` continuous aggregates (blocked until A43 resolved and API exposed).
- Any component that requires real-time WS data (`/ws` endpoints).
- Any component that requires scheduler/poller status (blocked until Stage 12 A/B startup authorized).

---

## 9. Backend integration dependencies

### 9.1 API endpoints needed (future phases)

| Endpoint | Method | Purpose | Priority |
|---|---|---|---|
| `/api/v1/devices/{id}` | GET | Single device details | D4 |
| `/api/v1/devices/{id}/interfaces` | GET | Interface list per device | D5 |
| `/api/v1/alerts` | GET | Alert list with filters | D6 |
| `/api/v1/alerts/{id}:ack` | POST | Acknowledge alert | D6 |
| `/api/v1/alerts/{id}:resolve` | POST | Resolve alert | D6 |
| `/api/v1/credentials/meta` | GET | Credential metadata (no secret) | F4 |
| `/api/v1/configs/latest` | GET | Latest monitoring configuration | F4 |
| `/api/v1/metrics/query` | GET | Aggregated metrics query | D5/D6 |
| `/api/v1/windows/metrics` | GET | Windows agentless metrics | G4 |

### 9.2 Backend integration constraints

- **Do not invent backend endpoints or claim that planned APIs already exist.** All API types must match verified source code.
- **Do not connect the new UI to an unverified database or API.** All mock-data development must remain isolated.
- **Do not modify existing backend contracts.** Changes to `backend/app/main.py`, `backend/app/config.py`, or `backend/tests/test_health.py` require separate authorization.
- **Do not stage, commit, reset, checkout, stash, or clean** any tracked files.

### 9.3 Authentication and authorization dependencies

- No authentication is implemented in the current Phase 1 shell (confirmed from `API_CONTRACT_PHASE1.md` and `ARCHITECTURE.md`).
- CORS `allow_methods=["GET"]` only; no auth schemes or guards.
- JWT-based RBAC and RLS (`app.current_org`) are Stage 11 / A43 workstream — **paused**.
- Any future API endpoint that requires authentication must raise through an approved gate (per `db_not_wired()` stub docstring).
- The dashboard UI should be designed to operate with or without authentication; the API health indicator and demo-data fallback pattern support this.
- **Do not modify authentication, authorization, RLS, database schemas, migrations, or application access-control paths.** These are preserved as-is per governance baseline.

---

## 10. Suggested implementation stages

The following stages are proposed, not automatic execution authorization. Each stage depends on governance approval and completion of preceding stages.

| Stage | Title | Can operate independently? | Dependencies |
|---|---|---|---|
| **D1** | Requirements and architecture plan | Yes (this deliverable) | None — governance baseline preserved |
| **D2** | Dashboard layout and navigation | Yes | D1 complete; existing Layout/Nav components reusable |
| **D3** | Main dashboard with mock data | Yes | D1, D2; demoDevices, summaryFromDevices |
| **D4** | Device inventory and device details | Partially | D1, D3; mock datasets for 20+ devices; DeviceDetails new component |
| **D5** | Interface monitoring visualizations | Partially | D1, D4; interface mock data, traffic time-series |
| **D6** | Alert management UI | Partially | D1; alert mock data, severity models, lifecycle stubs |
| **D7** | Monitoring configuration UI | No | D1; requires governance decision on credential model (A43 deferred); SNMP v2c/v3, WMI/WinRM config |
| **D8** | Integration planning and dependency review | Yes | D1–D7 complete; documentation of all API gaps; governance sign-off |

**Recommended sequence:** Start with D1 → D2 → D3 (fully independent, mock-data only). D4 can proceed in parallel with D3 using mock data. D5 and D6 require D4 completion. D7 requires explicit architecture-owner authorization (A43 deferred, N5/N6 unspecified). D8 is the review gating all stages.

**Which stages can be implemented independently:** D1, D2, D3, D8. These require no backend API, no database, no Docker, no runtime operations, and no changes to governance boundaries.

**Stages requiring additional approval:** D4 (beyond mock data, needs API endpoint definition), D5 (needs interface data model), D6 (needs alert lifecycle model), D7 (requires A43 resolution or explicit architecture decision on credential model and cross-tenant access).

---

## 11. Strict prohibitions

This phase (and all subsequent phases until explicitly authorized) must not:

- Create or modify frontend source code (`.tsx`, `.ts`, `.css`, `.html` in `frontend/src/` or `frontend/dist/`).
- Create or modify backend source code (`.py` in `backend/app/`).
- Modify database schemas or migrations (files in `db/migrations/`, `db/scripts/`).
- Modify authentication or RLS (any `pg_policy`, `current_setting('app.current_org')`, JWT/role configuration).
- Modify Docker or Compose configuration (files in project root, `docker-compose*.yml`, `.env*` files).
- Start, stop, or restart any service (no `docker compose up/down`, no service management).
- Run application builds or tests (no `npm run build`, `npm test`, `vite build`, `vitest`, `fastapi testclient`).
- Connect to PostgreSQL (no `psql`, no SQL execution, no database catalog inspection).
- Execute SQL (no `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `CREATE`, `DROP` against any database).
- Install dependencies (no `npm install`, `pip install`, `yarn add`, etc.).
- Access real network devices (no SNMP queries, no ICMP pings, no WinRM/SSH connections to production or lab devices).
- Change monitoring configurations (no poller config edits, no credential changes, no SNMP profile modifications).

Only permitted: documentation, read-only source inspection, whitespace checks, git status verification.

---

## 12. Verification

### 12.1 Required sections present

The document must contain all of the following, clearly marked with `##` or `###` headers:

1. Executive summary
2. Existing application architecture assessment
3. Implemented versus missing dashboard functionality
4. Dashboard page and navigation structure
5. Functional requirements for each dashboard section
6. UI/UX recommendations
7. Mock-data requirements
8. Frontend component breakdown
9. Backend integration dependencies
10. Security and authentication dependencies
11. Suggested implementation stages
12. Dependencies, risks, and acceptance criteria
13. Explicit scope exclusions and governance boundaries

### 12.2 Whitespace check

Run a direct whitespace check on the new untracked document:
- No trailing spaces at end of any line.
- No tab characters used for indentation.
- Reasonable line lengths (no lines exceeding 200 characters except where intentionally long, e.g., SQL-like structures).

### 12.3 `git diff --check`

Run `git diff --check` — must be clean (no whitespace errors introduced in any tracked file).

### 12.4 Final Git status

Record final `git status --short` — must show:
- Only the intended new document as `?? docs/NMS_DASHBOARD_DEVELOPMENT_PLAN.md` (untracked).
- Zero modified tracked files (no ` M` prefixes).
- No deleted files (no `D` entries).
- All pre-existing modifications preserved (`.env*`, `backend/app/main.py`, `frontend/src/App.tsx`, etc., remain as they were).

### 12.5 Confirmation of no operations

- No SQL, Docker, database, runtime, test, migration, refresh, or backfill operations performed.
- No source files modified (frontend, backend, or docs outside the new document).
- No staging, committing, resetting, checking out, stashing, or cleaning.

---

## 13. Final report

Report the following:

- **Existing frontend and backend architecture:** React+TS+Vite SPA, FastAPI shell, confirmed from source inspection.
- **Current dashboard capabilities:** DashboardOverview KPIs, DeviceInventory table with mock data, MonitoringAlerts grid, Header/Sidebar navigation, Health page with CSV export.
- **Missing functionality:** Device details, interface monitoring, alert management, monitoring configuration, Windows monitoring, SNMP collection, WMI/WinRM support, reports.
- **Recommended UI design:** Dark/light themes, responsive sidebar, KPI cards, interactive charts (ECharts/uPlot), device status indicators, alert severity indicators, device detail tabs, useful empty states, clear loading/error states.
- **Proposed implementation stages:** D1 through D8 as defined above; D1–D3 fully independent with mock data.
- **Features suitable for isolated mock-data development:** Dashboard Overview, Device Inventory (with mock data), Main Dashboard KPIs and trends, Header/Nav/Sidebar, Health page.
- **Features blocked by unresolved security or backend dependencies:** Device Details (no API), Interface Monitoring (no IF-MIB data), Alert Management (no alert API), Monitoring Configuration (A43 deferred, credential model unspecified), Windows Monitoring (no WinRM/WMI integration), any component requiring PostgreSQL/Redis API access.
- **Exact document path:** `docs/NMS_DASHBOARD_DEVELOPMENT_PLAN.md`
- **Git status and verification results:** `git status --short`, `git diff --check` output, whitespace check pass/fail.
- **Confirmation that no runtime, database, Docker, source-editing, or test operations occurred.**

**Do not begin D2 automatically.** Stop after delivering the D1 plan and recommend the next independently safe implementation stage (recommended: D2 — Dashboard layout and navigation, or D3 — Main dashboard with mock data, both independently safe).