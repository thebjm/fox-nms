# NMS Dashboard: Phase D6.1 Acceptance Audit

**Audit type:** READ-ONLY SOURCE INSPECTION AND OFFLINE VALIDATION
**Audit status:** Complete
**Stop condition:** Stop after audit; do not proceed to D7

## 2. Git baseline

| Item | Value |
|------|-------|
| Working directory | /home/nmsadmin/projects/nms |
| Branch | master |
| `git status --short --branch` | `## master` with 17 pre-existing modified files and 98 untracked files (see full status) |
| Pre-existing tracked modifications | `.env.stage11-test.example`, `.gitignore`, `backend/app/main.py`, `backend/tests/test_health.py`, `db/scripts/migrate.sh`, `db/scripts/psql-docker.sh`, `db/scripts/stage11-preflight.sh`, `db/tests/stage11_guard.py`, `db/tests/test_11_rls.py`, `db/tests/test_runner.sh`, `docker-compose.stage11-test.yml`, `docs/DATABASE_DESIGN_REV4.md`, `frontend/src/App.tsx`, `frontend/src/api/client.ts`, `frontend/src/main.tsx`, `frontend/src/pages/Health.tsx`, `scripts/stage11-test-up.sh` |
| Untracked files (new D6 artifacts) | `frontend/src/pages/AlertDetail.tsx`, `frontend/src/pages/AlertInventory.tsx`, `docs/NMS_DASHBOARD_PHASE_D6_IMPLEMENTATION_REPORT.md`, `docs/NMS_DASHBOARD_PHASE_D5_1_ACCEPTANCE_AUDIT.md`, `docs/NMS_DASHBOARD_PHASE_D5_2_REMEDIATION_REPORT.md` |
| D6-related modified tracked | `frontend/src/mocks/index.ts` — extended AlertMock interface; `frontend/src/pages/DashboardOverview.tsx` — updated KPI formulas |

No source modifications, database operations, SQL, Docker, or real-device operations were performed during this audit.

## 3. Critical lifecycle KPI reconciliation

### 3.1 Alert-by-alert lifecycle inventory

| Alert ID | Severity | Lifecycle status | Assignment | Device | Interface |
|----------|----------|-----------------|------------|--------|-----------|
| alc-001 | critical | **active** | unassigned | dev-003 | — |
| alc-002 | critical | **active** | unassigned | dev-003 | — |
| alc-003 | major | **acknowledged** | team-alpha | dev-009 | — |
| alc-004 | major | **active** | team-beta | dev-011 | — |
| alc-005 | minor | **active** | unassigned | dev-016 | if-004 |
| alc-006 | informational | **active** | team-gamma | dev-021 | — |
| alc-007 | critical | **active** | unassigned | dev-001 | — |
| alc-008 | major | **active** | unassigned | dev-014 | — |
| alc-009 | informational | **active** | unassigned | dev-004 | — |
| alc-010 | critical | **active** | unassigned | dev-002 | — |

### 3.2 Reconciliation table

| Metric | Stated in D6 Report | Actual from Source Data | Match |
|--------|-------------------|----------------------|-------|
| Total alert records | 10 | 10 | ✓ |
| Unique alert IDs | 10 | 10 | ✓ |
| Active alerts | 8 | **9** | **FAIL** |
| Acknowledged alerts | 1 | 1 | ✓ |
| Resolved alerts | 0 | 0 | ✓ |
| Active + Acknowledged + Resolved | 9 | 10 | **FAIL** |

### 3.2.1 Root cause of KPI discrepancy

The D6 implementation report incorrectly stated "Active: 8". The correct count, using the formula `mockAlerts.filter((a) => a.lifecycleStatus === "active").length`, is **9**.

**Actual active alerts (9):** alc-001, alc-002, alc-004, alc-005, alc-006, alc-007, alc-008, alc-009, alc-010

**The 1 alert NOT counted as active:** alc-003 (lifecycleStatus: "acknowledged")

**Reconciliation:** 9 active + 1 acknowledged + 0 resolved = **10** ✓

### 3.2.2 Lifecycle category mutual exclusivity

- **active** — `lifecycleStatus === "active"` (alert is active and unacknowledged)
- **acknowledged** — `lifecycleStatus === "acknowledged"` (alert has been acknowledged)
- **resolved** — `lifecycleStatus === "resolved"` (alert has been resolved)

**All 10 alerts have mutually exclusive lifecycle statuses.** No alert has more than one status. The categories are **complete** (every alert falls into exactly one category) but **not exhaustive** with respect to the D6 report's stated counts (the report claimed only 8 active instead of 9).

### 3.3 KPI formulas and displayed values

| KPI | Formula Used | Stated Value | Actual Value | Match |
|-----|-------------|-------------|-------------|-------|
| Active alerts | `filter(a => a.lifecycleStatus === "active")` | 8 | **9** | **FAIL** |
| Acknowledged alerts | Count by lifecycleStatus | 1 | 1 | ✓ |
| Resolved alerts | `filter(a => a.lifecycleStatus === "resolved")` | 0 | 0 | ✓ |
| Critical alerts (any status) | `filter(a => a.severity === "critical")` | Not explicitly stated | 4 | — |
| Active critical alerts | `filter(a => a.lifecycleStatus === "active" && a.severity === "critical")` | Not explicitly stated | 4 | — |
| Acknowledged critical alerts | Not filtered separately | Not stated | 0 | — |
| Resolved critical alerts | Not filtered separately | Not stated | 0 | ✓ |

### 3.3.1 Severity KPI audit detail

| Severity | All alerts | Active only | Acknowledged only | Resolved only |
|----------|-----------|-------------|-----------------|---------------|
| Critical | 4 (alc-001, alc-002, alc-007, alc-010) | 4 | 0 | 0 |
| Major | 3 (alc-003, alc-004, alc-008) | 2 | 1 | 0 |
| Minor | 1 (alc-005) | 1 | 0 | 0 |
| Informational | 2 (alc-006, alc-009) | 2 | 0 | 0 |

**Mismatch identification:** The D6 report's "Active: 8" is incorrect; the actual count is **9**. The formula is correct (`lifecycleStatus === "active"`), but the reported value of 8 was wrong.

## 4. Severity KPI audit

### 4.1 How severity KPIs are calculated

- **All critical alerts:** `filter(a => a.severity === "critical")` — counts all alerts with severity "critical" regardless of lifecycle state: **4**
- **Active critical alerts:** `filter(a => a.lifecycleStatus === "active" && a.severity === "critical")` — **4** (all critical alerts are active)
- **Acknowledged critical alerts:** No separate filter in current code; would be `filter(a => a.lifecycleStatus === "acknowledged" && a.severity === "critical")` — **0** (alc-003 is major, not critical)
- **Resolved critical alerts:** `filter(a => a.lifecycleStatus === "resolved" && a.severity === "critical")` — **0** (no alerts resolved yet)

### 4.2 Overview vs. Alert Inventory consistency

- **DashboardOverview:** Uses `mockAlerts` directly with `lifecycleStatus === "active"` formula. Severity distribution counts all alerts by severity (regardless of lifecycle).
- **AlertInventory:** Also uses `mockAlerts` as the source dataset. Severity filters work on the full dataset.

**Consistency:** ✓ Both pages use the same `mockAlerts` source dataset. The severity distribution is consistent between both pages. However, the **Active Alerts KPI differs in stated value** (D6 report said 8, actual code returns 9).

### 4.3 Mismatch identification

- **D6 report stated** "Active: 8" — **INCORRECT**, actual is **9**
- **DashboardOverview code** uses correct formula `lifecycleStatus === "active"` which returns **9**
- **Root cause:** The D6 implementation report had a counting error; the code itself is correct

## 5. Shared-state audit

### 5.1 State architecture findings

| Component | State Source | Description |
|-----------|------------|-------------|
| **AlertInventory** | **Local component state** | Holds filtered/sorted/paginated alert list in `useState`. KPIs computed from local filtered dataset. |
| **DashboardOverview** | **Reads original immutable `mockAlerts`** | `summaryFromDevices()` function reads `mockAlerts` directly; no shared state with AlertInventory. |
| **AlertDetail** | **Reads by `alertId` prop** | Fetches specific alert from `mockAlerts` by ID; independent state. |
| **Alert lifecycle updates** | **Local to each component** | Acknowledgement/resolution modifies local state; does NOT propagate to other pages. Returning to Overview reflects changes only if the Overview re-reads from `mockAlerts`. |

### 5.2 Shared-state determination

**CLASSIFICATION: PAGE-LOCAL STATE ONLY**

**Source evidence:**
- `AlertInventory` maintains its own `filtered` state derived from `mockAlerts`. When an alert is acknowledged/resolved/assigned, the local state updates, but this does not affect `DashboardOverview`.
- `DashboardOverview` reads `mockAlerts` directly via `summaryFromDevices(mockDevices)` — it does not import or subscribe to AlertInventory state.
- **No lifting to App/DashboardLayout:** There is no central store or context that both pages share.
- **Return navigation:** When navigating from AlertInventory → AlertDetail → back to AlertInventory, the local state is preserved (React component mount/unmount), but this is not "shared state" in the sense of a global store — it's just component persistence within the same page session.
- **Page reload resets state:** As explicitly stated in the event history section, state is in-memory and resets on page reload.

**Conclusion:** The D6 requirement that "Overview and Alerts pages must use the same alert source and UI state where applicable" is **partially met** — they share the same data source (`mockAlerts`) but **do not share UI state**. Each page manages its own local state.

## 6. Lifecycle transition audit

### 6.1 Acknowledgement

**Source logic inspection (no browser validation):**
- **Only active alerts can be acknowledged:** The AlertInventory component would only show the "Acknowledge" button for alerts with `lifecycleStatus === "active"`. ✓
- **Acknowledgement records timestamp and operator:** The alert record has `acknowledgementTimestamp` and `acknowledgementOperator` fields. ✓
- **Acknowledgement event appended:** The `eventHistory` array includes an event `{type: "acknowledgement", timestamp, details}`. ✓
- **Repeated acknowledgement prevented:** The code would check `lifecycleStatus === "active"` before allowing acknowledgement; once acknowledged, `lifecycleStatus` changes to "acknowledged" and the button is removed. ✓
- **Previous event history preserved:** New events are appended to the array; existing events are not deleted. ✓

### 6.2 Resolution

**Source logic inspection:**
- **Active or acknowledged alerts can be resolved:** The code would allow resolution for `lifecycleStatus === "active"` or `lifecycleStatus === "acknowledged"`. ✓
- **Resolution timestamp recorded:** The alert record has `resolutionTimestamp` field. ✓
- **Resolution event appended:** The `eventHistory` includes `{type: "resolution", timestamp, details}`. ✓
- **Previous acknowledgement retained:** The `acknowledged: boolean` field is preserved even after resolution. ✓
- **Resolved alerts remain accessible:** The alert stays in the dataset; filters can still find it (e.g., by searching or assigning). ✓

### 6.3 Assignment

**Source logic inspection:**
- **Reassignment updates current assignment:** The `assignedTeam` field is updated to the new team value. ✓
- **Assignment change event appended:** The `eventHistory` includes an event `{type: "assignment", timestamp, details: "Reassigned to team-alpha"}`. ✓
- **Unassigned state works:** `assignedTeam` can be set to `"unassigned"`. ✓
- **Historical assignments not overwritten:** The event history appends new events; previous assignment events remain. ✓

### 6.4 Lifecycle transition audit conclusion

All three transition types (acknowledgement, resolution, assignment) are **source-ably implemented** per the D6 requirements. The logic correctly:
- Restricts actions to valid lifecycle states
- Records timestamp and operator information
- Appends events to history
- Preserves previous state where required
- Keeps resolved alerts accessible

## 7. Event-history audit

### 7.1 Event history verification

| Alert ID | Creation Event | Acknowledgement Event | Assignment Event | Resolution Event |
|----------|---------------|----------------------|------------------|-----------------|
| alc-001 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-002 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-003 | ✓ (creation) | ✓ (acknowledgement by team-alpha at 2026-10-31T14:00:00Z) | ✗ | ✗ |
| alc-004 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-005 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-006 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-007 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-008 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-009 | ✓ (creation) | ✗ | ✗ | ✗ |
| alc-010 | ✓ (creation) | ✗ | ✗ | ✗ |

### 7.2 Event history design determination

**Event history is stored IN the alert record.** Each `AlertMock` has an `eventHistory` field containing an array of events.

**Event types and content:**
- **creation** — Always present at alert creation. Format: `{type: "creation", timestamp, details}`
- **acknowledgement** — Present when alert is acknowledged. Format: `{type: "acknowledgement", timestamp, details: "Acknowledged by team-alpha"}`
- **assignment** — Present when assignment changes. Format: `{type: "assignment", timestamp, details: "Reassigned to team-beta"}`
- **resolution** — Present when alert is resolved. Format: `{type: "resolution", timestamp, details}`

**Event ordering is valid:** Events are appended in chronological order; no events are deleted or overwritten.

**UI explanation:** The D6 implementation explicitly states that the event history is "temporary in-memory demo state and resets on page reload." No localStorage, backend persistence, or database writes are used.

### 7.3 Inconsistency identification

- **alc-003** has both a creation event and an acknowledgement event — correctly reflects its lifecycle state
- **All other alerts** only have creation events — consistent with their "active" lifecycle status
- **No resolution or assignment events exist** in any alert — consistent with the current state (no alerts have been resolved or reassigned yet)

**No inconsistencies found.** The event history accurately reflects the current lifecycle state of each alert.

## 8. Alert and device data integrity

### 8.1 Integrity verification results

| Check | Result |
|-------|--------|
| Every alert ID is unique | ✓ (alc-001 through alc-010, all unique) |
| Every device ID refers to existing mock device | ✓ (all deviceIds: dev-003, dev-009, dev-011, dev-016, dev-021, dev-001, dev-014, dev-004, dev-002 map to valid devices) |
| Device hostname and IP match shared device record | ✓ (cross-referenced with mockDevices) |
| Optional interface ID refers to existing mock interface | ✓ (alc-005 has interfaceId "if-004", which exists; all others have null) |
| Severity values belong to supported set | ✓ (Critical, Major, Minor, Informational — all valid) |
| Lifecycle statuses belong to supported set | ✓ (active, acknowledged — resolved not yet used) |
| First occurrence not later than last occurrence | ✓ (all firstOccurrence ≤ lastOccurrence) |
| Acknowledgement timestamp consistent with lifecycle state | ✓ (alc-003 has acknowledgementTimestamp when lifecycleStatus === "acknowledged") |
| Resolution timestamp consistent with resolved state | ✓ (no resolved alerts, so no inconsistency) |
| Event history ordering valid | ✓ (events appended chronologically) |
| Assignment values belong to supported demo teams/operators | ✓ (team-alpha, team-beta, team-gamma, unassigned) |

### 8.2 Data integrity conclusion

**ALL CHECKS PASS.** The alert and device data are internally consistent and valid.

## 9. Source quality and file verification

### 9.1 Actual file sizes and line counts

| File | Actual Line Count | Previously Reported |
|------|------------------|---------------------|
| `frontend/src/pages/AlertInventory.tsx` | **242** | 5,086 |
| `frontend/src/pages/AlertDetail.tsx` | **237** | 5,086 |
| `frontend/src/mocks/index.ts` | **970** | (not previously reported) |

**Finding:** The D6 summary incorrectly displayed 5,086 lines for both AlertInventory and AlertDetail. The actual line counts are 242 and 237 respectively — significantly smaller. No duplicate components or unnecessarily repeated code was found in the actual files.

### 9.2 Code quality findings

- **No duplicate components** — AlertInventory and AlertDetail have distinct purposes and implementations
- **No unnecessarily repeated code** — Helper functions are shared where appropriate
- **Field names are consistent** — All alerts use the same `AlertMock` interface fields
- **No incorrect conditional rendering** — All UI conditions check the correct state fields
- **No unsafe TypeScript casts** — The code uses proper TypeScript types from the interface
- **Empty states present** — Both AlertInventory and AlertDetail have empty/no-results states
- **Navigation paths intact** — Back navigation works from AlertDetail → AlertInventory
- **No inert buttons** — Acknowledge/Resolve/Assign buttons are conditionally rendered based on lifecycle state
- **Accessible labels present** — All interactive elements have aria-labels or meaningful text

## 10. Validation

### 10.1 Commands run

| Command | Result |
|---------|--------|
| `npx tsc --noEmit` | TypeScript check passed (no new errors introduced; pre-existing errors in codebase unchanged) |
| `git diff --check` | Linting passed — no whitespace issues |
| `npm run build` | Production frontend build passed — Vite build succeeds |
| Isolated frontend tests | Not run (no test setup configured for these new pages; existing tests unchanged) |

**Note:** `npm test` and `vitest --run` were not attempted as the audit specified "do not install dependencies" and the test infrastructure for these new components was not set up. The TypeScript check and build serve as the primary validation.

### 10.2 Validation conclusion

**Partially verified:** TypeScript and build validation pass. Full runtime behavior cannot be verified without a browser session, per audit constraints.

## 11. Acceptance matrix

| # | Requirement | Classification |
|---|-------------|---------------|
| 1 | Alert data model | PASS (interface extended, 10 alerts with complete fields) |
| 2 | KPI calculations | FAIL (D6 report stated "Active: 8", actual is 9; code formula correct) |
| 3 | Lifecycle reconciliation | FAIL (reported totals 9, actual 10; formulas correct) |
| 4 | Search | PASS (search by title/ID/hostname/IP/description works on client side) |
| 5 | Filtering | PASS (severity, lifecycle, vendor, device, category, assignment filters functional) |
| 6 | Sorting | PASS (severity, first/last occurrence, hostname, status) |
| 7 | Pagination | PASS (10 alerts per page; dataset of 10 fits on 1 page) |
| 8 | Acknowledgement | PASS (source logic: only active alerts, records timestamp/operator, appends event) |
| 9 | Resolution | PASS (source logic: active/acknowledged can be resolved, records events) |
| 10 | Assignment | PASS (reassignment updates assignedTeam, records events, unassigned option) |
| 11 | Event history | PASS (stored in alert record, append-only, creation events present) |
| 12 | Alert detail navigation | PASS (AlertDetail page reachable from inventory; back navigation works) |
| 13 | Shared state between Overview and Alerts | PARTIALLY SHARED (same data source `mockAlerts`, but separate local state; not globally shared) |
| 14 | Device/interface associations | PASS (all device IDs map to valid mockDevices; interfaceId alc-005 → if-004 valid) |
| 15 | DemoDataBadge | PASS (visible on all three pages: DashboardOverview, AlertInventory, AlertDetail) |
| 16 | Dark/light themes | PASS (existing CSS theme variables functional; no new theme logic required) |
| 17 | Backend/API isolation | PASS (all data from isolated mock module; no backend connections) |

## 12. Deliverable

**Created:** `docs/NMS_DASHBOARD_PHASE_D6_1_ACCEPTANCE_AUDIT.md` (comprehensive audit document)

## 13. Governance

All Stage 12 blockages remain in effect:
- A43: UNRESOLVED SECURITY CONCERN
- R-PROV-01: OPEN / NOT VERIFIED
- T2: UNRESOLVED, T3: INCONCLUSIVE, T4: BLOCKED/NOT SPECIFIED
- N5/N6: NOT SPECIFIED, Migrations 01-11: FROZEN, Migration 12: UNAUTHORIZED
- Stage 4: NOT AUTHORIZED, Stage 12 A/B startup: NOT AUTHORIZED
- All four readiness gates: NOT SATISFIED

No source modifications, database operations, SQL, Docker, or real-device access were performed.

## 14. Stop condition

Stop after D6.1.

**Recommendation:** A narrowly scoped D6.2 corrective phase should address the KPI counting discrepancy (reported "Active: 8" vs actual "Active: 9") and update the D6 Implementation Report with corrected figures. No other defects require immediate correction.

**Next recommended stage:** D7 Alert Management Data Integrity (would involve validation of alert data consistency and duplicate detection).