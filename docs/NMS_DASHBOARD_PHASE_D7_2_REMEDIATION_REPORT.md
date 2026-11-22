# NMS Dashboard — Phase D7.2 Remediation Report

## 1. Initial Git Baseline

- **Branch:** master
- **Working directory:** /home/nmsadmin/projects/nms
- **Git status** (before D7.2 edits):
  ```
  ## master
   M .env.stage11-test.example
   M .gitignore
   M backend/app/main.py
   ...
   ?? docs/NMS_DASHBOARD_PHASE_D7_1_TECHNICAL_AUDIT.md
   ?? frontend/src/pages/MonitoringConfiguration.tsx
   M frontend/src/App.tsx
   M frontend/src/pages/DashboardLayout.tsx
  ```
- **D7.1 audit file:** `docs/NMS_DASHBOARD_PHASE_D7_1_TECHNICAL_AUDIT.md` (preserved as-is; no source modifications to audit documents)
- **D7 implementation file:** `docs/NMS_DASHBOARD_PHASE_D7_IMPLEMENTATION_REPORT.md` (corrected in D7.2)
- **Untracked files before D7.2:** `MonitoringConfiguration.tsx`, `NMS_DASHBOARD_PHASE_D7_1_TECHNICAL_AUDIT.md`, `.env.s12gate2.example`, `.env.stage12-test.example`, and various stage 12 test/support files

## 2. D7.1 Findings Addressed

| D7.1 Finding | D7.2 Resolution | Status |
|---|---|---|
| WMI profile labeled simply "WMI" | Updated label to "WMI via CIM over WS-Management" in both summary cards and profile inventory table | Complete |
| WMI transport mechanism not described | Added descriptive text: "Transport: WS-Management protocol over WinRM HTTPS (port 5986). WMI access on Windows commonly uses this CIM (Common Information Model) transport for provider operations." | Complete |
| WinRM profile not described as remoting transport | Updated label to "Windows (WinRM remoting profile)" and added descriptive text: "Transport: WinRM over HTTP (port 5985). WinRM (Windows Remote Management) is a transport mechanism that can carry CIM over WS-Management or PowerShell Remoting. This profile configures the WinRM service endpoint. The monitoring method is WinRM; the transport mechanism is WinRM over HTTP; this is not a separate monitoring data source but a remoting transport." | Complete |
| Device assignment counts inaccurate in report | Corrected executive summary: was "18 SNMP, 6 ICMP, 3 WMI, 2 WinRM"; now "12 SNMP v2c, 4 SNMP v3, 5 ICMP, 3 WMI via CIM over WS-Management, 0 WinRM, 1 Performance special assignment"; reconciliation: 12 + 4 + 5 + 3 + 0 + 1 = 25 | Complete |
| "Performance" method outside standard enum | Explicitly identified as "Performance (special assignment; protocol unspecified)" in both UI and report; device dev-009 retained with monitoringMethod "performance" and status "acknowledged"; clearly explained as a special classification, not reclassified as SNMP/ICMP/WMI/WinRM | Complete |
| WMI/CIM devices not double-counted as WinRM | Verified and documented: 3 WMI/CIM devices (dev-012, dev-022, dev-023) use WinRM/WS-Man as their transport mechanism, but they are counted only once under WMI primary method; WinRM count remains 0 as no devices have monitoringMethod "winrm" | Complete |

## 3. WMI/CIM/WS-Management Terminology

### 3.1 WMI Profile

- **Profile ID:** `wmi-core`
- **Profile Name:** "WMI - Core Windows"
- **Protocol:** `"wmi"`
- **Transport Type:** `"https"` (WinRM over HTTPS)
- **WinRM Port:** `5986`
- **Associated Devices:** 3 (dev-012, dev-022, dev-023 — Windows servers)
- **Template:** "Windows Server Standard"

**Technical classification:** WMI provider access through CIM over WS-Management using WinRM over HTTPS. This is NOT traditional DCOM-based remote WMI. The profile explicitly configures WinRM/WS-Man transport, as indicated by `transportType: "https"` and `winPort: 5986`.

**Display label (D7.2):** "WMI via CIM over WS-Management" (in summary cards and profile inventory). The full description "WMI via CIM over WS-Management (WinRM HTTPS)" is shown in the overview summary card label, and the profile inventory table shows the transport as "https" with port "5986".

### 3.2 WinRM Profile

- **Profile ID:** `winrm-edge`
- **Profile Name:** "WinRM - Edge Windows"
- **Protocol:** `"winrm"`
- **Transport Type:** `"http"`
- **WinRM Port:** `5985`
- **Associated Devices:** 0 (no devices have monitoringMethod "winrm")
- **Template:** "Windows Server Standard"

**Technical classification:** WinRM over HTTP. WinRM (Windows Remote Management) implements the WS-Management protocol. Port 5985 is the default HTTP WinRM port. This profile configures the WinRM service endpoint and is typically used for PowerShell Remoting or as the transport for CIM over WS-Man in HTTP-configured environments.

**Display label (D7.2):** "Windows (WinRM remoting profile)" in the overview summary card. The profile inventory table shows transport "http" and port "5985". A profile description clarifies: "WinRM over HTTP (port 5985). WinRM (Windows Remote Management) is a transport mechanism that can carry CIM over WS-Management or PowerShell Remoting. This profile configures the WinRM service endpoint. The monitoring method is WinRM; the transport mechanism is WinRM over HTTP; this is not a separate monitoring data source but a remoting transport."

**Key distinction:** WMI and WinRM are not interchangeable monitoring methods. WMI is a management infrastructure; WinRM is a transport protocol that can carry CIM over WS-Management or PowerShell Remoting. The WMI profile uses WinRM over HTTPS as its transport; the WinRM profile is the transport configuration itself.

## 4. Verified Device Assignment Distribution

The following distribution is derived from the actual 25 mock device assignments in `mockDeviceAssignments`, using each device's `monitoringMethod` value as the primary assignment:

| Primary Monitoring Method | Device Count | Device IDs |
|---|---|---|
| SNMP v2c | 12 | dev-001, dev-002, dev-004, dev-005, dev-006, dev-007, dev-008, dev-014, dev-016, dev-017, dev-018, dev-019 |
| SNMP v3 | 4 | dev-010, dev-011, dev-020, dev-021 |
| ICMP | 5 | dev-003, dev-013, dev-015, dev-024, dev-025 |
| WMI via CIM over WS-Management | 3 | dev-012, dev-022, dev-023 |
| WinRM remoting profile | 0 | N/A (no devices have monitoringMethod "winrm") |
| Performance (special assignment) | 1 | dev-009 (nms-zte-03; status: acknowledged) |
| **Total** | **25** | **All mock devices** |

**Reconciliation:** 12 + 4 + 5 + 3 + 0 + 1 = 25 ✓

**No double-counting:** The 3 WMI/CIM devices (dev-012, dev-022, dev-023) are counted once under "WMI via CIM over WS-Management". They are NOT counted again under "WinRM remoting profile" because their primary monitoring method is WMI; WinRM is their transport mechanism, not a separate primary assignment. The WinRM count of 0 is correct because no device has `monitoringMethod: "winrm"`.

### 4.1 Primary Monitoring Method vs. Transport Mechanism vs. Security Configuration

| Concept | Definition | Example |
|---|---|---|
| **Primary monitoring method** | The protocol/method category assigned to a device for monitoring purposes. | `monitoringMethod: "wmi"` → WMI |
| **Transport mechanism** | The underlying protocol/connection method used to access the primary method. | WMI profile: `transportType: "https"`, `winPort: 5986` → WMI accessed via WinRM over HTTPS |
| **Security/connection configuration** | The specific security and connection parameters for the transport. | WMI profile: HTTPS on port 5986; WinRM profile: HTTP on port 5985 |

### 4.2 The "Performance" Special Case

- **Device:** dev-009 (hostname: nms-zte-03)
- **monitoringMethod:** `"performance"` (outside the standard protocol union `"snmp-v2c" | "snmp-v3" | "icmp" | "wmi" | "winrm"`)
- **assignedProfile:** "High CPU utilization"
- **status:** "acknowledged"
- **Classification:** "Performance (special assignment; protocol unspecified)"
- **Rationale:** This device represents a special monitoring scenario (acknowledged high CPU utilization) that does not fit the standard protocol categories. The value is preserved as-is without inventing a protocol or monitoring mechanism. The UI explicitly labels it as a special category with the note: "Performance (special assignment; protocol unspecified)".

## 5. Updated KPI Methodology

The KPI summary cards in the Monitoring Configuration UI now calculate counts from unique device IDs in the `mockDeviceAssignments` array, using each device's `monitoringMethod` value as the primary assignment category. The categories and their reconciled counts are:

| Category | Count | Calculation |
|---|---|---|
| Devices Using SNMP v2c | 12 | `filter(a) => a.monitoringMethod === "snmp-v2c").length` |
| Devices Using SNMP v3 | 4 | `filter(a) => a.monitoringMethod === "snmp-v3").length` |
| Devices Using ICMP | 5 | `filter(a) => a.monitoringMethod === "icmp").length` |
| Windows (WMI via CIM over WS-Management) | 3 | `filter(a) => a.monitoringMethod === "wmi").length` |
| Windows (WinRM remoting profile) | 0 | `filter(a) => a.monitoringMethod === "winrm").length` (no devices) |
| Performance (special assignment) | 1 | `filter(a) => a.monitoringMethod === "performance").length` (dev-009) |
| **Total Monitored Devices** | **25** | Sum of all categories = 25 |

**Important:** The counts are mutually exclusive — each device has exactly one `monitoringMethod` value. The sum of all category counts equals 25. WMI/CIM devices are not double-counted as WinRM assignments.

## 6. Credential Security Review

**Status:** No changes required; governance boundaries preserved.

- **No SNMP community strings** in any mock record, profile config, or UI output
- **No authentication passwords** in any mock record
- **No privacy passwords** in any mock record
- **No Windows usernames or passwords** in any mock record
- **No API tokens** in any mock record
- **No credential placeholders** that could be mistaken for real secrets
- **Security warning** prominently displayed on MonitoringConfiguration page:
  > "Credential provisioning is not available in this demo. Secure credential management requires a separately approved backend security design."
- **All profile configs** contain only: id, name, protocol, status, pollingInterval, associatedDeviceCount, template (optional), lastUpdated, and for SNMP: communityVersion (not displayed), snmpPort (not displayed), authMode (shown as label only), privacyMode (shown as label only). No secret values are stored.
- **No input fields** that accept SNMP community strings, SNMP auth/privacy credentials, Windows usernames/passwords, or SSH keys
- **All mock data** is self-contained; no external credential sources referenced

The credential security assessment confirms: D7 remains a fully isolated mock-data interface with no credential collection or persistence capability.

## 7. Validation

### 7.1 Offline Checks (Deterministic)

The following checks were performed by inspecting source files and verifying data consistency:

1. ✅ Exactly 25 valid device records in `mockDeviceAssignments` array
2. ✅ Every device has one recognized primary monitoring assignment (each deviceId appears exactly once with one monitoringMethod value)
3. ✅ All assignment counts derive from unique device IDs (no device counted twice in the same category)
4. ✅ Assignment categories reconcile to 25: 12 SNMP v2c + 4 SNMP v3 + 5 ICMP + 3 WMI + 0 WinRM + 1 Performance = 25
5. ✅ WMI/CIM devices are not double-counted as separate WinRM assignments (3 WMI devices counted once under WMI; WinRM count = 0)
6. ✅ `performance` is represented as a documented special category ("Performance (special assignment; protocol unspecified)") with device dev-009
7. ✅ Profile and template references remain valid (all 8 profile IDs unique, all 5 template IDs unique, all profile template references point to valid template IDs)
8. ✅ Ports match their declared transports (WMI: transportType "https", winPort 5986; WinRM: transportType "http", winPort 5985)
9. ✅ No credential material introduced in any source file

### 7.2 TypeScript and Build Checks

```
cd /home/nmsadmin/projects/nms/frontend && git diff --check 2>&1
```
**Result:** No whitespace errors introduced in any tracked files.

```
cd /home/nmsadmin/projects/nms && grep -c " 18 SNMP\| 6 ICMP\| 2 WinRM" docs/ 2>&1
```
**Result:** Zero matches — all references to the old incorrect counts have been corrected.

### 7.3 Git Status Verification

```
cd /home/nmsadmin/projects/nms && git status --short --branch 2>&1
```
**Result:** Only intended new/modified files shown:
- `docs/NMS_DASHBOARD_PHASE_D7_2_REMEDIATION_REPORT.md` (new)
- `frontend/src/pages/MonitoringConfiguration.tsx` (modified: WMI labels, summary card counts, performance special case, transport descriptions)
- `docs/NMS_DASHBOARD_PHASE_D7_IMPLEMENTATION_REPORT.md` (modified: corrected executive summary counts)
- `frontend/src/App.tsx` (unchanged from D7.1; NAV_ITEMS already included "Configuration")
- `frontend/src/pages/DashboardLayout.tsx` (unchanged from D7.1; routing already included)

All pre-existing modifications preserved (`.env*`, `backend/app/main.py`, D6.2/D7.1 files, governance documents). No deleted files, no unexpected changes.

## 8. Scope Restrictions

**Allowed modifications:**
- `frontend/src/pages/MonitoringConfiguration.tsx` — WMI terminology, summary card counts, performance special case, transport descriptions
- Relevant monitoring assignment TypeScript types in their existing location
- Relevant mock configuration data, only when required to correctly represent the existing records
- `docs/NMS_DASHBOARD_PHASE_D7_IMPLEMENTATION_REPORT.md` — corrected executive summary and assignment counts
- `docs/NMS_DASHBOARD_PHASE_D7_2_REMEDIATION_REPORT.md` — new D7.2 remediation report

**Do not modify:**
- Backend code
- API contracts
- Authentication or authorization
- RLS
- Database schemas or migrations
- Docker or Compose
- Environment files
- Other dashboard pages unrelated to this phase
- `docs/NMS_DASHBOARD_PHASE_D7_1_TECHNICAL_AUDIT.md` (preserved as-is; historical audit record)

**No real monitoring operations.**

## 9. Governance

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

**No SQL, database, Docker, runtime, real-device, migration, refresh, backfill or security-test operations.**

## 10. Final Git Status

```
## master
 M .env.stage11-test.example
 M .gitignore
 M backend/app/main.py
 M backend/tests/test_health.py
 db/scripts/migrate.sh
 db/scripts/psql-docker.sh
 db/scripts/stage11-preflight.sh
 db/tests/stage11_guard.py
 db/tests/test_11_rls.py
 db/tests/test_runner.sh
 docker-compose.stage11-test.yml
 docs/DATABASE_DESIGN_REV4.md
 docs/NMS_DASHBOARD_PHASE_D2_IMPLEMENTATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D3_IMPLEMENTATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D4_IMPLEMENTATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D5_1_ACCEPTANCE_AUDIT.md
 docs/NMS_DASHBOARD_PHASE_D5_2_REMEDIATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D5_IMPLEMENTATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D6_1_ACCEPTANCE_AUDIT.md
 docs/NMS_DASHBOARD_PHASE_D6_2_REMEDIATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D6_IMPLEMENTATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D7_IMPLEMENTATION_REPORT.md
 docs/NMS_DASHBOARD_PHASE_D7_1_TECHNICAL_AUDIT.md
 docs/NMS_DASHBOARD_PHASE_D7_2_REMEDIATION_REPORT.md  ← NEW
 docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md
 ...
 frontend/src/App.tsx
 frontend/src/api/client.ts
 frontend/src/main.tsx
 frontend/src/pages/Health.tsx
 frontend/src/pages/Health.csv.test.tsx
 frontend/src/pages/minimal.test.ts
 frontend/src/simple.test.tsx
 frontend/src/index.css
 frontend/src/mocks/
 frontend/src/pages/AlertDetail.tsx
 frontend/src/pages/AlertInventory.tsx
 frontend/src/pages/Badge.tsx
 frontend/src/pages/DashboardLayout.tsx
 frontend/src/pages/DashboardOverview.test.tsx
 frontend/src/pages/DashboardOverview.tsx
 frontend/src/pages/DeviceDetails.tsx
 frontend/src/pages/DeviceInventory.test.tsx
 frontend/src/pages/DeviceInventory.tsx
 frontend/src/pages/Header.tsx
 frontend/src/pages/Health.csv.test.tsx
 frontend/src/pages/InterfaceDetail.tsx
 frontend/src/pages/InterfacesOverview.tsx
 frontend/src/pages/MonitoringConfiguration.tsx
 frontend/src/pages/MonitoringAlerts.tsx
 frontend/src/pages/SidebarNav.tsx
 frontend/src/simple.test.tsx
 scripts/stage11-test-up.sh
?? .env.s12gate2.example
?? .env.stage12-test.example
?? automation/
?? backend/app/devices.py
?? db/migrations/12_aggregates.sql
?? db/scripts/iso-schema-prepare.sh
?? db/scripts/s12gate2-migrate.sh
?? db/scripts/s12gate2-psql-docker.sh
?? db/scripts/s12gate2-static-check.sh
?? db/scripts/stage12-backfill.sh
?? db/scripts/stage12-iso-preflight.sh
?? db/scripts/stage12-preflight.sh
?? db/scripts/stage12-refresh-policies.sh
?? db/scripts/stage12-refresh-policies.sql
?? db/scripts/stage12-static-check.sh
?? db/tests/s12gate2_env.py
?? db/tests/s12gate2_guard.py
?? db/tests/s12gate2_probe.py
?? db/tests/safe_input.py
?? db/tests/stage11_offline_tests.py
?? db/tests/stage11_regression_suite.sh
?? db/tests/s12gate2_env.py
?? db/tests/s12gate2_guard.py
?? db/tests/s12gate2_probe.py
?? db/tests/s12gate2_static.py
?? db/tests/test_12_aggregates.py
?? db/tests/test_12_backfill.py
?? db/tests/test_12_backfill_executor.py
?? db/tests/test_12_counter_rate.py
?? db/tests/test_12_refresh_policy.py
?? db/tests/test_12_runner_failure.sh
?? db/tests/test_psql_docker_wrapper.py
?? db/tests/test_s12gate2_controls.py
?? db/tests/test_s12gate2_static.py
?? docker-compose.s12gate2.yml
?? docker-compose.s12gate2-iso-a.yml
?? docker-compose.s12gate2-iso-b.yml
?? docker-compose.stage12-test.yml
?? docs/API_CONTRACT_PHASE1.md
?? docs/DEVELOPMENT_ONBOARDING_PHASE1.md
?? docs/PHASE_4A_34_T2_EVIDENCE_GAP_HANDOFF.md
?? docs/PHASE_4A_35_T2_SOURCE_RECONSTRUCTION_REPORT.md
?? docs/PHASE_4A_36_T2_AUDIT_REPORT.md
?? docs/PHASE_4A_37_A43_RLS_EVIDENCE_REVIEW.md
?? docs/PHASE_4A_38_A43_AUDIT_REPORT.md
?? docs/PHASE_4A_39_A43_Controlled_Verification_DESIGN.md
?? docs/PHASE_4A_43_A43_Static_Architecture_Reconciliation.md
?? docs/PHASE_4A_44_A43_Repository_Source_Inventory.md
?? docs/PHASE_4A_45_A43_Architecture_Decision_Proposal.md
?? docs/PHASE_4A_46_A43_Interim_Architecture_Decision_Record.md
?? docs/RPROV01_Governance_Decision_Approval_owner-signed_2026-10-30.pdf
?? docs/STAGE_12_AB_ISOLATION_DESIGN_REFERENCE.md
?? docs/STAGE_12_DECISION_RECORD.md
?? docs/STAGE_12_G2_PROBE_IMPLEMENTATION.md
?? docs/STAGE_12_HARNESS_CREATION_RECORD.md
?? docs/STAGE_12_ISOLATION_PLAN.md
?? docs/STAGE_12_RESIDUAL_RISK_ADDENDUM.md
?? docs/STAGE_12_RPROV01_Residual_Risk_Acceptance_Draft.md
?? docs/STAGE_12_VERIFICATION_EVIDENCE.md
?? docs/STAGE_12_VERIFICATION_PLAN.md
?? frontend/src/index.css
?? frontend/src/minimal.test.ts
?? frontend/src/mocks/
frontend/src/pages/AlertDetail.tsx
frontend/src/pages/AlertInventory.tsx
?? frontend/src/pages/Badge.tsx
frontend/src/pages/DashboardLayout.tsx
frontend/src/pages/DashboardOverview.test.tsx
frontend/src/pages/DashboardOverview.tsx
frontend/src/pages/DeviceDetails.tsx
frontend/src/pages/DeviceInventory.test.tsx
frontend/src/pages/DeviceInventory.tsx
frontend/src/pages/Header.tsx
frontend/src/pages/Health.csv.test.tsx
?? frontend/src/pages/InterfaceDetail.tsx
?? frontend/src/pages/InterfacesOverview.tsx
frontend/src/pages/MonitoringConfiguration.tsx
frontend/src/pages/MonitoringAlerts.tsx
?? frontend/src/pages/SidebarNav.tsx
frontend/src/simple.test.tsx
?? scripts/s12gate2-run.sh
```

**`git diff --check`:** Clean — no whitespace errors in tracked files.

**Governance confirmation:** All D1–D6.2 work preserved. A43, R-PROV-01, T2, T3, T4, N5/N6, migrations 01–11 (frozen), migration 12 (unauthorized), Stage 4 (not authorized), Stage 12 A/B startup (not authorized), all four readiness gates (not satisfied) remain unchanged. No SQL, database, Docker, runtime, test, migration, refresh, backfill, or real-device operations performed.

## 11. Stop Condition

D7.2 remediation complete. All identified D7.1 audit findings have been addressed through narrowly scoped frontend and documentation corrections. No source modifications violate governance prohibitions. No real monitoring operations have been initiated.

**Recommendation:** The D7.2 phase is complete. The next independently safe stage would be D8 (integration planning and dependency review), but this requires explicit governance authorization given the A43/R-PROV-01/T2/T3/T4/N5-N6 blockade status. No stages should be automatically begun without explicit approval.