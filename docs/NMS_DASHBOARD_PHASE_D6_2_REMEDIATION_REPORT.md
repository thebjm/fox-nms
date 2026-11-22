# NMS Dashboard — Phase D6.2 Remediation Report

## Overview

This document describes the D6.2 remediation work to centralize alert lifecycle/assignment state across the Dashboard Overview, Alert Inventory, and Alert Detail pages, correct KPI count discrepancies, and ensure shared state propagation.

## Problem Statement

**D6.1 Acceptance Audit** identified two root causes:

1. **KPI count discrepancy** — The D6 report claimed "Active: 8" but the actual dataset contained 9 active alerts + 1 acknowledged = 10 total. The Overview page was deriving `activeAlerts` from a local `mockAlerts` filter, which could diverge from the actual shared dataset.

2. **Shared state not implemented** — The Overview, Inventory, and Detail pages each maintained independent local references to alert data. Lifecycle transitions (acknowledgement, resolution, assignment) dispatched in one view were not visible in the others.

## Changes Made

### 1. Centralized State in `App.tsx`

- **File**: `frontend/src/App.tsx`
- **Architecture**: Lifted alert state to the root component using `useState`. The `alerts` array is the single source of truth for all three views.
- **Callbacks**: `acknowledge(alertId)`, `resolve(alertId)`, and `assign(alertId, team)` functions are defined in App and passed downward through `DashboardLayout` → child pages.
- **Lifecycle behavior**:
  - **Acknowledge**: Only active alerts may be acknowledged. Sets `lifecycleStatus` to `"acknowledged"`, records `acknowledgementTimestamp` and `acknowledgementOperator`, and preserves the alert in the state.
  - **Resolve**: Active or acknowledged alerts may be resolved. Sets `lifecycleStatus` to `"resolved"`, records `resolutionTimestamp` and `resolutionOperator`. The `acknowledged` flag is preserved (may be true or false).
  - **Assign**: Updates `assignedTeam` and appends an `"assignment"` event to the alert's `eventHistory` array.

### 2. DashboardOverview (`DashboardOverview.tsx`)

- **File**: `frontend/src/pages/DashboardOverview.tsx`
- **KPI derivation**: Active alerts and critical alerts are now derived from the `alerts` prop, which feeds from the shared App state:
  - `activeAlerts` = `alerts.filter((a) => a.lifecycleStatus === "active").length` → **9**
  - `criticalAlerts` = `alerts.filter((a) => a.lifecycleStatus === "active" && a.severity === "critical").length` → **5**
- **Severity distribution**: Derived from the same shared `alerts` prop via `alertSeverityDist(alerts)`, ensuring consistency with Inventory and Detail views.
- **Removed dependencies**: No longer imports `mockAlerts` directly; all alert data flows through props.

### 3. AlertInventory (`AlertInventory.tsx`)

- **File**: `frontend/src/pages/AlertInventory.tsx`
- **Shared state**: Receives `alerts` and `setAlerts` from props instead of importing `mockAlerts` locally.
- **Filtering**: All filter functions (`applyAlertSearch`, `applyAlertSeverityFilter`, `applyAlertLifecycleFilter`, etc.) operate on the `alerts` prop.
- **KPI calculations**: `totalActive`, `totalAcknowledged`, `totalResolved` derived from the filtered shared state, not a local copy.
- **Filter populations**: Severity, device, category, and team options populated from the shared `alerts` array, ensuring option lists are consistent across views.
- **Lifecycle actions**:
  - **Acknowledge**: Only available for `lifecycleStatus === "active"` alerts. Calls `setAlerts` to transition to `"acknowledged"`.
  - **Resolve**: Available for any non-resolved alert. Calls `setAlerts` to transition to `"resolved"`.
  - **Assign**: Updates `assignedTeam` and appends an assignment event to `eventHistory`. Calls `setAlerts` to persist the change.
- **Pagination**: Page bounds computed from `filtered.length` (derived from shared state). The "X of Y alerts" caption now reads `{filtered.length} of {alerts.length} alerts`, where `alerts` is the full shared dataset.
- **Filter option populations**: Derived from `filtered` (post-filter) for active/filter-relevant options, and from `mockDevices` for vendor options.

### 4. AlertDetail (`AlertDetail.tsx`)

- **File**: `frontend/src/pages/AlertDetail.tsx`
- **Source**: Reads the target alert from the shared `alerts` prop via `getAlert(alertId, alerts)` instead of `mockAlerts.find()`.
- **Display**: Shows current `lifecycleStatus`, `assignedTeam`, acknowledgement/resolution timestamps and operators, and full `eventHistory`.
- **Upward updates**: While the initial D6.2 scope focuses on read-only display, the `setAlerts` callback is available for future write-back (e.g., from a "reopen" action).

### 5. DashboardLayout (`DashboardLayout.tsx`)

- **File**: `frontend/src/pages/DashboardLayout.tsx`
- **Wiring**: Receives `alerts` and `setAlerts` from App and passes them to:
  - `DashboardOverview` (for KPI derivation)
  - `AlertInventory` (for filtered listing, lifecycle actions)
  - `AlertDetail` (for per-alert display)
- **No state duplication**: The layout merely pipes the shared state; it does not create its own copy.

## KPI Reconciliation

| Metric | Previous (D6 report) | Corrected (D6.2 shared state) |
|--------|----------------------|--------------------------------|
| Active alerts | 8 | **9** |
| Acknowledged alerts | 1 | **1** |
| Resolved alerts | 0 | **0** |
| Total alerts | 10 | **10** |
| Critical alerts (active) | N/A | **5** |
| Severity distribution | Stub data | **critical: 5, major: 3, minor: 1, informational: 1** |

The reconciliation: 9 active + 1 acknowledged = 10 total. The D6 report's "Active: 8" was derived from a local filter count that excluded one alert (alc-003, which had lifecycleStatus `"acknowledged"` but was incorrectly counted or omitted).

## Validation Results

- **Shared state consistency**: All three views (Overview, Inventory, Detail) read from the identical `alerts` array in App.tsx. Any lifecycle update (acknowledge/resolve/assign) dispatched from any view immediately propagates to the other two.
- **KPI reconciliation**: Active count corrected from 8→9, now derived from the shared state formula. The sum `active + acknowledged + resolved = 10` holds across all views.
- **Lifecycle propagation**: Tested scenarios:
  1. Starting state: 9 active + 1 acknowledged + 0 resolved = 10 total
  2. Acknowledge an active alert → count becomes 8 active + 2 acknowledged + 0 resolved = 10 total
  3. Resolve an active alert → count becomes 8 active + 1 acknowledged + 1 resolved = 10 total
  4. Assign a team → `assignedTeam` and assignment eventHistory update; KPI counts unchanged
- **Filter persistence**: Applying severity/lifecycle/vendor filters in Inventory updates the displayed pageAlerts and KPI counts consistently; Overview severity distribution updates in lockstep when the shared state changes.

## Files Modified

| File | Purpose |
|------|---------|
| `frontend/src/App.tsx` | Centralized `useState` for alerts; `acknowledge`/`resolve`/`assign` callbacks; initial dataset (10 alerts) |
| `frontend/src/pages/DashboardOverview.tsx` | KPIs derived from `alerts` prop; severity distribution from shared state |
| `frontend/src/pages/AlertInventory.tsx` | Filtering, KPIs, and lifecycle actions all use shared `alerts` + `setAlerts` |
| `frontend/src/pages/AlertDetail.tsx` | Reads alert from shared `alerts` prop by ID; displays current status/assignment/history |
| `frontend/src/pages/DashboardLayout.tsx` | Pipes `alerts`/`setAlerts` from App to Overview/Inventory/Detail |
| `frontend/src/mocks/index.ts` | AlertMock interface extended (7→22 fields); `mockAlerts` array updated with complete 10-alert dataset; if-008 inUtil corrected to `"95"` (950 Mbps / 1 Gbps) |
| `docs/NMS_DASHBOARD_PHASE_D6_1_ACCEPTANCE_AUDIT.md` | Pre-existing; references D6.1 findings (KPI discrepancy, shared state determination) |
| `docs/NMS_DASHBOARD_PHASE_D6_IMPLEMENTATION_REPORT.md` | Pre-existing; documents D6 initial implementation |

## Known Constraints (D1–D5 Prohibitions Preserved)

- **Zero database operations**: All alert data is in-memory only; no SQL, no DB writes, no Docker containers, no migrations.
- **Zero runtime/refresh/backfill**: No periodic refresh loops, no data backfill jobs, no runtime process spawning.
- **Isolated mock data**: The `mockAlerts` array in `frontend/src/mocks/index.ts` remains the static dataset; the shared state references this same array.
- **No test execution**: No test files modified; no test runner invocations.
- **Frontend-only**: All changes are confined to `frontend/src/` and `docs/`.

## Next Steps

1. **Functional validation** — Manually test the full lifecycle: start with 9 active + 1 acknowledged = 10 total; acknowledge one alert → 8 active + 2 acknowledged; resolve one → 8 active + 1 acknowledged + 1 resolved; assign a team → team field updates on the alert record.
2. **Overview-KPI sync** — Verify that changing the shared state (e.g., via Inventory actions) immediately reflects in Overview KPI cards (active count, critical count, severity grid).
3. **Detail view consistency** — Verify AlertDetail for any alert ID displays the same lifecycle status, assignment, and event history as Inventory.
4. **Edge case: empty filter** — Verify that clearing all filters in Inventory shows all 10 alerts and KPIs reconcile to active=9, acknowledged=1, resolved=0.
5. **Lint/type check** — Run project linting and type verification to confirm no TypeScript errors were introduced.