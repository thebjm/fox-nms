import DashboardLayout from "./pages/DashboardLayout";
import { AlertMock } from "./mocks";
import { useState } from "react";

const NAV_ITEMS = [
  { key: "dashboard", label: "Overview" },
  { key: "devices", label: "Devices" },
  { key: "interfaces", label: "Interfaces" },
  { key: "alerts", label: "Alerts" },
  { key: "monitoring", label: "Monitoring" },
  { key: "configuration", label: "Configuration" },
  { key: "settings", label: "Settings" },
];

// ---- Shared in-memory alert state ----
// Lifted to App.tsx so that DashboardOverview, AlertInventory, and AlertDetail
// all read from the same source. Lifecycle updates (acknowledge/resolve/assign)
// dispatched from child components flow through callbacks and update the shared
// state immediately, so every subscribed view reflects the change.

// Initial alert dataset — the source of truth for all views.
const initialAlerts: AlertMock[] = [
  {
    id: "alc-001",
    deviceId: "dev-003",
    hostname: "nms-core-03",
    ip: "10.1.1.3",
    interfaceId: null,
    category: "connectivity",
    severity: "critical",
    title: "Device unreachable",
    description: "nms-core-03 at 10.1.1.3 has not responded to ICMP polls",
    firstOccurrence: "2026-10-31T14:20:00Z",
    lastOccurrence: "2026-10-31T14:20:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "unassigned",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T14:20:00Z",
        details: "Initial detection — no ICMP response from 10.1.1.3",
      },
    ],
  },
  {
    id: "alc-002",
    deviceId: "dev-003",
    hostname: "nms-core-03",
    ip: "10.1.1.3",
    interfaceId: null,
    category: "routing",
    severity: "critical",
    title: "Route flap detected",
    description: "Prefix 10.1.1.0/24 flapping on nms-core-03",
    firstOccurrence: "2026-10-31T14:15:00Z",
    lastOccurrence: "2026-10-31T14:15:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "unassigned",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T14:15:00Z",
        details: "Route flap detected for prefix 10.1.1.0/24",
      },
    ],
  },
  {
    id: "alc-003",
    deviceId: "dev-009",
    hostname: "nms-zte-03",
    ip: "10.3.2.1",
    interfaceId: null,
    category: "performance",
    severity: "major",
    title: "High CPU utilization",
    description: "nms-zte-03 CPU at 47% — threshold 40%",
    firstOccurrence: "2026-10-31T13:55:00Z",
    lastOccurrence: "2026-10-31T13:55:00Z",
    lifecycleStatus: "acknowledged",
    acknowledged: true,
    acknowledgementTimestamp: "2026-10-31T14:00:00Z",
    acknowledgementOperator: "team-alpha",
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "team-alpha",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T13:55:00Z",
        details: "Initial detection — CPU at 47%",
      },
      {
        type: "acknowledgement",
        timestamp: "2026-10-31T14:00:00Z",
        details: "Acknowledged by team-alpha",
      },
    ],
  },
  {
    id: "alc-004",
    deviceId: "dev-011",
    hostname: "nms-fort-02",
    ip: "10.4.1.2",
    interfaceId: null,
    category: "disk",
    severity: "major",
    title: "Disk usage warning",
    description: "FortiGate FG-60F disk usage at 78%",
    firstOccurrence: "2026-10-31T13:40:00Z",
    lastOccurrence: "2026-10-31T13:40:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "team-beta",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T13:40:00Z",
        details: "Initial detection — disk at 78%",
      },
    ],
  },
  {
    id: "alc-005",
    deviceId: "dev-016",
    hostname: "nms-edge-04",
    ip: "10.2.1.4",
    interfaceId: "if-004",
    category: "errors",
    severity: "minor",
    title: "Interface error rate increased",
    description: "nms-edge-04 Gi0/1/0 error rate 0.5%",
    firstOccurrence: "2026-10-31T13:30:00Z",
    lastOccurrence: "2026-10-31T13:30:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "unassigned",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T13:30:00Z",
        details: "Initial detection — error rate 0.5%",
      },
    ],
  },
  {
    id: "alc-006",
    deviceId: "dev-021",
    hostname: "nms-fort-04",
    ip: "10.4.1.4",
    interfaceId: null,
    category: "configuration",
    severity: "informational",
    title: "Configuration backup started",
    description: "FortiGate FG-60F config backup initiated",
    firstOccurrence: "2026-10-31T13:15:00Z",
    lastOccurrence: "2026-10-31T13:15:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "team-gamma",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T13:15:00Z",
        details: "Initial detection — config backup initiated",
      },
    ],
  },
  {
    id: "alc-007",
    deviceId: "dev-001",
    hostname: "nms-core-01",
    ip: "10.1.1.1",
    interfaceId: null,
    category: "hardware",
    severity: "critical",
    title: "Fan failure",
    description: "Cisco ISR4451 fan 1 speed below threshold",
    firstOccurrence: "2026-10-31T12:55:00Z",
    lastOccurrence: "2026-10-31T12:55:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "unassigned",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T12:55:00Z",
        details: "Initial detection — fan 1 speed below threshold",
      },
    ],
  },
  {
    id: "alc-008",
    deviceId: "dev-014",
    hostname: "nms-core-04",
    ip: "10.1.1.4",
    interfaceId: null,
    category: "temperature",
    severity: "major",
    title: "Temperature near threshold",
    description: "Cisco ISR4451 temperature 68C — near threshold",
    firstOccurrence: "2026-10-31T12:40:00Z",
    lastOccurrence: "2026-10-31T12:40:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "unassigned",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T12:40:00Z",
        details: "Initial detection — temperature 68C",
      },
    ],
  },
  {
    id: "alc-009",
    deviceId: "dev-004",
    hostname: "nms-edge-01",
    ip: "10.2.1.1",
    interfaceId: null,
    category: "link",
    severity: "informational",
    title: "Switch linkup",
    description: "Switch C9300-48U linkup on Gi1/0/1",
    firstOccurrence: "2026-10-31T12:25:00Z",
    lastOccurrence: "2026-10-31T12:25:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "unassigned",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T12:25:00Z",
        details: "Initial detection — Gi1/0/1 linkup",
      },
    ],
  },
  {
    id: "alc-010",
    deviceId: "dev-002",
    hostname: "nms-core-02",
    ip: "10.1.1.2",
    interfaceId: null,
    category: "process",
    severity: "critical",
    title: "Process crash",
    description: "OSPF process terminated on ISR4351",
    firstOccurrence: "2026-10-31T12:10:00Z",
    lastOccurrence: "2026-10-31T12:10:00Z",
    lifecycleStatus: "active",
    acknowledged: false,
    acknowledgementTimestamp: null,
    acknowledgementOperator: null,
    resolutionTimestamp: null,
    resolutionOperator: null,
    assignedTeam: "unassigned",
    eventHistory: [
      {
        type: "creation",
        timestamp: "2026-10-31T12:10:00Z",
        details: "Initial detection — OSPF process terminated",
      },
    ],
  },
];

const App: React.FC = () => {
  const [alerts, setAlerts] = useState<AlertMock[]>(initialAlerts);
  const [currentPage, setCurrentPage] = useState("dashboard");
  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(null);

  return (
    <>
      <DashboardLayout
        currentPage={currentPage}
        setCurrentPage={setCurrentPage}
        navItems={NAV_ITEMS}
        selectedDeviceId={selectedDeviceId}
        setSelectedDeviceId={setSelectedDeviceId}
        alerts={alerts}
        setAlerts={setAlerts}
      />
    </>
  );
};

export default App;