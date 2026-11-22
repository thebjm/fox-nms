# NMS Backend API Contract Specification

## 1. Executive Summary

This phase defines the proposed API contracts between the completed NMS frontend (phases D1-D8) and the future backend monitoring platform. The specification is documentation and design only — no backend implementation, API endpoint creation, database modification, or runtime operations are authorized.

**Key Distinctions:**

- **IMPLEMENTED**: Existing FastAPI routes in `backend/app/main.py` (health, device list/detail at `/api/v1/...`)
- **PARTIALLY IMPLEMENTED**: Routes with in-memory prototypes but limited scope (5 devices, no DB, no auth)
- **DOCUMENTED ONLY**: Proposed contracts from D8 integration review, not yet implemented
- **PROPOSED**: New endpoints and schemas requiring future authorization and implementation
- **UNKNOWN**: Areas requiring further architectural decision

**Governance Baseline (preserved throughout):**

- A43: UNRESOLVED SECURITY CONCERN — no credential API, no credential storage, no SNMP collection
- R-PROV-01: OPEN / NOT VERIFIED — no credential model authorized
- T2: UNRESOLVED — no real device communication
- T3: INCONCLUSIVE — no WMI/WinRM verification
- T4: BLOCKED / NOT SPECIFIED — no PostgreSQL, no API contracts, no database
- N5: NOT SPECIFIED — no backend credential store specified
- N6: NOT SPECIFIED — no key management system specified
- Migrations 01-11: FROZEN — no schema or migration changes
- Migration 12: UNAUTHORIZED — no backend API additions
- Stage 4: NOT AUTHORIZED — no SNMP collection, no real device interaction
- Stage 12 A/B startup: NOT AUTHORIZED — no polling jobs, no schedulers
- All four Stage 12 readiness gates: NOT SATISFIED

**No source files were modified during this review. All pre-existing work is preserved.**

## 2. Existing Backend Assessment

### 2.1 FastAPI Application Entry Point

**File:** `backend/app/main.py`

**Status:** IMPLEMENTED (Phase 1 shell)

The FastAPI application has these endpoints:

| Endpoint | Method | Status | Notes |
|---|---|---|---|
| `GET /healthz` | GET | IMPLEMENTED | Basic health status |
| `GET /readyz` | GET | IMPLEMENTED | Readiness checks |
| `GET /api/v1/health` | GET | IMPLEMENTED | API version metadata |
| `GET /metrics` | GET | IMPLEMENTED | Prometheus-format metrics text |
| `GET /api/v1/devices` | GET | IMPLEMENTED | Device list with pagination/filtering (5 in-memory devices) |
| `GET /api/v1/devices/{device_id}` | GET | IMPLEMENTED | Single device detail (5 in-memory devices) |

**CORS:** `allow_methods=["GET"]` only, configured via `settings.cors_origins`

**Status:** Database intentionally not wired (`db_not_wired()` stub in `backend/app/deps.py`). No tenant data or device data accessible.

### 2.2 Backend Schemas

**File:** `backend/app/devices.py`

**Status:** IMPLEMENTED (in-memory prototype)

**Device schema fields:**

| Field | Type | Status | Notes |
|---|---|---|---|
| `id` | `str` | IMPLEMENTED | Stable string IDs (e.g. "dev-001") |
| `hostname` | `str` | IMPLEMENTED | Validated non-empty |
| `mgmt_ip` | `str` | IMPLEMENTED | IPv4/IPv6 string, validated non-empty |
| `device_type` | `str` | IMPLEMENTED | Must be from: switch, router, firewall, server, ap, load-balancer, other |
| `status` | `str` | IMPLEMENTED | Must be from: active, unreachable, pending, retired; default "active" |
| `last_seen_at` | `Optional[datetime]` | IMPLEMENTED | Can be null |
| `created_at` | `datetime` | IMPLEMENTED | Fixed to demo creation dates |
| `updated_at` | `datetime` | IMPLEMENTED | Fixed to demo update dates |

**Demo devices (5 records, in `_DEMO_DEVICES`):**

| ID | Hostname | IP | Type | Status |
|---|---|---|---|---|
| dev-001 | nms-core-01 | 10.0.1.1 | switch | active |
| dev-002 | nms-core-02 | 10.0.1.2 | router | active |
| dev-003 | nms-edge-01 | 10.0.2.1 | firewall | unreachable |
| dev-004 | nms-edge-02 | 10.0.2.2 | switch | active |
| dev-005 | nms-app-01 | 10.0.3.1 | server | active |

**DeviceListResponse envelope:** `data: list[Device]`, `total: int`, `page: int`, `page_size: int`

**DeviceDetailsResponse envelope:** `data: Device`

**Status:** No database integration. Records reset on process restart. No authentication, no tenant isolation.

### 2.3 Configuration

**File:** `backend/app/config.py`

**Status:** IMPLEMENTED (environment-only)

**Settings dataclass fields:**

| Field | Type | Default | Notes |
|---|---|---|---|
| `app_env` | `str` | "dev" | Environment identifier |
| `api_version` | `str` | "0.1.0-phase1" | Single source of truth for API version |
| `cors_origins` | `tuple` | `("http://localhost:5173",)` | Comma-separated from env var |

**Status:** No secrets, no database connection, environment-only configuration.

### 2.3 Error Handling

**Status:** Standard FastAPI HTTP exceptions. No custom error models. No consistent error response format across endpoints.

### 2.4 Authentication and Authorization

**Status:** NONE implemented.

- `backend/app/main.py`: No auth dependencies, CORS `allow_methods=["GET"]` only
- `backend/app/deps.py`: `db_not_wired()` raises 503 — database not wired in Phase 1
- No JWT, no RBAC, no RLS, no token authentication
- No authorization middleware
- All governance blockers (A43, R-PROV-01, T2-T4, N5/N6) prevent auth implementation

### 2.5 Database Integration Status

**Status:** INTENTIONALLY NOT WIRED.

- `db_not_wired()` stub in `backend/app/deps.py` raises 503 on any database access
- No SQLAlchemy models, no migrations, no session management
- `db/scripts/` contains migration scripts but none are applied
- TimescaleDB hypertables, Redis Streams all undepered
- Any future database dependency must raise through an approved gate

## 3. API Resource Groups

### A. Devices

| Operation | Method | Purpose | Proposed Path |
|---|---|---|---|
| List devices | GET | List all devices with pagination and filters | `/api/v1/devices` |
| Create device | POST | Register a new device (future authorization required) | `/api/v1/devices` |
| Get device | GET | Retrieve device details by ID | `/api/v1/devices/{device_id}` |
| Update device | PUT | Update device metadata (future authorization required) | `/api/v1/devices/{device_id}` |

**Request fields (GET `/api/v1/devices`):**

| Parameter | Type | Required | Description |
|---|---|---|---|
| `page` | `int` | No | Page number, 1-indexed, default 1 |
| `page_size` | `int` | No | Items per page, default 50, max 200 |
| `status` | `str` | No | Filter by status: active, unreachable, pending, retired |
| `device_type` | `str` | No | Filter by device type: switch, router, firewall, server, ap, load-balancer, other |
| `hostname` | `str` | No | Filter by hostname substring match |

**Response fields:**

```json
{
  "data": [
    {
      "id": "dev-001",
      "hostname": "nms-core-01",
      "mgmt_ip": "10.0.1.1",
      "device_type": "switch",
      "status": "active",
      "last_seen_at": "2026-01-15T14:00:00Z",
      "created_at": "2026-01-15T10:00:00Z",
      "updated_at": "2026-01-15T10:00:00Z"
    }
  ],
  "total": 25,
  "page": 1,
  "page_size": 50
}
```

**Query parameter validation:**

- `page`: `ge=1`
- `page_size`: `ge=1, le=200`
- `status`: must be one of: active, unreachable, pending, retired
- `device_type`: must be one of: switch, router, firewall, server, ap, load-balancer, other
- `hostname`: free text substring match

**Expected errors:**

- `400`: Invalid query parameters
- `404`: No devices match filters (total=0, but pagination still returns empty page_data)

**Authorization dependency:** NONE (read-only, governance-blocked from auth implementation)

**Implementation dependencies:** 
- Backend: Scale from 5 to 25 in-memory devices, or wire PostgreSQL
- Frontend: `getDevices()` in `frontend/src/api/client.ts` already supports these params

### B. Device Metrics

| Operation | Method | Purpose | Proposed Path |
|---|---|---|---|
| Query metrics | GET | Retrieve metric data points for a device | `/api/v1/devices/{device_id}/metrics` |

**Request fields:**

| Parameter | Type | Required | Description |
|---|---|---|---|
| `device_id` | `str` | Yes | Device ID (path parameter also acceptable) |
| `metric` | `"cpu" | "mem" | "in_bytes" | "out_bytes" | "errors" | "discards" | "utilization"` | No | Metric type to retrieve |
| `range_start` | `string` (ISO 8601) | No | Start of date range |
| `range_end` | `string` (ISO 8601) | No | End of date range |
| `aggregation` | `"none" | "avg" | "min" | "max" | "sum"` | No | Metric aggregation |

**Response fields:**

```json
{
  "device_id": "dev-001",
  "metric": "cpu",
  "unit": "percent",
  "data_points": [
    {
      "timestamp": "2026-01-15T10:00:00Z",
      "value": 45.0
    }
  ],
  "missing_data_behavior": "null_for_gaps"
}
```

**Metric types and units:**

| Metric | Unit | Description |
|---|---|---|
| `cpu` | `percent` | CPU utilization percentage |
| `mem` | `percent` | Memory utilization percentage |
| `in_bytes` | `bytes` | Inbound traffic bytes |
| `out_bytes` | `bytes` | Outbound traffic bytes |
| `errors` | `count` | Error count |
| `discards` | `count` | Discard count |
| `utilization` | `percent` | Overall utilization percentage |

**Date range handling:**

- If `range_start` and `range_end` omitted: default to last 24 hours
- If only `range_start` provided: default range of 24 hours from start
- If only `range_end` provided: default range of 24 hours ending at end
- Timestamps in ISO 8601 format, UTC timezone

**Missing data behavior:**

- `null` for gaps in time series where no data was collected
- Frontend should display `null` values as disconnected segments in charts
- Frontend should not interpolate null values

**Expected errors:**

- `400`: Invalid metric type, invalid date range (start > end)
- `404`: Device not found
- `409`: Contradictory date range parameters

**Authorization dependency:** NONE (read-only, governance-blocked)

**Implementation dependencies:** 
- Backend: Metric data source (TimescaleDB hypertables `metric_host`, `metric_if`)
- Frontend: `MetricDataPoint` type in frontend, adapter from backend format

### C. Interfaces

| Operation | Method | Purpose | Proposed Path |
|---|---|---|---|
| List interfaces | GET | List interfaces for a device | `/api/v1/interfaces` |
| Get interface | GET | Retrieve interface details | `/api/v1/interfaces/{ifIndex}` |
| List interface metrics | GET | Retrieve interface metric data | `/api/v1/interfaces/{ifIndex}/metrics` |

**List interfaces request fields:**

| Parameter | Type | Required | Description |
|---|---|---|---|
| `device_id` | `str` | Yes | Device ID |
| `ifIndex` | `string` | No | Specific interface index |

**List interfaces response fields:**

```json
{
  "data": [
    {
      "ifIndex": "1",
      "name": "GigabitEthernet1/1",
      "description": "Uplink to core switch",
      "ifType": "ethernetCsmacd",
      "speed": "1 Gbps",
      "admin_status": "up",
      "oper_status": "up",
      "in_rate": "4.2 Mbps",
      "out_rate": "3.8 Mbps",
      "in_util": "42",
      "out_util": "38",
      "errors": 0,
      "discards": 0
    }
  ]
}
```

**Interface details response fields:**

```json
{
  "ifIndex": "1",
  "device_id": "dev-001",
  "name": "GigabitEthernet1/1",
  "description": "Uplink to core switch",
  "ifType": "ethernetCsmacd",
  "speed": "1 Gbps",
  "admin_status": "up",
  "oper_status": "up",
  "media_type": "rtp",
  "last_physical_up": "2026-01-15T08:00:00Z"
}
```

**Interface metrics response fields:**

```json
{
  "ifIndex": "1",
  "device_id": "dev-001",
  "timestamp": "2026-01-15T10:00:00Z",
  "in_bytes": 4200000,
  "out_bytes": 3800000,
  "in_errors": 0,
  "out_errors": 0,
  "in_discards": 0,
  "out_discards": 0,
  "in_utilization": 42.0,
  "out_utilization": 38.0
}
```

**D5.2 mock-data compatibility reference** (frontend, not approved schema):

The D5.2 mock model uses `InterfaceMock` with fields: `id`, `deviceId`, `hostname`, `ifName`, `description`, `ifType`, `speed`, `adminStatus`, `operStatus`, `inRate`, `outRate`, `inUtil`, `outUtil`, `errors`, `discards`, `lastSample`. The proposed API should be consistent where possible but is a separate design.

**Expected errors:**

- `400`: Invalid ifIndex format
- `404`: Device not found, interface not found
- `409`: Contradictory parameters

**Authorization dependency:** NONE (read-only)

**Implementation dependencies:** 
- Backend: Interface model, metric data from `metric_if` hypertables
- Frontend: Interface inventory table, InterfaceDetail component

### D. Alerts

| Operation | Method | Purpose | Proposed Path |
|---|---|---|---|
| List alerts | GET | List alerts with filtering and pagination | `/api/v1/alerts` |
| Get alert | GET | Retrieve alert detail by ID | `/api/v1/alerts/{alert_id}` |
| Acknowledge alert | POST | Acknowledge an alert | `/api/v1/alerts/{alert_id}:acknowledge` |
| Resolve alert | POST | Resolve an alert | `/api/v1/alerts/{alert_id}:resolve` |
| Assign alert | POST | Assign an alert to a team | `/api/v1/alerts/{alert_id}:assign` |
| Get alert events | GET | Retrieve alert event history | `/api/v1/alerts/{alert_id}/events` |

**List alerts request fields:**

| Parameter | Type | Required | Description |
|---|---|---|---|
| `severity` | `"critical" | "major" | "minor" | "informational"` | No | Filter by severity |
| `device_id` | `str` | No | Filter by device ID |
| `status` | `"active" | "acknowledged" | "resolved"` | No | Filter by lifecycle status |
| `search` | `str` | No | Free text search in title/description/hostname |
| `page` | `int` | No | Page number, 1-indexed, default 1 |
| `page_size` | `int` | No | Items per page, default 10, max 100 |

**List alerts response fields:**

```json
{
  "data": [
    {
      "id": "alc-001",
      "device_id": "dev-003",
      "hostname": "nms-core-03",
      "severity": "critical",
      "title": "Device unreachable",
      "description": "nms-core-03 at 10.1.1.3 has not responded to ICMP polls",
      "lifecycle_status": "active",
      "acknowledged": false,
      "acknowledgement_timestamp": null,
      "acknowledgement_operator": null,
      "resolution_timestamp": null,
      "resolution_operator": null,
      "assigned_team": "unassigned",
      "event_history": [
        {
          "type": "creation",
          "timestamp": "2026-10-31T14:20:00Z",
          "details": "Initial detection — no ICMP response from 10.1.1.3"
        }
      ]
    }
  ],
  "total": 10,
  "page": 1,
  "page_size": 10
}
```

**Get alert response fields:**

```json
{
  "id": "alc-001",
  "device_id": "dev-003",
  "hostname": "nms-core-03",
  "severity": "critical",
  "title": "Device unreachable",
  "description": "nms-core-03 at 10.1.1.3 has not responded to ICMP polls",
  "lifecycle_status": "active",
  "acknowledged": false,
  "acknowledgement_timestamp": null,
  "acknowledgement_operator": null,
  "resolution_timestamp": null,
  "resolution_operator": null,
  "assigned_team": "unassigned",
  "event_history": [
    {
      "type": "creation",
      "timestamp": "2026-10-31T14:20:00Z",
      "details": "Initial detection — no ICMP response from 10.1.1.3"
    }
  ],
  "created_at": "2026-10-31T14:20:00Z",
  "updated_at": "2026-10-31T14:20:00Z"
}
```

**Acknowledge response fields:**

```json
{
  "id": "alc-001",
  "lifecycle_status": "acknowledged",
  "acknowledged": true,
  "acknowledgement_timestamp": "2026-10-31T14:30:00Z",
  "acknowledgement_operator": "team-alpha"
}
```

**Resolve response fields:**

```json
{
  "id": "alc-001",
  "lifecycle_status": "resolved",
  "resolution_timestamp": "2026-10-31T14:45:00Z",
  "resolution_operator": "team-alpha"
}
```

**Assign response fields:**

```json
{
  "id": "alc-001",
  "assigned_team": "team-alpha",
  "assigned_at": "2026-10-31T14:30:00Z"
}
```

**Events response fields:**

```json
{
  "event_history": [
    {
      "type": "creation",
      "timestamp": "2026-10-31T14:20:00Z",
      "details": "Initial detection — no ICMP response from 10.1.1.3"
    }
  ]
}
```

**Severity filtering:**

- `critical`: Highest priority, immediate attention required
- `major`: Significant issue, attention required soon
- `minor`: Issue, attention warranted
- `informational`: Notification only, no action required

**Status filtering:**

- `active`: Alert actively being monitored, not yet acknowledged or resolved
- `acknowledged`: Alert has been acknowledged by a team, issue may still exist
- `resolved`: Issue has been resolved and closed

**Pagination:**

- Default `page_size`: 10
- Max `page_size`: 100
- `page`: 1-indexed

**Expected errors:**

- `400`: Invalid severity/status values, contradictory filters
- `404`: No alerts match criteria (total=0, empty data array)
- `409`: Conflicting filter parameters

**Authorization dependency:** NONE (read-only, governance-blocked from auth implementation)

**D6.2 shared state transition:**

The current D6.2 implementation uses shared in-memory state in `App.tsx`:

```typescript
const [alerts, setAlerts] = useState<AlertMock[]>(initialAlerts);
```

**Transition behavior to persistent backend:**

1. **On API availability:** `setAlerts` replaces `initialAlerts` with `fetchAlertsApi()` result
2. **Concurrency considerations:**
   - Acknowledge/resolve/assign operations must be atomic
   - Last-write-wins semantics for concurrent operations on same alert
   - Event history appends must be sequential (append-only)
   - Alert ID must be globally unique across restarts
3. **Persistence requirements:**
   - Alert lifecycle state (active/acknowledged/resolved)
   - Assignment teams and timestamps
   - Event history append-only log
   - Alert ID persistence across application restarts
4. **Transition protocol:**
   - On initial load: attempt API fetch, fall back to mock state on error
   - On acknowledge/resolve/assign: POST to backend API, update local state from response
   - On error from API: display transient warning, retain local state
   - On application restart: reload from persistent backend state, do not re-initialize mock state

**Blocking decisions:** A43 (unresolved security concern) and R-PROV-01 (open/not verified) prevent any backend state persistence until separately authorized.

### E. Monitoring Configuration

| Operation | Method | Purpose | Proposed Path |
|---|---|---|---|
| List SNMP v2c profiles | GET | List SNMP v2c configuration profiles | `/api/v1/configs/snmp-v2c` |
| List SNMP v3 profiles | GET | List SNMP v3 configuration profiles | `/api/v1/configs/snmp-v3` |
| List ICMP profiles | GET | List ICMP configuration profiles | `/api/v1/configs/icmp` |
| List WMI profiles | GET | List WMI/CIM over WS-Management profiles | `/api/v1/configs/wmi` |
| List WinRM profiles | GET | List WinRM transport configuration profiles | `/api/v1/configs/winrm` |
| List templates | GET | List monitoring templates | `/api/v1/templates` |
| Get template | GET | Retrieve template details | `/api/v1/templates/{template_id}` |
| Update assignment | POST | Update device-to-profile assignment | `/api/v1/device-assignments` |

**SNMP v2c profile summary response fields:**

```json
{
  "id": "snmp-v2c-dc01",
  "name": "SNMP v2c - DC01",
  "protocol": "snmp-v2c",
  "status": "active",
  "polling_interval": "5m",
  "associated_device_count": 12,
  "last_updated": "2026-10-31T14:00:00Z"
}
```

**SNMP v3 profile summary response fields** (auth/privacy modes shown, values hidden):

```json
{
  "id": "snmp-v3-core",
  "name": "SNMP v3 - Core",
  "protocol": "snmp-v3",
  "status": "active",
  "polling_interval": "5m",
  "auth_mode": "sha",  // mode shown, value hidden
  "privacy_mode": "aes",  // mode shown, value hidden
  "last_updated": "2026-10-31T14:05:00Z"
}
```

**ICMP profile summary response fields:**

```json
{
  "id": "icmp-monitor",
  "name": "ICMP Availability",
  "protocol": "icmp",
  "status": "active",
  "probe_interval": 30,
  "timeout": 3000,
  "retry_count": 3,
  "associated_device_count": 25,
  "last_updated": "2026-10-31T14:10:00Z"
}
```

**WMI/CIM over WS-Management profile summary response fields:**

```json
{
  "id": "wmi-core",
  "name": "WMI - Core Windows",
  "protocol": "wmi",
  "status": "active",
  "polling_interval": "5m",
  "transport_type": "https",
  "win_port": 5986,
  "associated_device_count": 3,
  "last_updated": "2026-10-31T13:45:00Z"
}
```

**WinRM profile summary response fields:**

```json
{
  "id": "winrm-edge",
  "name": "WinRM - Edge Windows",
  "protocol": "winrm",
  "status": "pending",
  "polling_interval": "10m",
  "transport_type": "http",
  "win_port": 5985,
  "associated_device_count": 2,
  "last_updated": "2026-10-31T13:20:00Z"
}
```

**Template response fields:**

```json
{
  "id": "template-cisco-router",
  "name": "Cisco Router Standard",
  "vendor": "Cisco",
  "protocol": "snmp-v2c",
  "polling_interval": "5m",
  "metric_categories": ["cpu", "memory", "interface", "temperature", "process"],
  "supported_capabilities": ["interface-counters", "cpu-utilization", "memory-utilization", "disk-io", "event-log"]
}
```

**Device assignment response fields:**

```json
{
  "device_id": "dev-001",
  "profile_id": "template-cisco-router",
  "monitoring_method": "snmp-v2c",
  "status": "configured",
  "assigned_at": "2026-10-31T14:00:00Z"
}
```

**Credential provisioning:** BLOCKED per A43 governance. No credential API endpoints defined. All credential fields omitted from UI and API responses. Profile configs contain only placeholder references, never real secrets.

**Expected errors:**

- `400`: Invalid profile ID, invalid assignment parameters
- `404`: Profile not found, device not found, assignment not found
- `409`: Contradictory assignment parameters (e.g., assigning same device to incompatible profiles)

**Authorization dependency:** NONE (read-only, governance-blocked from credential implementation)

**Implementation dependencies:** 
- Backend: Profile model, assignment model, credential placeholder references only
- Frontend: MonitoringConfiguration component, profile inventory table

### F. System Health

| Resource | Method | Purpose | Response |
|---|---|---|---|
| Backend API health | GET `/healthz` | Basic health status | `{"status":"ok","service":"api","version":"..."}` |
| API health | GET `/api/v1/health` | API version and status | `{"status":"ok","api_version":"v1","app_version":"..."}` |
| Readiness check | GET `/readyz` | Service readiness | `{"status":"ready","version":"...","checks":{"config":"ok"}}` |
| Collector health | GET `/healthz/collector` | (PROPOSED) Individual collector status | TBD |
| Device monitoring health | GET `/healthz/device/{id}` | (PROPOSED) Per-device monitoring status | TBD |
| Data ingestion health | GET `/healthz/ingestion` | (PROPOSED) Metric ingestion status | TBD |
| Database health | GET `/healthz/db` | (PROPOSED) PostgreSQL status | TBD |

**Critical distinction:** A successful `/api/v1/health` response must NOT imply that network monitoring is operational. These are separate health checks:

- `/healthz` / `/api/v1/health`: API platform health only
- Collector health: Individual poller processes
- Device monitoring health: Per-device monitoring status
- Data ingestion health: Metric flow from collectors to storage
- Database health: PostgreSQL/postgres availability

## 4. Common API Conventions

### 4.1 JSON Response Structures

All responses use JSON with consistent envelope format:

```json
{
  "data": <resource or array>,
  "meta": {
    "total": <int>,
    "page": <int>,
    "page_size": <int>,
    "execution_time_ms": <int>
  },
  "errors": <array of error objects, optional>
}
```

**Pagination metadata:**

- `total`: Total number of items across all pages
- `page`: Current page number (1-indexed)
- `page_size`: Items per page
- `execution_time_ms`: Optional, API response generation time

**Null and unavailable values:**

- `null` for missing data points
- `""` (empty string) for missing text fields (not `"N/A"`)
- `0` for counters/metrics with no values
- Omit null values from JSON output (rather than `{"field": null}`)

**Date/time handling:**

- All timestamps in ISO 8601 format: `YYYY-MM-DDTHH:MM:SSZ`
- All timestamps in UTC timezone
- Frontend displays local timezone conversion with UTC source identification
- Missing timestamps: `null` value, not `"unknown"` or `"N/A"`

**Metric units:**

- `percent` for utilization percentages (cpu, mem)
- `bytes` for traffic volumes (in_bytes, out_bytes)
- `count` for error/discard counters
- No implicit unit conversion (e.g., KB not auto-converted to MB)

**Error response format:**

```json
{
  "error": "ERROR_TYPE",
  "message": "Human-readable error message",
  "path": "/api/v1/devices/dev-001",
  "timestamp": "2026-01-15T14:30:00Z"
}
```

**ERROR_TYPE values:** `VALIDATION_ERROR`, `NOT_FOUND`, `CONFLICT`, `UNAUTHORIZED`, `FORBIDDEN`, `RATE_LIMITED`

### 4.2 Request Validation

- All query parameters and path parameters validated against allowed values
- Body JSON validated against defined schemas
- Missing required parameters: `400` with specific field errors
- Type mismatches: `400` with detailed field information
- Cross-parameter validation: `409` for contradictory parameters

**400 response format:**

```json
{
  "error": "VALIDATION_ERROR",
  "message": "Parameter validation failed",
  "details": {
    "parameter": "reason",
    "parameter2": "reason2"
  },
  "path": "/api/v1/devices",
  "timestamp": "2026-01-15T14:30:00Z"
}
```

**409 response format:**

```json
{
  "error": "CONFLICT",
  "message": "Parameter conflict",
  "details": {
    "parameter1": "reason1",
    "parameter2": "reason2"
  },
  "path": "/api/v1/alerts/alc-001:acknowledge",
  "timestamp": "2026-01-15T14:30:00Z"
}
```

### 4.3 Correlation / Request IDs

- Each request should include a `X-Request-ID` header
- Response should include `X-Request-ID` header
- IDs should be UUID v4 format
- Used for troubleshooting and tracing across frontend/backend boundaries

### 4.3 API Versioning

- Base path: `/api/v1`
- Version in response: `api_version` field
- Version in FastAPI: `settings.api_version = "0.1.0-phase1"`
- No breaking changes without major version bump
- Deprecation timeline: 6-month notice for deprecated fields/endpoints

## 5. Frontend Integration Mapping

### 5.1 DashboardOverview

| Resource | Current Mock Source | Proposed API | Transformation | Loading State | Empty State | Error State |
|---|---|---|---|---|---|---|
| Device totals | `mockDevices.length` (25) | `GET /api/v1/devices` | Map `data[i]` to KPI counts | `fetching` → `data` → `error` | `total=0` message | `error` banner + retry |
| Devices Up/Down | `filter(a=>a.status)` | `GET /api/v1/devices?status=up|down` | Same structure, different source | Same | `total=0` | `error` banner |
| Availability history | 288 samples/device | `GET /api/v1/metrics/query?device_id=...` | Map `data_points[]` to time series | `fetching` → `data` → `error` | `no data` message | `error` banner |
| CPU/mem metrics | Mock random | `GET /api/v1/metrics/query?device_id=...&metric=cpu` | Map `data_points[]` to chart data | `fetching` → `data` → `error` | `no data` | `error` banner |
| Alert severity dist. | `mockAlerts` shared state | `GET /api/v1/alerts?severity=...` | Map `data[]` to severity counts | `fetching` → `data` → `error` | `total=0` | `error` banner |

### 5.2 DeviceInventory

| Resource | Current Mock Source | Proposed API | Transformation | Loading State | Empty State | Error State |
|---|---|---|---|---|---|---|
| Device list | `mockDevices` (25) | `GET /api/v1/devices` with filters | Map `data[i]` to table rows | `fetching` → `data` → `error` | `total=0` message | `error` banner + retry |
| Device filters | Status/device_type/hostname | `GET /api/v1/devices?status=...&device_type=...&hostname=...` | Same params, different source | `fetching` → `applied filters` → `error` | `no devices match` | `error` banner |
| Device deletion | Not in current UI | `DELETE /api/v1/devices/{id}` | N/A (future auth required) | N/A | N/A | N/A |

### 5.3 DeviceDetails

| Resource | Current Mock Source | Proposed API | Transformation | Loading State | Empty State | Error State |
|---|---|---|---|---|---|---|
| Device metadata | `Device` schema fields | `GET /api/v1/devices/{id}` | Map `data` to UI sections | `fetching` → `data` → `error` | `device not found` message | `error` banner + retry |
| Availability history | 24h 5-min samples | `GET /api/v1/metrics/query?device_id=...&metric=uptime` | Map `data_points[]` to chart | `fetching` → `data` → `error` | `no data` message | `error` banner |
| CPU mem time-series | Mock random | `GET /api/v1/metrics/query?device_id=...&metric=cpu|mem` | Map `data_points[]` to chart | `fetching` → `data` → `error` | `no data` message | `error` banner |
| Interface table | 3-5 if from `mockInterfaces` | `GET /api/v1/devices/{id}/interfaces` | Map `data[]` to table rows | `fetching` → `data` → `error` | `no interfaces` message | `error` banner |
| Recent alerts | 2-3 from `mockAlerts` | `GET /api/v1/alerts?device_id=...&limit=3` | Map `data[]` to alert list | `fetching` → `data` → `error` | `no alerts` message | `error` banner |

### 5.3 InterfacesOverview

| Resource | Current Mock Source | Proposed API | Transformation | Loading State | Empty State | Error State |
|---|---|---|---|---|---|---|
| Interface list per device | `mockInterfaces` per device | `GET /api/v1/devices/{id}/interfaces` | Map `data[]` to table rows | `fetching` → `data` → `error` | `no interfaces` message | `error` banner |
| Interface traffic | 288 samples/if | `GET /api/v1/interfaces/{ifIndex}/metrics` | Map `data_points[]` to chart | `fetching` → `data` → `error` | `no data` message | `error` banner |
| Utilization bars | From utilization values | Same structure, different source | `fetching` → `data` → `error` | `no data` message | `error` banner |

### 5.4 AlertInventory

| Resource | Current Mock Source | Proposed API | Transformation | Loading State | Empty State | Error State |
|---|---|---|---|---|---|---|
| Alert list | `mockAlerts` shared state (10) | `GET /api/v1/alerts` with filters | Map `data[]` to table rows | `fetching` → `data` → `error` | `total=0` message | `error` banner + retry |
| Severity filter | `severityFilter` state | `GET /api/v1/alerts?severity=...` | Same severity filter, different source | `fetching` → `applied filter` → `error` | `total=0` | `error` banner |
| Pagination | 10 per page | `GET /api/v1/alerts?page=...&page_size=...` | Same pagination, different source | `fetching` → `page navigation` → `error` | `total=0` | `error` banner |
| Acknowledge/resolve | Stub in shared state | `POST /api/v1/alerts/{id}:acknowledge` / `POST /api/v1/alerts/{id}:resolve` | N/A (future auth + state update) | `fetching` → `api response` → `local state update` | N/A | `error` banner + retry |

### 5.5 AlertDetail

| Resource | Current Mock Source | Proposed API | Transformation | Loading State | Empty State | Error State |
|---|---|---|---|---|---|---|
| Alert detail | `alert` from shared state | `GET /api/v1/alerts/{id}` | Map `data` to UI sections | `fetching` → `data` → `error` | `alert not found` message | `error` banner + retry |
| Event history | `eventHistory` array | `GET /api/v1/alerts/{id}/events` | Map `data[]` to event list | `fetching` → `data` → `error` | `no events` message | `error` banner |
| Acknowledge/resolve | Stub in shared state | `POST /api/v1/alerts/{id}:acknowledge` / `POST /api/v1/alerts/{id}:resolve` | N/A (future auth + state update) | `fetching` → `api response` → `local state update` | N/A | `error` banner + retry |

### 5.6 MonitoringConfiguration

| Resource | Current Mock Source | Proposed API | Transformation | Loading State | Empty State | Error State |
|---|---|---|---|---|---|---|
| Profile inventory | 8 in-memory profiles | `GET /api/v1/configs/*` | Map `data[]` to table rows | `fetching` → `data` → `error` | `no profiles` message | `error` banner |
| Template list | 5 in-memory templates | `GET /api/v1/templates` | Map `data[]` to table rows | `fetching` → `data` → `error` | `no templates` message | `error` banner |
| Device assignments | 25 in-memory assignments | `GET /api/v1/device-assignments` | Map `data[]` to assignment rows | `fetching` → `data` → `error` | `no assignments` message | `error` banner |
| Credential security | Always visible warning | BLOCKED per A43 | N/A (security warning remains) | `security warning visible` | N/A | N/A |

**DEMO/LIVE mode boundary:**

- `demoMode = true`: All API calls fall back to mock data, `DemoDataBadge` visible
- `demoMode = false`: API calls use real endpoints, `LiveDataBadge` or "Connected" banner
- Mode switch: Explicit feature flag, not automatic
- Mixed metrics: Strictly prohibited — each KPI from one source only

## 6. Security and Governance Dependencies

### 5.1 Mandatory Governance Preservation

| Governance Block | Status | API Operations Affected |
|---|---|---|
| A43: UNRESOLVED SECURITY CONCERN | BLOCKED | All credential API operations, SNMP collection, Windows monitoring, credential management API |
| R-PROV-01: OPEN / NOT VERIFIED | BLOCKED | Credential model design, API authentication scheme, tenant isolation strategy |
| T2: UNRESOLVED | BLOCKED | Real device communication (SNMP/ICMP/WMI/WinRM), collector deployment |
| T3: INCONCLUSIVE | BLOCKED | WMI/CIM verification, Windows monitoring credential handling |
| T4: BLOCKED / NOT SPECIFIED | BLOCKED | PostgreSQL/Redis deployment, API contract definitions, database schema |
| N5: NOT SPECIFIED | BLOCKED | Backend credential store design, key management system |
| N6: NOT SPECIFIED | BLOCKED | Collector execution identities, audit logging, secret rotation procedures |
| Migrations 01-11: FROZEN | BLOCKED | Database schema changes, migration to new schema, adding tables/columns |
| Migration 12: UNAUTHORIZED | BLOCKED | API endpoint additions, backend feature development |
| Stage 4: NOT AUTHORIZED | BLOCKED | SNMP collection, real device interaction, monitoring configuration writes |
| Stage 12 A/B startup: NOT AUTHORIZED | BLOCKED | Polling job deployment, scheduler/timer creation, background worker processes |
| All four readiness gates: NOT SATISFIED | BLOCKED | Any integration decision without all gates satisfied |

### 5.2 Frontend Security Implications

- **No credential inputs** anywhere in the frontend. The Monitoring Configuration page must continue to display the security warning: "Credential provisioning is not available in this demo. Secure credential management requires a separately approved backend security design."
- **No authentication implementation** in the frontend. The DashboardLayout and all pages must operate without auth sessions.
- **No tenant isolation** in the current frontend. All devices are shared; org scoping requires backend RLS.
- **Alert assignments** in the current frontend use shared in-memory state. Replacement with persistent backend state must preserve the same UI behavior.
- **DemoDataBadge** must remain visible on all pages until live mode is separately approved and verified.
- **Mock-data mode** must remain available and clearly identified. The UI must not silently replace mock results with empty API results.

### 5.3 Security-Dependent Behavior Marking

All API operations dependent on unresolved governance blocks are marked:

```
BLOCKED / DECISION REQUIRED
```

No source files modified during this review. All governance blockers preserved.

## 6. Proposed Data Contracts (Illustrative Examples)

### A. DeviceListResponse

```json
{
  "data": [
    {
      "id": "dev-001",
      "hostname": "nms-core-01",
      "mgmt_ip": "10.0.1.1",
      "device_type": "switch",
      "status": "active",
      "last_seen_at": "2026-01-15T14:00:00Z",
      "created_at": "2026-01-15T10:00:00Z",
      "updated_at": "2026-01-15T10:00:00Z"
    }
  ],
  "meta": {
    "total": 25,
    "page": 1,
    "page_size": 50,
    "execution_time_ms": 12
  }
}
```

### B. MetricDataPoint

```json
{
  "device_id": "dev-001",
  "metric": "cpu",
  "unit": "percent",
  "data_points": [
    {
      "timestamp": "2026-01-15T10:00:00Z",
      "value": 45.0
    },
    {
      "timestamp": "2026-01-15T10:05:00Z",
      "value": 48.0
    }
  ],
  "missing_data_behavior": "null_for_gaps"
}
```

### C. AlertResponse

```json
{
  "id": "alc-001",
  "device_id": "dev-003",
  "hostname": "nms-core-03",
  "severity": "critical",
  "title": "Device unreachable",
  "description": "nms-core-03 at 10.1.1.3 has not responded to ICMP polls",
  "lifecycle_status": "active",
  "acknowledged": false,
  "acknowledgement_timestamp": null,
  "acknowledgement_operator": null,
  "resolution_timestamp": null,
  "resolution_operator": null,
  "assigned_team": "unassigned",
  "event_history": [
    {
      "type": "creation",
      "timestamp": "2026-10-31T14:20:00Z",
      "details": "Initial detection — no ICMP response from 10.1.1.3"
    }
  ],
  "created_at": "2026-10-31T14:20:00Z",
  "updated_at": "2026-10-31T14:20:00Z"
}
```

### D. Template

```json
{
  "id": "template-cisco-router",
  "name": "Cisco Router Standard",
  "vendor": "Cisco",
  "protocol": "snmp-v2c",
  "polling_interval": "5m",
  "metric_categories": ["cpu", "memory", "interface", "temperature", "process"],
  "supported_capabilities": ["interface-counters", "cpu-utilization", "memory-utilization", "disk-io", "event-log"]
}
```

### E. Assignment

```json
{
  "device_id": "dev-001",
  "profile_id": "template-cisco-router",
  "monitoring_method": "snmp-v2c",
  "status": "configured",
  "assigned_at": "2026-10-31T14:00:00Z"
}
```

**All examples use synthetic data, contain no real credentials, and are marked PROPOSED.**

## 6. Implementation Dependencies

| API Resource | Frontend Consumer | Existing Backend Support | Required Backend Component | Security Dependencies | Database Dependencies | Blocking Decision | Proposed Stage |
|---|---|---|---|---|---|---|---|
| `/api/v1/devices` | DeviceInventory | PARTIALLY (5 devices, no DB) | Scale to 25, wire PostgreSQL | A43, R-PROV-01, T2-T4, N5-N6 | PostgreSQL (not wired) | BLOCKED until A43/R-PROV-01 unblocked | D11 |
| `/api/v1/devices/{id}` | DeviceDetails | PARTIALLY (5 devices, no DB) | Scale + detail endpoint | Same as above | Same | BLOCKED | D11 |
| `/api/v1/metrics/query` | DashboardOverview, DeviceDetails | NOT IMPLEMENTED | Metric data source, TimescaleDB | A43, R-PROV-01, T2-T4 | TimescaleDB (not wired) | BLOCKED | D12 |
| `/api/v1/interfaces` | InterfacesOverview | NOT IMPLEMENTED | Interface model, ifIndex data | A43, T4 | Not wired | BLOCKED | D12 |
| `/api/v1/alerts` | AlertInventory | NOT IMPLEMENTED (D6.2 shared state → persistent) | Alert API, lifecycle endpoints | A43, R-PROV-01, D6.2 transition | Alert persistence (not wired) | BLOCKED | D14 |
| `/api/v1/configs/snmp-v2c` | MonitoringConfiguration | NOT IMPLEMENTED | Profile model, placeholder refs | A43 (credential block) | Not wired | BLOCKED | D15 |
| `/api/v1/templates` | MonitoringConfiguration | NOT IMPLEMENTED | Template model | A43, R-PROV-01 | Not wired | BLOCKED | D15 |

**BLOCKED entries** cannot be implemented without crossing unresolved A43 boundaries. D11-D15 are provisional stages requiring governance authorization.

## 7. Mock-to-Live Transition Requirements

### 7.1 Feature Flag Implementation

```typescript
// frontend/src/App.tsx
const [demoMode, setDemoMode] = useState(true); // default: mock data

// Usage in data fetching
const fetchDevices = async () => {
  if (demoMode) {
    return mockDevices;
  }
  const result = await getDevicesApi();
  return result.data;
};
```

### 7.2 Data Source Abstraction

```typescript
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
```

### 7.3 KPI Source Tracking

Each KPI footer identifies its source:

```typescript
<KpiFooter source="mock" />  // or <KpiFooter source="live" />
```

### 7.4 Transition Steps

1. Add `demoMode` state to React app (default `true`)
2. Extend API client with `demoMode` parameter or automatic detection
3. Implement graceful degradation: API unavailable in LIVE mode → fall back to mock with transient warning
4. Ensure KPI calculations use data from single source (all mock or all live)
5. Update `DemoDataBadge` text/banner for LIVE mode: "Live Monitoring System — Data sourced from backend API"
6. Validate both modes with same test suite
7. Obtain governance checkpoint before enabling LIVE mode

### 7.4 Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Users mistake live data for mock data (or vice versa) | Clear `DemoDataBadge`/`LiveDataBadge` and explicit source identification in KPI footers |
| API latency causes fallback to mock, confusing users | Transient warning only; consistent KPI footer ("Live data" / "Mock data") |
| Mixed mock/live KPI calculations | Strict source tracking: each KPI attributes to exactly one source |
| Feature flag forgotten, leaving system inconsistent | Pre-deployment governance checkpoint; automated tests for both modes |
| Credential data leaked in LIVE mode | A43 enforcement: no credential fields in frontend; backend envelope encryption only |</think>
<tool_call>
<function=bash>
<parameter=command>
cd /home/nmsadmin/projects/nms && git diff --check 2>&1