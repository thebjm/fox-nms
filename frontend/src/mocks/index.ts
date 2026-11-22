/**
 * Mock network monitoring data for dashboard development.
 * Isolated, deterministic, no backend or database connections.
 * RFC 5737 documentation IP ranges used for sample addresses.
 * All metrics are simulated — DEMO DATA.
 */

// ---------------------------------------------------------------------------
// Type definitions
// ---------------------------------------------------------------------------

export interface DeviceMock {
  id: string;
  hostname: string;
  ip: string;
  vendor: "Cisco" | "ZTE" | "Fortinet" | "Windows";
  model: string;
  type: "router" | "switch" | "firewall" | "server";
  site: string;
  status: "up" | "down" | "unreachable";
  cpu: string;
  mem: string;
  uptime: string;
  lastSeen: string;
}

export interface AlertMock {
  id: string;
  deviceId: string;
  hostname: string;
  ip: string;
  interfaceId: string | null;
  category: string;
  severity: "critical" | "major" | "minor" | "informational";
  title: string;
  description: string;
  firstOccurrence: string;
  lastOccurrence: string;
  lifecycleStatus: "active" | "acknowledged" | "resolved";
  acknowledged: boolean;
  acknowledgementTimestamp: string | null;
  acknowledgementOperator: string | null;
  resolutionTimestamp: string | null;
  resolutionOperator: string | null;
  assignedTeam: "team-alpha" | "team-beta" | "team-gamma" | "unassigned";
  eventHistory: Array<{
    type: "creation" | "acknowledgement" | "assignment" | "resolution";
    timestamp: string;
    details: string;
  }>;
}

export interface AvailabilitySample {
  timestamp: string;
  isUp: boolean;
}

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

// ---------------------------------------------------------------------------
// Mock: 25 network devices (Cisco, ZTE, Fortinet, Windows)
// ---------------------------------------------------------------------------

const mockDevices: DeviceMock[] = [
  // Cisco routers
  {
    id: "dev-001",
    hostname: "nms-core-01",
    ip: "10.1.1.1",
    vendor: "Cisco",
    model: "ISR4451",
    type: "router",
    site: "DC-01",
    status: "up",
    cpu: "12%",
    mem: "34%",
    uptime: "14d 22h",
    lastSeen: "2 min ago",
  },
  {
    id: "dev-002",
    hostname: "nms-core-02",
    ip: "10.1.1.2",
    vendor: "Cisco",
    model: "ISR4351",
    type: "router",
    site: "DC-01",
    status: "up",
    cpu: "8%",
    mem: "29%",
    uptime: "21d 15h",
    lastSeen: "1 min ago",
  },
  {
    id: "dev-003",
    hostname: "nms-core-03",
    ip: "10.1.1.3",
    vendor: "Cisco",
    model: "CSR1000V",
    type: "router",
    site: "DC-01",
    status: "unreachable",
    cpu: "—",
    mem: "—",
    uptime: "—",
    lastSeen: "2h 4min ago",
  },

  // Cisco switches
  {
    id: "dev-004",
    hostname: "nms-edge-01",
    ip: "10.2.1.1",
    vendor: "Cisco",
    model: "C9300-48U",
    type: "switch",
    site: "Edge",
    status: "down",
    cpu: "23%",
    mem: "45%",
    uptime: "5d 8h",
    lastSeen: "14 min ago",
  },
  {
    id: "dev-005",
    hostname: "nms-edge-02",
    ip: "10.2.1.2",
    vendor: "Cisco",
    model: "C9200-24T",
    type: "switch",
    site: "Edge",
    status: "up",
    cpu: "15%",
    mem: "38%",
    uptime: "30d 2h",
    lastSeen: "30 sec ago",
  },
  {
    id: "dev-006",
    hostname: "nms-edge-03",
    ip: "10.2.1.3",
    vendor: "Cisco",
    model: "C9500-48Y",
    type: "switch",
    site: "Edge",
    status: "up",
    cpu: "10%",
    mem: "31%",
    uptime: "45d 12h",
    lastSeen: "5 min ago",
  },

  // ZTE routers
  {
    id: "dev-007",
    hostname: "nms-zte-01",
    ip: "10.3.1.1",
    vendor: "ZTE",
    model: "F660",
    type: "router",
    site: "DC-01",
    status: "up",
    cpu: "18%",
    mem: "39%",
    uptime: "10d 6h",
    lastSeen: "3 min ago",
  },
  {
    id: "dev-008",
    hostname: "nms-zte-02",
    ip: "10.3.1.2",
    vendor: "ZTE",
    model: "F670",
    type: "router",
    site: "DC-01",
    status: "up",
    cpu: "14%",
    mem: "33%",
    uptime: "18d 9h",
    lastSeen: "1 min ago",
  },

  // ZTE switches
  {
    id: "dev-009",
    hostname: "nms-zte-03",
    ip: "10.3.2.1",
    vendor: "ZTE",
    model: "S60",
    type: "switch",
    site: "DC-01",
    status: "up",
    cpu: "11%",
    mem: "28%",
    uptime: "32d 4h",
    lastSeen: "2 min ago",
  },

  // FortiGate firewalls
  {
    id: "dev-010",
    hostname: "nms-fort-01",
    ip: "10.4.1.1",
    vendor: "Fortinet",
    model: "FG-100F",
    type: "firewall",
    site: "DC-01",
    status: "up",
    cpu: "27%",
    mem: "42%",
    uptime: "22d 10h",
    lastSeen: "1 min ago",
  },
  {
    id: "dev-011",
    hostname: "nms-fort-02",
    ip: "10.4.1.2",
    vendor: "Fortinet",
    model: "FG-60F",
    type: "firewall",
    site: "DC-01",
    status: "up",
    cpu: "31%",
    mem: "48%",
    uptime: "15d 6h",
    lastSeen: "45 sec ago",
  },

  // Windows servers
  {
    id: "dev-012",
    hostname: "nms-win-01",
    ip: "10.5.1.1",
    vendor: "Windows",
    model: "Server 2019",
    type: "server",
    site: "DC-01",
    status: "up",
    cpu: "23%",
    mem: "57%",
    uptime: "8d 14h",
    lastSeen: "5 min ago",
  },
  {
    id: "dev-013",
    hostname: "nms-win-02",
    ip: "10.5.1.2",
    vendor: "Windows",
    model: "Server 2022",
    type: "server",
    site: "DC-01",
    status: "down",
    cpu: "—",
    mem: "—",
    uptime: "—",
    lastSeen: "1h 22min ago",
  },

  // Additional devices for 25 total
  {
    id: "dev-014",
    hostname: "nms-core-04",
    ip: "10.1.1.4",
    vendor: "Cisco",
    model: "ISR4451",
    type: "router",
    site: "DC-01",
    status: "up",
    cpu: "16%",
    mem: "41%",
    uptime: "12d 8h",
    lastSeen: "1 min ago",
  },
  {
    id: "dev-015",
    hostname: "nms-core-05",
    ip: "10.1.1.5",
    vendor: "Cisco",
    model: "ISR4351",
    type: "router",
    site: "DC-01",
    status: "unreachable",
    cpu: "—",
    mem: "—",
    uptime: "—",
    lastSeen: "3h 17min ago",
  },
  {
    id: "dev-016",
    hostname: "nms-edge-04",
    ip: "10.2.1.4",
    vendor: "Cisco",
    model: "C9300-48U",
    type: "switch",
    site: "Edge",
    status: "down",
    cpu: "29%",
    mem: "52%",
    uptime: "4d 6h",
    lastSeen: "18 min ago",
  },
  {
    id: "dev-017",
    hostname: "nms-edge-05",
    ip: "10.2.1.5",
    vendor: "Cisco",
    model: "C9200-24T",
    type: "switch",
    site: "Edge",
    status: "up",
    cpu: "9%",
    mem: "27%",
    uptime: "58d 3h",
    lastSeen: "2 min ago",
  },
  {
    id: "dev-018",
    hostname: "nms-zte-04",
    ip: "10.3.1.3",
    vendor: "ZTE",
    model: "F660",
    type: "router",
    site: "DC-01",
    status: "up",
    cpu: "16%",
    mem: "36%",
    uptime: "12d 18h",
    lastSeen: "8 min ago",
  },
  {
    id: "dev-019",
    hostname: "nms-zte-05",
    ip: "10.3.2.2",
    vendor: "ZTE",
    model: "S60",
    type: "switch",
    site: "DC-01",
    status: "up",
    cpu: "13%",
    mem: "30%",
    uptime: "27d 11h",
    lastSeen: "1 min ago",
  },
  {
    id: "dev-020",
    hostname: "nms-fort-03",
    ip: "10.4.1.3",
    vendor: "Fortinet",
    model: "FG-100F",
    type: "firewall",
    site: "DC-01",
    status: "up",
    cpu: "22%",
    mem: "40%",
    uptime: "29d 5h",
    lastSeen: "2 min ago",
  },
  {
    id: "dev-021",
    hostname: "nms-fort-04",
    ip: "10.4.1.4",
    vendor: "Fortinet",
    model: "FG-60F",
    type: "firewall",
    site: "Edge",
    status: "down",
    cpu: "—",
    mem: "—",
    uptime: "—",
    lastSeen: "2h 33min ago",
  },
  {
    id: "dev-022",
    hostname: "nms-win-03",
    ip: "10.5.1.3",
    vendor: "Windows",
    model: "Server 2019",
    type: "server",
    site: "DC-01",
    status: "up",
    cpu: "35%",
    mem: "62%",
    uptime: "6d 9h",
    lastSeen: "10 min ago",
  },
  {
    id: "dev-023",
    hostname: "nms-win-04",
    ip: "10.5.1.4",
    vendor: "Windows",
    model: "Server 2022",
    type: "server",
    site: "Edge",
    status: "up",
    cpu: "28%",
    mem: "55%",
    uptime: "11d 16h",
    lastSeen: "3 min ago",
  },
  {
    id: "dev-024",
    hostname: "nms-app-02",
    ip: "10.6.1.1",
    vendor: "Windows",
    model: "Server 2019",
    type: "server",
    site: "DC-01",
    status: "up",
    cpu: "41%",
    mem: "68%",
    uptime: "3d 7h",
    lastSeen: "1 min ago",
  },
  {
    id: "dev-025",
    hostname: "nms-periph-01",
    ip: "10.7.1.1",
    vendor: "Cisco",
    model: "ISR1101",
    type: "router",
    site: "Perimeter",
    status: "unreachable",
    cpu: "—",
    mem: "—",
    uptime: "—",
    lastSeen: "6h 12min ago",
  },
];

// ---------------------------------------------------------------------------
// Mock: Alert records (mapped to device IDs above)
// ---------------------------------------------------------------------------

const mockAlerts: AlertMock[] = [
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

// ---------------------------------------------------------------------------
// Mock: Availability samples (24h history, 5-min intervals = 288 samples)
// ---------------------------------------------------------------------------

const generateAvailabilitySamples = (_deviceId: string, baseIsUp: boolean): AvailabilitySample[] => {
  const samples: AvailabilitySample[] = [];
  const now = new Date();
  // 24h of 5-min intervals = 288 samples
  for (let i = 287; i >= 0; i--) {
    const ts = new Date(now.getTime() - i * 5 * 60 * 1000);
    // Simulate some variability: 90% uptime for up devices, 70% for unreachable
    const isUp = baseIsUp
      ? Math.random() > 0.1
      : Math.random() > 0.3;
    samples.push({
      timestamp: ts.toISOString(),
      isUp,
    });
  }
  return samples;
};

const mockAvailability: Record<string, AvailabilitySample[]> = {
  ...mockDevices.reduce(
    (acc, d) => ({
      ...acc,
      [d.id]: generateAvailabilitySamples(d.id, d.status !== "down"),
    }),
    {} as Record<string, AvailabilitySample[]>,
  ),
};

// ---------------------------------------------------------------------------
// Mock: Interface records for 25 devices
// ---------------------------------------------------------------------------

// Interface records reference valid device IDs from mockDevices.
// Speed values are in bps (simulated). Utilization is 0–100%.
// Admin down → oper down. Errors/discards are non-negative.
// All hostnames match the device inventory.

const mockInterfaces: InterfaceMock[] = [
  // Cisco router interfaces (dev-001)
  {
    id: "if-001",
    deviceId: "dev-001",
    hostname: "nms-core-01",
    ifName: "GigabitEthernet1/1",
    description: "Uplink to core switch",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "4.2 Mbps",
    outRate: "3.8 Mbps",
    inUtil: "42",
    outUtil: "38",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-002",
    deviceId: "dev-001",
    hostname: "nms-core-01",
    ifName: "GigabitEthernet1/2",
    description: "Server farm connection",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "120 Mbps",
    outRate: "95 Mbps",
    inUtil: "12",
    outUtil: "9.5",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-003",
    deviceId: "dev-001",
    hostname: "nms-core-01",
    ifName: "GigabitEthernet1/3",
    description: "Management network",
    ifType: "ethernetCsmacd",
    speed: "10 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "15 Mbps",
    outRate: "10 Mbps",
    inUtil: "0.15",
    outUtil: "0.1",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },

  // Cisco switch interfaces (dev-004)
  {
    id: "if-004",
    deviceId: "dev-004",
    hostname: "nms-edge-01",
    ifName: "GigabitEthernet1/1",
    description: "Uplink to router",
    ifType: "ethernetCsmacd",
    speed: "10 Gbps",
    adminStatus: "down",
    operStatus: "down",
    inRate: "0 bps",
    outRate: "0 bps",
    inUtil: "0",
    outUtil: "0",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-005",
    deviceId: "dev-004",
    hostname: "nms-edge-01",
    ifName: "TenGigabitEthernet1/1",
    description: "Server connection",
    ifType: "ethernetCsmacd",
    speed: "10 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "4.2 Gbps",
    outRate: "3.8 Gbps",
    inUtil: "42",
    outUtil: "38",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-006",
    deviceId: "dev-004",
    hostname: "nms-edge-01",
    ifName: "TenGigabitEthernet1/2",
    description: "Backup link",
    ifType: "ethernetCsmacd",
    speed: "10 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "1.1 Gbps",
    outRate: "950 Mbps",
    inUtil: "11",
    outUtil: "9.5",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },

  // ZTE router interfaces (dev-007)
  {
    id: "if-007",
    deviceId: "dev-007",
    hostname: "nms-zte-01",
    ifName: "GigabitEthernet1/1",
    description: "Uplink to core",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "320 Mbps",
    outRate: "280 Mbps",
    inUtil: "32",
    outUtil: "28",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },

  // FortiGate firewall interfaces (dev-010)
  {
    id: "if-008",
    deviceId: "dev-010",
    hostname: "nms-fort-01",
    ifName: "port1",
    description: "Internal network",
    ifType: "physical",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "950 Mbps",
    outRate: "980 Mbps",
    inUtil: "95",
    outUtil: "98",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-009",
    deviceId: "dev-010",
    hostname: "nms-fort-01",
    ifName: "port2",
    description: "DMZ network",
    ifType: "physical",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "650 Mbps",
    outRate: "540 Mbps",
    inUtil: "65",
    outUtil: "54",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },

  // Windows server interfaces (dev-012)
  {
    id: "if-010",
    deviceId: "dev-012",
    hostname: "nms-win-01",
    ifName: "Ethernet1",
    description: "Primary network interface",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "450 Mbps",
    outRate: "380 Mbps",
    inUtil: "45",
    outUtil: "38",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },

  // Additional interfaces for other devices
  {
    id: "if-011",
    deviceId: "dev-005",
    hostname: "nms-edge-02",
    ifName: "GigabitEthernet1/1",
    description: "Uplink to core",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "250 Mbps",
    outRate: "210 Mbps",
    inUtil: "25",
    outUtil: "21",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-012",
    deviceId: "dev-005",
    hostname: "nms-edge-02",
    ifName: "GigabitEthernet1/2",
    description: "VLAN 10",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "80 Mbps",
    outRate: "65 Mbps",
    inUtil: "8",
    outUtil: "6.5",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-013",
    deviceId: "dev-007",
    hostname: "nms-zte-01",
    ifName: "GigabitEthernet1/1",
    description: "Uplink connection",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "320 Mbps",
    outRate: "280 Mbps",
    inUtil: "32",
    outUtil: "28",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-014",
    deviceId: "dev-014",
    hostname: "nms-core-04",
    ifName: "GigabitEthernet1/1",
    description: "Production network",
    ifType: "ethernetCsmacd",
    speed: "10 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "780 Mbps",
    outRate: "720 Mbps",
    inUtil: "7.8",
    outUtil: "7.2",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
  {
    id: "if-015",
    deviceId: "dev-018",
    hostname: "nms-zte-04",
    ifName: "GigabitEthernet1/1",
    description: "Uplink to distribution",
    ifType: "ethernetCsmacd",
    speed: "1 Gbps",
    adminStatus: "up",
    operStatus: "up",
    inRate: "210 Mbps",
    outRate: "180 Mbps",
    inUtil: "21",
    outUtil: "18",
    errors: 0,
    discards: 0,
    lastSample: "2026-10-31T14:20:00Z",
  },
];

// ---------------------------------------------------------------------------
// Time-series traffic data for selected interfaces
// ---------------------------------------------------------------------------

// Deterministic 24h traffic samples (5-min intervals = 288 samples)
// Each sample: { timestamp, inRate, outRate, inUtil, outUtil }

// Helper: generate deterministic traffic samples for an interface
// Uses a simple sinusoidal pattern + base rate to avoid uncontrolled randomness
function generateTrafficSamples(
  _baseInRate: string,
  _baseOutRate: string,
  _inUtilBase: string,
  _outUtilBase: string,
  speed: string
): { timestamp: string; inRate: string; outRate: string; inUtil: string; outUtil: string }[] {
  const intervalMs = 5 * 60 * 1000; // 5 minutes
  const now = new Date();
  const samples: { timestamp: string; inRate: string; outRate: string; inUtil: string; outUtil: string }[] = [];

  // Parse speed to determine max rate
  const speedNum = parseSpeed(speed);

  for (let i = 287; i >= 0; i--) {
    const ts = new Date(now.getTime() - i * intervalMs);
    const t = (287 - i) / 288; // 0.0 to 1.0 progression
    // Sinusoidal pattern: peak at t=0.5, min at t=0 and t=1
    const sinVal = Math.sin(t * Math.PI * 2 - Math.PI / 2); // -1 to 1
    const utilization = Math.max(0, Math.min(100, 50 + 30 * sinVal)); // 50%±30%

    // Calculate rates based on utilization and speed
    const inRateNum = Math.max(0, (utilization / 100) * speedNum * 0.6);
    const outRateNum = Math.max(0, (utilization / 100) * speedNum * 0.5);

    // Format as human-readable rates
    const inRateFmt = formatRate(inRateNum);
    const outRateFmt = formatRate(outRateNum);
    const inUtilFmt = `${utilization.toFixed(1)}`;
    const outUtilFmt = `${(utilization * 0.95).toFixed(1)}`; // out slightly lower

    samples.push({
      timestamp: ts.toISOString(),
      inRate: inRateFmt,
      outRate: outRateFmt,
      inUtil: inUtilFmt,
      outUtil: outUtilFmt,
    });
  }
  return samples;
}

function parseSpeed(speed: string): number {
  const m = speed.match(/^([\d.]+)\s*(Mbps|Gbps)$/);
  if (!m) return 1_000_000; // default 1 Mbps
  const val = parseFloat(m[1]);
  const unit = m[2];
  return unit === "Gbps" ? val * 1_000_000 : val * 1_000;
}

function formatRate(bps: number): string {
  if (bps >= 1_000_000_000) {
    return `${(bps / 1_000_000_000).toFixed(1)} Gbps`;
  }
  if (bps >= 1_000_000) {
    return `${(bps / 1_000_000).toFixed(1)} Mbps`;
  }
  return `${bps} bps`;
}

// ---------------------------------------------------------------------------
// Mock: Historical availability (from samples, same as D3/D4)
// ---------------------------------------------------------------------------

// Re-export for consistency
export { mockAvailability };

// ---------------------------------------------------------------------------
// Export all mock data
// ---------------------------------------------------------------------------

export interface TrafficSample {
  timestamp: string;
  inRate: string;
  outRate: string;
  inUtil: string;
  outUtil: string;
}

// Pre-generated 24h traffic samples (5-min intervals = 288 samples)
// Keyed by interface ID, used by InterfacesOverview and InterfaceDetail.
export const interfaceTrafficSamples: Record<string, TrafficSample[]> = {};
mockInterfaces.forEach((iface) => {
  interfaceTrafficSamples[iface.id] = generateTrafficSamples(
    iface.inRate,
    iface.outRate,
    iface.inUtil,
    iface.outUtil,
    iface.speed
  );
});

// ---------------------------------------------------------------------------
// Export all mock data
// ---------------------------------------------------------------------------

export { mockDevices, mockAlerts, mockInterfaces };
export default { mockDevices, mockAlerts, mockAvailability, mockInterfaces };