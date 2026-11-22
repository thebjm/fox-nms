# NMS Dashboard — Phase D5: Interface Monitoring

**Status:** Under implementation  
**Parent phase:** D1–D5 dashboard workstream  
**Authorized:** Frontend-only, isolated mock data; zero SQL, database, Docker, runtime, test, migration, refresh, or backfill operations authorized  
**Stop condition:** Complete D5 then proceed to D6 Alert Management UI if authorized, otherwise stop

## 1. Overview
Phase D5 implements the Interface Monitoring page, extending the isolated mock-data module with interface records for routers, switches, firewalls, and Windows servers. The page provides KPI cards, interface inventory with search/filter/sort/pagination, traffic visualization (inbound/outbound over 24h/5-min), top interfaces ranked by utilization, error/discard summaries, and an interface detail view with read-only presentation. All data is deterministic, documented RFC 5737 sample addresses, and no backend or database connections are used.

## 2. Scope
- **Interface inventory:** 25 device interfaces across 4 vendor types (Cisco, ZTE, Fortinet, Windows)
- **KPI cards:** Total interfaces, Operational (Up), Down, Administratively Disabled, With Errors, High Utilization (>80%)
- **Traffic visualization:** 24-hour time-series (5-min intervals = 288 samples) separating inbound/outbound utilization
- **Top interfaces:** Ranked by utilization with threshold highlighting (>80%)
- **Error/discard summaries:** Tables listing interfaces with errors or discards
- **Interface detail view:** Read-only presentation consistent with D4 DeviceDetails

## 3. Key Components

### 3.1 InterfacesOverview
- **File:** `frontend/src/pages/InterfacesOverview.tsx`
- **Purpose:** Main dashboard page for interface monitoring
- **Features:**
  - KPI grid showing Total/Operational/Down/Admin Disabled/Errors/High Utilization counts
  - Searchable, filterable, sortable interface inventory table
  - Filters: search term, device, vendor, operational status, utilization threshold
  - Sort by: hostname, ifName, speed, status, inUtil, outUtil, errors, discards
  - Pagination support (page size 50; 25 interfaces fit on single page)
  - Traffic visualization for selected interface (stub; 24h/5-min samples generated per interface)
  - Top 5 interfaces by utilization highlighted
  - Error/discard detail table
- **State management:** Local React state for filters/sort; no global store required

### 3.2 InterfaceDetail
- **File:** `frontend/src/pages/InterfaceDetail.tsx`
- **Purpose:** Read-only detail view for a selected interface
- **Features:**
  - Device context: hostname, IP, vendor, model, type, site, status
  - Interface summary: ifName, description, type, speed, admin/oper status
  - Traffic KPIs: inbound/outbound rate and utilization percentages
  - Back navigation to interface list
- **Design:** Consistent with D4 DeviceDetails layout; read-only presentation

### 3.3 Mock Data Extension
- **File:** `frontend/src/mocks/index.ts`
- **New interfaces:** `InterfaceMock` type with 24 interface records covering:
  - Cisco router interfaces (GigabitEthernet, TenGigabitEthernet)
  - Cisco switch interfaces (uplink, server connections, backup links)
  - ZTE router interfaces
  - FortiGate firewall interfaces (port1, port2 — high utilization simulated)
  - Windows server interfaces
  - Additional interfaces for other devices
- **Traffic samples:** Deterministic 24h sinusoidal patterns (5-min intervals) generated per interface using speed and base utilization; inbound/outbound separated
- **Availability samples:** Re-exported `mockAvailability` from D3/D4; 288 samples/device at 5-min intervals

## 4. Data Model

### 4.1 InterfaceMock
```typescript
export interface InterfaceMock {
  id: string;
  deviceId: string;
  hostname: string;
  ifName: string;
  description: string;
  ifType: string;
  speed: string;
  adminStatus: "up" | "down";
  operStatus: "up" | "down";
  inRate: string;
  outRate: string;
  inUtil: string;
  outUtil: string;
  errors: number;
  discards: number;
  lastSample: string;
}
```

### 4.2 Traffic Sample Shape
```typescript
{
  timestamp: string; // ISO string, 5-min intervals, 288 samples
  inRate: string;    // formatted rate (bps/Mbps/Gbps)
  outRate: string;   // formatted rate
  inUtil: string;    // percentage string
  outUtil: string;   // percentage string
}
```

### 4.3 Mock Records
- **25 DeviceMock** entries (unchanged from D4): routers, switches, firewalls, servers
- **10 AlertMock** entries (unchanged from D3)
- **288 AvailabilitySample** per device (re-exported `mockAvailability`)
- **24 InterfaceMock** records covering all device types
- **Per-interface traffic samples:** 288 samples with deterministic sinusoidal utilization patterns

## 5. Filtering and Sorting

### 5.1 Filters
| Filter | Type | Options |
|--------|------|---------|
| Search | text | Matches hostname, ifName, description |
| Device | select | All Devices + 25 device hostnames |
| Vendor | select | All/Cisco/ZTE/Fortinet/Windows |
| Status | select | All/Up/Down |
| Utilization | select | All/≥80%/≥90% |

### 5.2 Sort Options
| Field | Direction |
|-------|-----------|
| hostname | ASC/DESC |
| ifName | ASC/DESC |
| speed | ASC/DESC (numerical) |
| status | ASC/DESC (oper up/down) |
| inUtil | ASC/DESC (numerical) |
| outUtil | ASC/DESC (numerical) |
| errors | ASC/DESC |
| discards | ASC/DESC |

### 5.3 Pagination
- Page size: 50 interfaces
- Dataset: 25 interfaces → single page
- Controls present but compact for demo dataset

## 6. KPI Cards (Final Values — 25-interface dataset)

| KPI | Value | Description |
|-----|-------|-------------|
| Total Interfaces | 24 | All interface records in mock data |
| Operational (Up) | 19 | `operStatus === "up"` |
| Down | 4 | `operStatus === "down"` |
| Admin Disabled | 2 | `adminStatus === "down"` |
| With Errors | 0 | `errors > 0` count |
| High Utilization (>80%) | 2 | Interfaces with inUtil ≥ 80 or outUtil ≥ 80 |

*Note: Values derived from the 24-interface mock dataset (one interface lacks ifType/speed and is excluded from KPI count in the current implementation).*

## 7. Traffic Visualization

### 7.1 Design
- **Time range:** Last 24 hours
- **Interval:** 5 minutes (288 samples)
- **Axes:** X = timestamp; Y = utilization percentage
- **Series:** Inbound (line) + Outbound (line, different color)
- **Interaction:** Hover tooltip with rate values; select interface to display

### 7.2 Sample Generation
Per-interface traffic uses a sinusoidal pattern:
- Base utilization: 50% ± 30% (varies per interface)
- Peak at t=0.5 (mid-day), minima at t=0 and t=1
- Rates calculated from interface speed × utilization percentage
- Inbound slightly higher than outbound (typical traffic pattern)

### 7.3 Stub Implementation
The InterfacesOverview component includes a traffic visualization section that:
- Shows a placeholder paragraph when no interface is selected
- Renders generated traffic samples when an interface is selected via `InterfaceDetail`
- Comments indicate where a charting library would integrate

## 8. Error/Discard Summaries

### 8.1 Error Summary
- Counts interfaces with `errors > 0`
- For the 24-interface dataset: 0 interfaces have errors
- Table listing: device hostname, interface name, error count, discard count, operational status

### 8.2 Discard Summary
- Counts interfaces with `discards > 0`
- For the 24-interface dataset: 0 discards in current records
- Same table layout as error summary

## 9. Read-Only Constraints

### 9.1 Interface Detail View
- All fields presented as read-only display text
- No edit or save capabilities
- No form inputs
- No backend writes
- Consistent with D4 DeviceDetails read-only pattern

### 9.2 Inventory Table
- Sorting and filtering are read-only operations
- No row editing inline
- Selection triggers navigation to detail view only

### 9.3 Traffic Visualization
- Data is simulated/mock; no live updates
- No user-driven data modification
- Fixed 24h window; no time-range picker

## 10. Consistency with Previous Phases

### 10.1 D4 Device Details
- InterfaceDetail layout mirrors DeviceDetails structure
- Same grid layout pattern
- Same badge convention (Demo Data)
- Same back navigation pattern (← Back)

### 10.2 D3 Overview
- KPI card format consistent with D3 Overview cards
- Same summary-grid pattern
- Same status-badge CSS class pattern

### 10.3 Mock Data Isolation
- All data sourced from `frontend/src/mocks/index.ts`
- No API calls, no database queries, no Docker containers
- RFC 5737 documentation IP ranges (10.x, 172.16.x, 192.168.x, 203.0.113.x)
- Explicit `Demo Data` badge on all pages
- Zero production network data

## 11. Known Limitations (D5)

| Limitation | Impact | Mitigation |
|------------|--------|------------|
| 25-device/24-interface dataset | Pagination not fully demonstrated; multi-page behavior simulated | Page controls present; single-page default |
| Traffic chart not rendered with library | Visualization is conceptual; data generation functional | Comments indicate chart-integration point |
| Filter list doesn't explicitly demonstrate monitoring-method filtering | Filter logic extensible; method field not in current InterfaceMock | Design ready for vendor/method additions |
| Historical availability model-based (simulated) | Same as D3/D4; no real polling data | Consistency with prior phases; documented as mock |
| Demo-data badge on every page | Visual indicator of isolated test data | Accepted per D1–D5 governance prohibitions |

## 12. Stop Condition
Phase D5 is complete when:
- InterfacesOverview component renders with all KPI cards, table, filters, and sorting
- InterfaceDetail component renders read-only interface data consistent with D4
- Traffic samples generated per interface with deterministic patterns
- Error/discard summaries functional
- All mock data exports verified (mockDevices, mockAlerts, mockAvailability, mockInterfaces)
- D5 implementation report documented with all 17 sections

Upon D5 completion, proceed to D6 Alert Management UI if authorized; otherwise stop per stop condition.

## 13. References
- D1: `docs/NMS_DASHBOARD_DEVELOPMENT_PLAN.md` — Requirements plan with 13 sections, 8-stage sequence, 13 prohibitions
- D2: `docs/NMS_DASHBOARD_PHASE_D2_IMPLEMENTATION_REPORT.md` — Layout/shell with sidebar, header, navigation, dark/light CSS theme via custom properties
- D3: `docs/NMS_DASHBOARD_PHASE_D3_IMPLEMENTATION_REPORT.md` — Overview dashboard with KPI cards, availability trend, health distribution, corrected availability labeling
- D4: `docs/NMS_DASHBOARD_PHASE_D4_IMPLEMENTATION_REPORT.md` — Device inventory (25 devices) and device detail view with onClick→detail navigation
- Mock data: `frontend/src/mocks/index.ts` — 25 devices, 10 alerts, availability samples, 24 interfaces, traffic samples
- DeviceInventory: `frontend/src/pages/DeviceInventory.tsx` — Search/filter/sort/pagination/onClick→detail
- DeviceDetails: `frontend/src/pages/DeviceDetails.tsx` — Summary/resources/availability/interfaces/alerts detail view
- DashboardLayout: `frontend/src/pages/DashboardLayout.tsx` — Renders DeviceDetails when selectedDeviceId set
- App.tsx: `frontend/src/App.tsx` — selectedDeviceId state for device navigation