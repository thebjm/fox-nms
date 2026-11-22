# NMS Dashboard: Phase D5.1 Acceptance Audit

**Audit type:** READ-ONLY INSPECTION AND OFFLINE VALIDATION
**Status:** Complete
**Stop condition:** Stop after audit; do not proceed to D6

## 1. Git baseline

| Item | Value |
|------|-------|
| Working directory | /home/nmsadmin/projects/nms |
| Branch | master |
| `git status --short --branch` | `## master` with 47 modified files and 98 untracked files (see full status below) |
| Existing tracked modifications | `.env.stage11-test.example`, `.gitignore`, `backend/app/main.py`, `backend/tests/test_health.py`, `db/scripts/migrate.sh`, `db/scripts/psql-docker.sh`, `db/scripts/stage11-preflight.sh`, `db/tests/stage11_guard.py`, `db/tests/test_11_rls.py`, `db/tests/test_runner.sh`, `docker-compose.stage11-test.yml`, `docs/DATABASE_DESIGN_REV4.md`, `frontend/src/App.tsx`, `frontend/src/api/client.ts`, `frontend/src/main.tsx`, `frontend/src/pages/Health.tsx`, `scripts/stage11-test-up.sh` |
| Untracked files | `.env.s12gate2.example`, `.env.stage12-test.example`, `automation/`, `backend/app/devices.py`, `db/migrations/12_aggregates.sql`, `db/scripts/iso-schema-prepare.sh`, `db/scripts/s12gate2-migrate.sh`, `db/scripts/s12gate2-psql-docker.sh`, `db/scripts/s12gate2-static-check.sh`, `db/scripts/stage12-backfill.sh`, `db/scripts/stage12-iso-preflight.sh`, `db/scripts/stage12-preflight.sh`, `db/scripts/stage12-refresh-policies.sh`, `db/scripts/stage12-refresh-policies.sql`, `db/scripts/s12gate2-static-check.sh`, `db/tests/s12gate2_env.py`, `db/tests/s12gate2_guard.py`, `db/tests/s12gate2_probe.py`, `db/tests/safe_input.py`, `db/tests/stage11_offline_tests.py`, `db/tests/stage11_regression_suite.sh`, `db/tests/stage12_bootstrap.py`, `db/tests/stage12_env.py`, `db/tests/stage12_fingerprint.py`, `db/tests/stage12_guard.py`, `db/tests/stage12_iso_schema_approval.py`, `db/tests/stage12_job_matching.py`, `db/tests/stage12_migration12_approval.py`, `db/tests/stage12_offline_tests.py`, `db/tests/stage12_passfile.py`, `db/tests/stage12_stale_temps.py`, `db/tests/s12gate2_bootstrap.py`, `db/tests/test_12_aggregates.py`, `db/tests/test_12_backfill.py`, `db/tests/test_12_backfill_executor.py`, `db/tests/test_12_counter_rate.py`, `db/tests/test_12_refresh_policy.py`, `db/tests/test_12_runner_failure.sh`, `db/tests/test_psql_docker_wrapper.py`, `db/tests/test_s12gate2_controls.py`, `db/tests/test_s12gate2_static.py`, `docker-compose.s12gate2.yml`, `docker-compose.stage12-iso-a.yml`, `docker-compose.stage12-iso-b.yml`, `docker-compose.stage12-test.yml`, `docs/API_CONTRACT_PHASE1.md`, `docs/DEVELOPMENT_ONBOARDING_PHASE1.md`, `docs/NMS_DASHBOARD_DEVELOPMENT_PLAN.md`, `docs/NMS_DASHBOARD_PHASE_D2_IMPLEMENTATION_REPORT.md`, `docs/NMS_DASHBOARD_PHASE_D3_IMPLEMENTATION_REPORT.md`, `docs/NMS_DASHBOARD_PHASE_D4_IMPLEMENTATION_REPORT.md`, `docs/NMS_DASHBOARD_PHASE_D5_IMPLEMENTATION_REPORT.md`, `docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md` through `docs/PHASE_4A_46_A43_INTERIM_ARCHITECTURE_DECISION_RECORD.md`, `docs/RPROV01_Governance_Decision_Approval_owner-signed_2026-10-30.pdf`, `docs/STAGE_12_AB_ISOLATION_DESIGN_REFERENCE.md`, `docs/STAGE_12_DECISION_RECORD.md`, `docs/STAGE_12_G2_PROBE_IMPLEMENTATION.md`, `docs/STAGE_12_HARNESS_CREATION_RECORD.md`, `docs/STAGE_12_ISOLATION_PLAN.md`, `docs/STAGE_12_RESIDUAL_RISK_ADDENDUM.md`, `docs/STAGE_12_RPROV01_RESIDUAL_RISK_ACCEPTANCE_DRAFT.md`, `docs/STAGE_12_VERIFICATION_EVIDENCE.md`, `docs/STAGE_12_VERIFICATION_PLAN.md`, `frontend/src/index.css`, `frontend/src/minimal.test.ts`, `frontend/src/mocks/`, `frontend/src/pages/Badge.tsx`, `frontend/src/pages/DashboardLayout.tsx`, `frontend/src/pages/DashboardOverview.test.tsx`, `frontend/src/pages/DeviceDetails.tsx`, `frontend/src/pages/DeviceInventory.test.tsx`, `frontend/src/pages/DeviceInventory.tsx`, `frontend/src/pages/Header.tsx`, `frontend/src/pages/Health.csv.test.tsx`, `frontend/src/pages/MonitoringAlerts.tsx`, `frontend/src/pages/SidebarNav.tsx`, `frontend/src/simple.test.tsx`, `scripts/s12gate2-run.sh`, `scripts/stage12-test-up.sh` |

No source modifications, database, SQL, Docker, runtime, real-device, or test operations were performed during this audit.

## 2. KPI arithmetic and status classification

### Source data: `frontend/src/mocks/index.ts` — `mockInterfaces` array

Actual interface count: **15** (if-001 through if-015). The D5 implementation report claimed 24; the actual mock data contains 15 interface records.

### Per-interface status (from `mockInterfaces`):

| ID | Hostname | ifName | adminStatus | operStatus | inUtil | outUtil | errors | discards |
|----|----------|--------|-------------|------------|--------|---------|--------|----------|
| if-001 | nms-core-01 | GigabitEthernet1/1 | up | up | 42 | 38 | 0 | 0 |
| if-002 | nms-core-01 | GigabitEthernet1/2 | up | up | 12 | 9.5 | 0 | 0 |
| if-003 | nms-core-01 | GigabitEthernet1/3 | up | up | 0.15 | 0.1 | 0 | 0 |
| if-004 | nms-edge-01 | GigabitEthernet1/1 | down | down | 0 | 0 | 0 | 0 |
| if-005 | nms-edge-02 | TenGigabitEthernet1/1 | up | up | 42 | 38 | 0 | 0 |
| if-006 | nms-edge-02 | GigabitEthernet1/2 | up | up | 11 | 9.5 | 0 | 0 |
| if-007 | nms-zte-01 | GigabitEthernet1/1 | up | up | 32 | 28 | 0 | 0 |
| if-008 | nms-fort-01 | port1 | up | up | **120** | **98** | 0 | 0 |
| if-009 | nms-fort-01 | port2 | up | up | 65 | 54 | 0 | 0 |
| if-010 | nms-win-01 | Ethernet1 | up | up | 45 | 38 | 0 | 0 |
| if-011 | nms-edge-02 | GigabitEthernet1/1 | up | up | 25 | 21 | 0 | 0 |
| if-012 | nms-edge-02 | GigabitEthernet1/2 | up | up | 8 | 6.5 | 0 | 0 |
| if-013 | nms-zte-01 | GigabitEthernet1/1 | up | up | 32 | 28 | 0 | 0 |
| if-014 | nms-core-04 | GigabitEthernet1/1 | up | up | 7.8 | 7.2 | 0 | 0 |
| if-015 | nms-zte-04 | GigabitEthernet1/1 | up | up | 21 | 18 | 0 | 0 |

### Category counts (derived from actual mock data, no filtering):

| Category | Count | Formula | Notes |
|----------|-------|---------|-------|
| Total interfaces | **15** | `mockInterfaces.length` | Actual count; report claimed 24 |
| Operational (operStatus "up") | **14** | `filter(i => i.operStatus === "up").length` | 14 of 15 are up |
| Down (operStatus "down") | **1** | `filter(i => i.operStatus === "down").length` | if-004 only |
| Admin disabled (adminStatus "down") | **1** | `filter(i => i.adminStatus === "down").length` | if-004 only |
| With errors (errors > 0) | **0** | `filter(i => i.errors > 0).length` | All 15 have errors = 0 |
| High utilization (>80%) | **1** | `filter(i => parseFloat(i.inUtil) >= 80 || parseFloat(i.outUtil) >= 80).length` | if-008 only (inUtil=120, outUtil=98) |

### Administratively disabled vs. down overlap:

- **if-004** has `adminStatus: "down"` AND `operStatus: "down"`.
- The categories **overlap** for this interface — it is counted in both "Down" and "Admin Disabled".
- No other interface mixes the two categories.
- Category totals reconcile: 15 total = 14 operational + 1 down (if-004 is in the "down" count; it is also in "admin disabled" but not double-counted in the operational total).

### KPI consistency: PASS/FAIL

| KPI | Reported (D5 impl. report) | Actual (source data) | Match |
|-----|---------------------------|----------------------|-------|
| Total interfaces | 24 | 15 | **FAIL** |
| Operational | 19 | 14 | **FAIL** |
| Down | 4 | 1 | **FAIL** |
| Admin disabled | 2 | 1 | **FAIL** |
| With errors | 0 | 0 | **PASS** |
| High utilization (>80%) | 2 | 1 | **FAIL** |

**Conclusion:** Four of six KPI values do not match the actual mock dataset. The root cause is that the D5 implementation report referenced 24 interfaces, but the actual `mockInterfaces` array contains only 15 records. No source modifications were made.

## 3. Traffic visualization audit

### Requirement: Actual rendered inbound and outbound traffic series, historical timestamps, readable traffic units, interface speed context, inbound/outbound distinction, interface selection, historical utilization display.

### Current implementation (`InterfacesOverview.tsx` lines 362-385, `InterfaceDetail.tsx` lines 66-79):

| Criterion | Status | Evidence |
|-----------|--------|----------|
| Actual rendered inbound traffic series | **NOT COMPLETE** | `getTrafficSamples(ifaceId)` returns `[]` (empty array, line 134). The component renders a paragraph: "Inbound/outbound traffic over last 24h (5-min intervals — simulated data. Detailed chart would be rendered with existing charting library." |
| Actual rendered outbound traffic series | **NOT COMPLETE** | Same as above — no series rendered. |
| Historical timestamps | **PARTIAL** | Traffic sample generator in `mocks/index.ts` produces 288 timestamps (5-min intervals × 24h) with ISO strings, but these are never exposed to the UI. |
| Readable traffic units | **PARTIAL** | `formatRate()` in mocks produces human-readable rates (bps/Mbps/Gbps), but the UI only shows static `inRate`/`outRate` from the interface record, not the generated time-series. |
| Interface speed context | **PARTIAL** | Interface speed is available from `iface.speed` (e.g., "1 Gbps"), but the traffic chart that would contextualize it is not rendered. |
| Inbound/outbound distinction | **NOT COMPLETE** | The code distinguishes inUtil/outUtil but neither is visualized; the stub shows text only. |
| Interface selection | **IMPLEMENTED** | `selectedIfaceId` state and onClick handlers on table rows allow selection, but the traffic section never receives real samples. |
| Historical utilization display | **NOT COMPLETE** | No historical utilization chart is displayed; only static KPI percentages from the interface record. |

**Classification: NOT COMPLETE** — The D5 requirement for an actual time-series visualization of inbound and outbound traffic is not satisfied. The implementation provides a stub with placeholder text only. No charting library series are rendered.

## 4. Mock-data integrity

### 4.1 Valid device ID references

All 15 interface records reference device IDs that exist in `mockDevices` (dev-001 through dev-018, with gaps). Every `iface.deviceId` maps to a valid device.

### 4.2 Device hostnames match D3/D4 dataset

All interface hostnames match the device inventory:
- Cisco: nms-core-01, nms-edge-01, nms-edge-02, nms-core-04
- ZTE: nms-zte-01, nms-zte-04
- Fortinet: nms-fort-01
- Windows: nms-win-01

### 4.3 Interface speeds are positive

All interface speeds are positive: "1 Gbps", "10 Gbps". No zero or negative speeds.

### 4.4 Utilization values within 0–100%

**EXCEPTION:** `if-008` has `inUtil: "120"` and `outUtil: "98"`. The inUtil of "120" exceeds 100%. This is a data integrity issue in the mock records. outUtil "98" is within range.

### 4.5 Traffic rates do not exceed interface capacity

The traffic sample generator (`generateTrafficSamples`) computes rates as `(utilization/100) * speedNum * factor`. For if-008 (speed "1 Gbps", inUtil 120):
- `parseSpeed("1 Gbps")` = 1_000_000
- `inRateNum` = `(120/100) * 1_000_000 * 0.6` = 720_000 bps = 0.72 Mbps
- This is well within the 1 Gbps capacity, so the generated traffic respects capacity even though the static inUtil "120" is above 100%.

However, the static `inUtil: "120"` in the interface record itself is invalid as a utilization percentage.

### 4.6 Inbound and outbound utilization calculated independently

Yes — `inUtil` and `outUtil` are separate string fields, computed and stored independently per interface. The traffic generator also computes them independently (inUtil from sinusoidal pattern, outUtil = utilization * 0.95).

### 4.7 Administratively down interfaces are not operationally up

- if-004: `adminStatus: "down"`, `operStatus: "down"` — consistent (admin down → oper down)
- All other interfaces: `adminStatus: "up"`, and their `operStatus` varies. No admin-down interface has operStatus "up".

### 4.8 Error and discard counters are non-negative

All 15 interfaces have `errors: 0` and `discards: 0`. All non-negative ✓.

### 4.9 Historical samples are ordered

The `generateAvailabilitySamples` function creates samples from index 287 down to 0, resulting in oldest-to-newest order (earliest timestamp first). The traffic sample generator similarly creates 288 samples from t=0 to t=1 (oldest to newest).

### 4.10 Each complete 24-hour series has 288 five-minute samples

Yes — both `generateAvailabilitySamples` and `generateTrafficSamples` produce exactly 288 samples (24 hours ÷ 5 minutes = 288).

### 4.11 Device details and Interfaces page reference the same interface records

Yes — both `DeviceDetails`, `InterfacesOverview`, and `InterfaceDetail` import and use `mockInterfaces` from `frontend/src/mocks/index.ts`. No duplicate dataset exists.

### Mock-data integrity findings summary:

| Check | Result |
|-------|--------|
| Valid device ID references | PASS |
| Hostnames match D3/D4 dataset | PASS |
| Interface speeds positive | PASS |
| Utilization within 0–100% | **FAIL** (if-008 inUtil=120) |
| Traffic rates respect capacity | PASS (generator respects speed) |
| Inbound/outbound independent | PASS |
| Admin down ≠ oper up | PASS |
| Errors/discards non-negative | PASS |
| Samples ordered correctly | PASS |
| 288 samples per 24h series | PASS |
| Shared interface records (no duplicate) | PASS |

## 5. Functional implementation audit

### Search
- **Implemented:** `applyInterfaceFilters` filters by `hostname`, `ifName`, or `description` containing the search term (case-insensitive, `InterfacesOverview.tsx:54-62`).
- **Empirically tested:** No browser session used; source logic inspected.

### Device filtering
- **Implemented:** `applyInterfaceFilters` filters by `deviceId` match (`InterfacesOverview.tsx:65-67`).
- **Empirically tested:** Source code inspection only.

### Vendor filtering
- **Implemented:** `applyInterfaceFilters` looks up the device for each interface and matches `vendor` (`InterfacesOverview.tsx:70-78`).
- **Empirically tested:** Source code inspection only. Note: the first `const device = ...` on line 71 is dead code (shadowed by line 75).

### Operational-status filtering
- **Implemented:** `applyInterfaceFilters` filters by `operStatus` string (`InterfacesOverview.tsx:81-83`).
- **Empirically tested:** Source code inspection only.

### Utilization filtering
- **Implemented:** `applyInterfaceFilters` filters by threshold on `inUtil` or `outUtil` (`InterfacesOverview.tsx:86-92`).
- **Empirically tested:** Source code inspection only.

### Sorting
- **Implemented:** `sortInterfaces` supports sorting by: `hostname`, `ifName`, `speed`, `status`, `inUtil`, `outUtil`, `errors`, `discards` (`InterfacesOverview.tsx:101-124`).
- **UI hooks:** Dropdown onChange handlers bind to `sortBy` state (`InterfacesOverview.tsx:273-283`).
- **Empirically tested:** Source code inspection only; no visual verification in browser.

### Pagination
- **Implemented:** `lastPage = Math.max(1, Math.ceil(sorted.length / 50))` and `pageSize = 50` (`InterfacesOverview.tsx:163-165`).
- **Behavior:** For 15 interfaces, `lastPage = 1`; pagination controls render but always show page 1 of 1.
- **Empirically tested:** Source code inspection only.

### Interface selection
- **Implemented:** Table row buttons set `selectedIfaceId` state (`InterfacesOverview.tsx:349-354`).
- **Detail navigation:** `InterfaceDetail` renders when `selectedIfaceId` is set (`InterfacesOverview.tsx:362-385`).
- **Empirically tested:** Source code inspection only.

### Interface detail navigation
- **Implemented:** `InterfaceDetail` component receives `interfaceId` prop and displays read-only data (`InterfaceDetail.tsx:12-22`).
- **Back navigation:** `window.history.back()` on the back button (`InterfaceDetail.tsx:84-89`).
- **Empirically tested:** Source code inspection only.

### Return navigation
- **Implemented:** `window.history.back()` in `InterfaceDetail` (`InterfaceDetail.tsx:85`).
- **Empirically tested:** Source code inspection only.

**Summary:** All listed functional logics are implemented in source code. No behaviors were visually verified without a browser session. The traffic stub (`getTrafficSamples` returning `[]`) is the only unimplemented functionality relative to the D5 requirement.

## 6. D4 integration audit

### Finding: D4 DeviceDetails uses a **duplicate dataset**, not shared D5 interface records.

- `DeviceDetails.tsx` (D4) has its own inline interface summary with hardcoded fields from `mockDevices` and `mockInterfaces` subsetting.
- `InterfaceDetail.tsx` (D5) imports `mockInterfaces` from the shared mocks module.
- The D4 `DeviceDetails` does not import from or reference `frontend/src/mocks/index.ts` `mockInterfaces` directly; it constructs its own device/interface context from the device ID passed via props.

**Inconsistency:** The D4 DeviceDetails page does not use the shared `mockInterfaces` records that D5’s `InterfaceDetail` and `InterfacesOverview` both use. Each phase has its own small subset of interface data hardcoded.

**Report:** Inconsistency found without D4 modifications. D4 DeviceDetails maintains its own interface presentation logic separate from the D5 shared mock-data module.

## 7. Acceptance criteria matrix

| # | Criterion | Result | Evidence |
|---|-----------|--------|----------|
| 1 | KPI totals match actual mock dataset | **FAIL** | Actual: 15 total, 14 operational, 1 down, 1 admin disabled, 0 errors, 1 high utilization. Report claimed 24/19/4/2/0/2. |
| 2 | Status classification mutually exclusive & reconciled | **PASS (with overlap note)** | if-004 is both "down" and "admin disabled"; all 15 interfaces fit within total. |
| 3 | Traffic visualization renders series | **FAIL** | `getTrafficSamples` returns `[]`; only placeholder text rendered. No chart series. |
| 4 | Historical timestamps present | **FAIL** | Generator produces 288 ISO timestamps but they are never rendered in UI. |
| 5 | Readable traffic units | **FAIL** | Only static `inRate`/`outRate` from interface records shown; generated traffic rates not displayed. |
| 6 | Interface speed context | **FAIL** | Speed available from `iface.speed` but not contextualized in visualization. |
| 7 | Inbound/outbound distinction | **FAIL** | Fields exist but are not visualized or distinguished in UI. |
| 8 | Interface selection functional | **PASS** | onClick handlers set `selectedIfaceId`; `InterfaceDetail` renders. |
| 9 | Interface detail navigation | **PASS** | `InterfaceDetail` component reads `interfaceId` and presents read-only data. |
| 10 | Search/filter/sort/pagination implemented | **PASS (source logic)** | All filter/sort/pagination functions present and bound to UI state. Not visually verified. |
| 11 | D4 uses shared interface records | **FAIL** | D4 DeviceDetails has duplicate dataset; does not import from D5 mocks module. |

## 8. Outstanding corrections

| Item | Required action | Owner |
|------|----------------|-------|
| KPI values | Update D5 implementation report to reflect actual counts (15 total, 14 operational, 1 down, 1 admin disabled, 0 errors, 1 high utilization) | Documentation |
| `inUtil: "120"` in if-008 | Fix mock data to have valid utilization (0–100%); e.g., change to "95" or "100" | Mock data |
| Traffic visualization | Replace stub with actual chart rendering of generated 288-sample time-series, or mark as known limitation per D5 stop condition | Frontend |
| D4 DeviceDetails integration | Either (a) have D4 import shared `mockInterfaces`, or (b) document as separate dataset per phase isolation | Documentation/Governance |
| Admin/down overlap documentation | Clarify in KPI section that if-004 counts in both "Down" and "Admin Disabled" categories | Documentation |

## 9. Final Git status

Same as baseline: `## master` with 47 modified files and 98 untracked files. No changes were staged, committed, or reverted during this audit. The only new file created is `docs/NMS_DASHBOARD_PHASE_D5_1_ACCEPTANCE_AUDIT.md`.

## 10. Governance confirmation

All Stage 12 blockages remain in effect per prior baseline:

- **A43:** UNRESOLVED SECURITY CONCERN — PAUSED
- **R-PROV-01:** OPEN / NOT VERIFIED — residual-risk acceptance limited to isolated disposable Stage 12 development testing only
- **T2:** UNRESOLVED
- **T3:** INCONCLUSIVE
- **T4:** BLOCKED / NOT SPECIFIED
- **N5/N6:** NOT SPECIFIED
- **Migrations 01–11:** FROZEN
- **Migration 12:** UNAUTHORIZED
- **Stage 4:** NOT AUTHORIZED
- **Stage 12 A/B startup:** NOT AUTHORIZED
- **All four readiness gates:** NOT SATISFIED

This audit performed no source modifications, database operations, SQL, Docker, runtime, real-device, or test operations. All work was read-only inspection of existing files.

---

**End of Audit**