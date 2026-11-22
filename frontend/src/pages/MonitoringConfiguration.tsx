import React, { useState } from "react";

interface MonitoringConfigProfile {
  id: string;
  name: string;
  protocol: "snmp-v2c" | "snmp-v3" | "icmp" | "wmi" | "winrm";
  status: "active" | "inactive" | "pending";
  pollingInterval: "30s" | "1m" | "5m" | "10m" | "15m";
  associatedDeviceCount: number;
  template?: string;
  lastUpdated: string;
  // SNMP v2c specific
  communityVersion?: "v2c";
  snmpPort?: number;
  // SNMP v3 specific (credentials never displayed in clear)
  authMode?: "none" | "md5" | "sha";
  privacyMode?: "none" | "aes" | "des";
  // ICMP specific
  probeInterval?: number;
  timeout?: number;
  retryCount?: number;
  // WMI/WinRM specific
  transportType?: "http" | "https" | "ntlm" | "negotiate";
  winPort?: number;
}

interface MonitoringTemplate {
  id: string;
  name: string;
  vendor: "Cisco" | "ZTE" | "Fortinet" | "Windows";
  protocol: "snmp-v2c" | "snmp-v3" | "icmp" | "wmi" | "winrm";
  pollingInterval: "30s" | "1m" | "5m" | "10m" | "15m";
  metricCategories: string[];
  supportedCapabilities: string[];
}

interface DeviceMonitoringAssignment {
  deviceId: string;
  hostname: string;
  monitoringMethod: "snmp-v2c" | "snmp-v3" | "icmp" | "wmi" | "winrm" | "performance";
  assignedProfile: string;
  status: "configured" | "pending" | "unsaved-demo";
}

// ---- Mock: Monitoring configuration profiles ----
const mockMonitoringConfigs: MonitoringConfigProfile[] = [
  {
    id: "snmp-v2c-dc01",
    name: "SNMP v2c - DC01",
    protocol: "snmp-v2c",
    status: "active",
    pollingInterval: "5m",
    associatedDeviceCount: 12,
    template: "Cisco Router Standard",
    lastUpdated: "2026-10-31T14:00:00Z",
    communityVersion: "v2c",
    snmpPort: 161,
  },
  {
    id: "snmp-v2c-edge",
    name: "SNMP v2c - Edge",
    protocol: "snmp-v2c",
    status: "active",
    pollingInterval: "10m",
    associatedDeviceCount: 8,
    template: "Cisco Switch Standard",
    lastUpdated: "2026-10-31T13:55:00Z",
    communityVersion: "v2c",
    snmpPort: 161,
  },
  {
    id: "snmp-v3-core",
    name: "SNMP v3 - Core",
    protocol: "snmp-v3",
    status: "active",
    pollingInterval: "5m",
    associatedDeviceCount: 7,
    template: "Cisco Router Standard",
    lastUpdated: "2026-10-31T14:05:00Z",
    authMode: "sha",
    privacyMode: "aes",
  },
  {
    id: "snmp-v3-fort",
    name: "SNMP v3 - FortiGate",
    protocol: "snmp-v3",
    status: "inactive",
    pollingInterval: "10m",
    associatedDeviceCount: 3,
    template: "FortiGate Firewall Standard",
    lastUpdated: "2026-10-31T13:30:00Z",
    authMode: "none",
    privacyMode: "none",
  },
  {
    id: "icmp-monitor",
    name: "ICMP Availability",
    protocol: "icmp",
    status: "active",
    pollingInterval: "30s",
    associatedDeviceCount: 25,
    lastUpdated: "2026-10-31T14:10:00Z",
    probeInterval: 30,
    timeout: 3000,
    retryCount: 3,
  },
  {
    id: "wmi-core",
    name: "WMI - Core Windows",
    protocol: "wmi",
    status: "active",
    pollingInterval: "5m",
    associatedDeviceCount: 3,
    template: "Windows Server Standard",
    lastUpdated: "2026-10-31T13:45:00Z",
    transportType: "https",
    winPort: 5986,
  },
  {
    id: "winrm-edge",
    name: "WinRM - Edge Windows",
    protocol: "winrm",
    status: "pending",
    pollingInterval: "10m",
    associatedDeviceCount: 2,
    template: "Windows Server Standard",
    lastUpdated: "2026-10-31T13:20:00Z",
    transportType: "http",
    winPort: 5985,
  },
];

// ---- Mock: Monitoring templates ----
const mockTemplates: MonitoringTemplate[] = [
  {
    id: "template-cisco-router",
    name: "Cisco Router Standard",
    vendor: "Cisco",
    protocol: "snmp-v2c",
    pollingInterval: "5m",
    metricCategories: ["cpu", "memory", "interface", "temperature", "process"],
    supportedCapabilities: ["interface-counters", "cpu-utilization", "memory-utilization", "disk-io", "event-log"],
  },
  {
    id: "template-cisco-switch",
    name: "Cisco Switch Standard",
    vendor: "Cisco",
    protocol: "snmp-v2c",
    pollingInterval: "5m",
    metricCategories: ["cpu", "memory", "interface", "power", "temperature"],
    supportedCapabilities: ["interface-counters", "port-utilization", "power-consumption", "poe-status"],
  },
  {
    id: "template-fortigate",
    name: "FortiGate Firewall Standard",
    vendor: "Fortinet",
    protocol: "snmp-v3",
    pollingInterval: "10m",
    metricCategories: ["cpu", "memory", "interface", "disk", "vpn"],
    supportedCapabilities: ["interface-counters", "cpu-utilization", "memory-utilization", "disk-io", "vpn-status"],
  },
  {
    id: "template-zte",
    name: "ZTE Network Device Standard",
    vendor: "ZTE",
    protocol: "snmp-v2c",
    pollingInterval: "5m",
    metricCategories: ["cpu", "memory", "interface", "temperature"],
    supportedCapabilities: ["interface-counters", "cpu-utilization", "memory-utilization", "temperature-sensor"],
  },
  {
    id: "template-windows-server",
    name: "Windows Server Standard",
    vendor: "Windows",
    protocol: "wmi",
    pollingInterval: "5m",
    metricCategories: ["cpu", "memory", "disk", "network", "services", "eventlog"],
    supportedCapabilities: ["cpu-utilization", "memory-utilization", "disk-health", "network-io", "service-status", "eventlog-tail"],
  },
];

// ---- Mock: Device monitoring assignments ----
const mockDeviceAssignments: DeviceMonitoringAssignment[] = [
  { deviceId: "dev-001", hostname: "nms-core-01", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Router Standard", status: "configured" },
  { deviceId: "dev-002", hostname: "nms-core-02", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Router Standard", status: "configured" },
  { deviceId: "dev-003", hostname: "nms-core-03", monitoringMethod: "icmp", assignedProfile: "ICMP Availability", status: "configured" },
  { deviceId: "dev-004", hostname: "nms-edge-01", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Switch Standard", status: "configured" },
  { deviceId: "dev-005", hostname: "nms-edge-02", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Switch Standard", status: "configured" },
  { deviceId: "dev-006", hostname: "nms-edge-03", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Switch Standard", status: "configured" },
  { deviceId: "dev-007", hostname: "nms-zte-01", monitoringMethod: "snmp-v2c", assignedProfile: "ZTE Network Device Standard", status: "configured" },
  { deviceId: "dev-008", hostname: "nms-zte-02", monitoringMethod: "snmp-v2c", assignedProfile: "ZTE Network Device Standard", status: "configured" },
  { deviceId: "dev-009", hostname: "nms-zte-03", monitoringMethod: "performance", assignedProfile: "High CPU utilization", status: "configured" },
  { deviceId: "dev-010", hostname: "nms-fort-01", monitoringMethod: "snmp-v3", assignedProfile: "SNMP v3 - FortiGate", status: "configured" },
  { deviceId: "dev-011", hostname: "nms-fort-02", monitoringMethod: "snmp-v3", assignedProfile: "SNMP v3 - FortiGate", status: "configured" },
  { deviceId: "dev-012", hostname: "nms-win-01", monitoringMethod: "wmi", assignedProfile: "WMI - Core Windows", status: "configured" },
  { deviceId: "dev-013", hostname: "nms-win-02", monitoringMethod: "icmp", assignedProfile: "ICMP Availability", status: "configured" },
  { deviceId: "dev-014", hostname: "nms-core-04", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Router Standard", status: "configured" },
  { deviceId: "dev-015", hostname: "nms-core-05", monitoringMethod: "icmp", assignedProfile: "ICMP Availability", status: "unsaved-demo" },
  { deviceId: "dev-016", hostname: "nms-edge-04", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Switch Standard", status: "configured" },
  { deviceId: "dev-017", hostname: "nms-edge-05", monitoringMethod: "snmp-v2c", assignedProfile: "Cisco Switch Standard", status: "configured" },
  { deviceId: "dev-018", hostname: "nms-zte-04", monitoringMethod: "snmp-v2c", assignedProfile: "ZTE Network Device Standard", status: "configured" },
  { deviceId: "dev-019", hostname: "nms-zte-05", monitoringMethod: "snmp-v2c", assignedProfile: "ZTE Network Device Standard", status: "configured" },
  { deviceId: "dev-020", hostname: "nms-fort-03", monitoringMethod: "snmp-v3", assignedProfile: "SNMP v3 - FortiGate", status: "configured" },
  { deviceId: "dev-021", hostname: "nms-fort-04", monitoringMethod: "snmp-v3", assignedProfile: "SNMP v3 - FortiGate", status: "configured" },
  { deviceId: "dev-022", hostname: "nms-win-03", monitoringMethod: "wmi", assignedProfile: "Windows Server Standard", status: "configured" },
  { deviceId: "dev-023", hostname: "nms-win-04", monitoringMethod: "wmi", assignedProfile: "Windows Server Standard", status: "configured" },
  { deviceId: "dev-024", hostname: "nms-app-02", monitoringMethod: "icmp", assignedProfile: "ICMP Availability", status: "configured" },
  { deviceId: "dev-025", hostname: "nms-periph-01", monitoringMethod: "icmp", assignedProfile: "ICMP Availability", status: "configured" },
];

// ---- Helper: format polling interval ----
function formatPollingInterval(interval: string): string {
  return interval;
}

// ---- Monitoring Configuration component ----
const MonitoringConfiguration: React.FC = () => {
  const [searchTerm, setSearchTerm] = useState("");
  const [selectedProtocol, setSelectedProtocol] = useState<string | "">("");
  const [selectedStatus, setSelectedStatus] = useState<string | "">("");
  const [sortBy, setSortBy] = useState<"profileName" | "protocol" | "deviceCount" | "lastUpdated">("profileName");
  const [sortDesc, setSortDesc] = useState(false);
  const pageSize = 10;
  const [currentPage, setCurrentPage] = useState(1);

  const filteredConfigs = mockMonitoringConfigs.filter((cfg) => {
    const matchesSearch = !searchTerm || cfg.name.toLowerCase().includes(searchTerm.toLowerCase());
    const matchesProtocol = !selectedProtocol || cfg.protocol === selectedProtocol;
    const matchesStatus = !selectedStatus || cfg.status === selectedStatus;
    return matchesSearch && matchesProtocol && matchesStatus;
  });

  const total = filteredConfigs.length;
  const start = (currentPage - 1) * pageSize;
  const end = start + pageSize;
  const pageConfigs = filteredConfigs.slice(start, end);

  // Sort configs
  const sortedConfigs = [...pageConfigs].sort((a, b) => {
    let aVal: any, bVal: any;
    switch (sortBy) {
      case "profileName":
        aVal = a.name; bVal = b.name; break;
      case "protocol":
        aVal = a.protocol; bVal = b.protocol; break;
      case "deviceCount":
        aVal = a.associatedDeviceCount; bVal = b.associatedDeviceCount; break;
      case "lastUpdated":
        aVal = a.lastUpdated; bVal = b.lastUpdated; break;
      default:
        aVal = a.name; bVal = b.name;
    }
    if (typeof aVal === "string" && typeof bVal === "string") {
      const comparison = aVal.localeCompare(bVal);
      return sortDesc ? comparison * -1 : comparison;
    }
    return sortDesc ? (aVal > bVal ? -1 : 1) : (aVal > bVal ? 1 : -1);
  });

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  // Device vendor counts for overview
  const snmpV2cDeviceCount = mockDeviceAssignments.filter((a) => a.monitoringMethod === "snmp-v2c").length;
  const snmpV3DeviceCount = mockDeviceAssignments.filter((a) => a.monitoringMethod === "snmp-v3").length;
  const icmpDeviceCount = mockDeviceAssignments.filter((a) => a.monitoringMethod === "icmp").length;
  const wmiDeviceCount = mockDeviceAssignments.filter((a) => a.monitoringMethod === "wmi").length;
  const winrmDeviceCount = mockDeviceAssignments.filter((a) => a.monitoringMethod === "winrm").length;
  const performanceDeviceCount = mockDeviceAssignments.filter((a) => a.monitoringMethod === "performance").length;

  return (
    <section aria-label="Monitoring configuration">
      <h2>Monitoring Configuration</h2>

      {/* Overview Summary Cards */}
      <div className="section" aria-label="Monitoring overview">
        <h3>Monitoring Overview</h3>
        <div className="summary-grid">
          <div className="summary-card">
            <div className="summary-value">{mockDeviceAssignments.length}</div>
            <div className="summary-label">Total Monitored Devices</div>
          </div>
          <div className="summary-card">
            <div className="summary-value summary-up">{snmpV2cDeviceCount}</div>
            <div className="summary-label">Devices Using SNMP v2c</div>
          </div>
          <div className="summary-card">
            <div className="summary-value summary-up">{snmpV3DeviceCount}</div>
            <div className="summary-label">Devices Using SNMP v3</div>
          </div>
          <div className="summary-card">
            <div className="summary-value summary-up">{icmpDeviceCount}</div>
            <div className="summary-label">Devices Using ICMP</div>
          </div>
          <div className="summary-card">
            <div className="summary-value summary-up">{wmiDeviceCount}</div>
            <div className="summary-label">Windows (WMI via CIM over WS-Management)</div>
          </div>
          <div className="summary-card">
            <div className="summary-value summary-up">{winrmDeviceCount}</div>
            <div className="summary-label">Windows (WinRM remoting profile)</div>
          </div>
          <div className="summary-card">
            <div className="summary-value summary-up">{performanceDeviceCount}</div>
            <div className="summary-label">Performance (special assignment)</div>
          </div>
          <div className="summary-card">
            <div className="summary-value">{total}</div>
            <div className="summary-label">Monitoring Profiles</div>
          </div>
        </div>
      </div>

      {/* SNMP v2c Profiles */}
      <div className="section" aria-label="SNMP v2c profiles">
        <h3>SNMP v2c Profiles</h3>
        <p>
          Credential provisioning is not available in this demo. Secure credential management requires a separately approved backend security design.
        </p>
        <p>
          Protocol version: v2c | Port: 161 (default) | Community strings are not stored or displayed.
        </p>
        {selectedProtocol === "snmp-v2c" || selectedProtocol === "" ? (
          <div className="profile-inventory">
            <table>
              <thead>
                <tr>
                  <th>Profile Name</th>
                  <th>Associated Devices</th>
                  <th>Polling Interval</th>
                  <th>Template</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {sortedConfigs
                  .filter((c) => c.protocol === "snmp-v2c")
                  .map((cfg) => (
                    <tr key={cfg.id}>
                      <td>{cfg.name}</td>
                      <td>{cfg.associatedDeviceCount}</td>
                      <td>{formatPollingInterval(cfg.pollingInterval)}</td>
                      <td>{cfg.template || "—"}</td>
                      <td>
                        <span
                          className={`status-badge status-${cfg.status}`}
                          title={cfg.status}
                        >
                          {cfg.status}
                        </span>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {/* SNMP v3 Profiles */}
      <div className="section" aria-label="SNMP v3 profiles">
        <h3>SNMP v3 Profiles</h3>
        <p>
          Credential provisioning is not available in this demo. Secure credential management requires a separately approved backend security design.
        </p>
        <p>
          Authentication mode and privacy mode are configured per-profile. Usernames, authentication passwords, and privacy passwords are never displayed in the UI.
        </p>
        {selectedProtocol === "snmp-v3" || selectedProtocol === "" ? (
          <div className="profile-inventory">
            <table>
              <thead>
                <tr>
                  <th>Profile Name</th>
                  <th>Associated Devices</th>
                  <th>Polling Interval</th>
                  <th>Auth Mode</th>
                  <th>Privacy Mode</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {sortedConfigs
                  .filter((c) => c.protocol === "snmp-v3")
                  .map((cfg) => (
                    <tr key={cfg.id}>
                      <td>{cfg.name}</td>
                      <td>{cfg.associatedDeviceCount}</td>
                      <td>{formatPollingInterval(cfg.pollingInterval)}</td>
                      <td>
                        {cfg.authMode || "—"}
                      </td>
                      <td>
                        {cfg.privacyMode || "—"}
                      </td>
                      <td>
                        <span
                          className={`status-badge status-${cfg.status}`}
                          title={cfg.status}
                        >
                          {cfg.status}
                        </span>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {/* ICMP Profiles */}
      <div className="section" aria-label="ICMP profiles">
        <h3>ICMP Profiles</h3>
        {selectedProtocol === "icmp" || selectedProtocol === "" ? (
          <div className="profile-inventory">
            <table>
              <thead>
                <tr>
                  <th>Profile Name</th>
                  <th>Associated Devices</th>
                  <th>Probe Interval (s)</th>
                  <th>Timeout (ms)</th>
                  <th>Retry Count</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {sortedConfigs
                  .filter((c) => c.protocol === "icmp")
                  .map((cfg) => (
                    <tr key={cfg.id}>
                      <td>{cfg.name}</td>
                      <td>{cfg.associatedDeviceCount}</td>
                      <td>{cfg.probeInterval || "—"}</td>
                      <td>{cfg.timeout || "—"}</td>
                      <td>{cfg.retryCount || "—"}</td>
                      <td>
                        <span
                          className={`status-badge status-${cfg.status}`}
                          title={cfg.status}
                        >
                          {cfg.status}
                        </span>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {/* Windows WMI/CIM over WS-Management Profiles */}
      <div className="section" aria-label="WMI/CIM over WS-Management profiles">
        <h3>Windows WMI/CIM over WS-Management</h3>
        {selectedProtocol === "wmi" || selectedProtocol === "" ? (
          <div className="profile-inventory">
            <table>
              <thead>
                <tr>
                  <th>Profile Name</th>
                  <th>Associated Devices</th>
                  <th>Polling Interval</th>
                  <th>Transport</th>
                  <th>Port</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {sortedConfigs
                  .filter((c) => c.protocol === "wmi")
                  .map((cfg) => (
                    <tr key={cfg.id}>
                      <td>{cfg.name}</td>
                      <td>{cfg.associatedDeviceCount}</td>
                      <td>{formatPollingInterval(cfg.pollingInterval)}</td>
                      <td>{cfg.transportType || "—"}</td>
                      <td>{cfg.winPort || "—"}</td>
                      <td>
                        <span
                          className={`status-badge status-${cfg.status}`}
                          title={cfg.status}
                        >
                          {cfg.status}
                        </span>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      <p className="profile-desc">
        Transport: WS-Management protocol over WinRM HTTPS (port 5986). WMI access on
        Windows commonly uses this CIM (Common Information Model) transport for provider
        operations. This profile configures the WinRM service with HTTPS security. The
        monitoring method is WMI; the transport mechanism is WinRM over HTTPS; the security
        configuration is HTTPS on port 5986.
      </p>
      {/* Windows WinRM Remoting Profiles */}
      <div className="section" aria-label="WinRM remoting profiles">
        <h3>Windows WinRM Remoting</h3>
        {selectedProtocol === "winrm" || selectedProtocol === "" ? (
          <div className="profile-inventory">
            <table>
              <thead>
                <tr>
                  <th>Profile Name</th>
                  <th>Associated Devices</th>
                  <th>Polling Interval</th>
                  <th>Transport</th>
                  <th>Port</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {sortedConfigs
                  .filter((c) => c.protocol === "winrm")
                  .map((cfg) => (
                    <tr key={cfg.id}>
                      <td>{cfg.name}</td>
                      <td>{cfg.associatedDeviceCount}</td>
                      <td>{formatPollingInterval(cfg.pollingInterval)}</td>
                      <td>{cfg.transportType || "—"}</td>
                      <td>{cfg.winPort || "—"}</td>
                      <td>
                        <span
                          className={`status-badge status-${cfg.status}`}
                          title={cfg.status}
                        >
                          {cfg.status}
                        </span>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      <p className="profile-desc">
        Transport: WinRM over HTTP (port 5985). WinRM (Windows Remote Management) is a
        transport mechanism that can carry CIM over WS-Management or PowerShell Remoting.
        This profile configures the WinRM service endpoint. The monitoring method is WinRM;
        the transport mechanism is WinRM over HTTP; the security configuration is HTTP on
        port 5985. This is not a separate monitoring data source but a remoting transport.
      </p>
      {/* Monitoring Templates */}
      <div className="section" aria-label="Monitoring templates">
        <h3>Monitoring Templates</h3>
        <p>
          Deterministic templates consistent with existing mock device vendor types. Templates define protocol, polling interval, and supported metric categories — not real credential values.
        </p>
        <table>
          <thead>
            <tr>
              <th>Template Name</th>
              <th>Vendor</th>
              <th>Protocol</th>
              <th>Polling Interval</th>
              <th>Metric Categories</th>
              <th>Supported Capabilities</th>
            </tr>
          </thead>
          <tbody>
            {mockTemplates.map((tmpl) => (
              <tr key={tmpl.id}>
                <td>{tmpl.name}</td>
                <td>{tmpl.vendor}</td>
                <td>{tmpl.protocol}</td>
                <td>{formatPollingInterval(tmpl.pollingInterval)}</td>
                <td>{tmpl.metricCategories.join(", ")}</td>
                <td>{tmpl.supportedCapabilities.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Configuration Inventory */}
      <div className="section" aria-label="Configuration inventory">
        <h3>Configuration Inventory</h3>

        {/* Filters */}
        <div className="interface-filters">
          <input
            type="text"
            placeholder="Search profiles by name…"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            aria-label="Search monitoring profiles"
          />
          <select
            value={selectedProtocol ?? "All"}
            onChange={(e) => setSelectedProtocol(e.target.value)}
            aria-label="Filter by protocol">
            <option value="">All Protocols</option>
            <option value="snmp-v2c">SNMP v2c</option>
            <option value="snmp-v3">SNMP v3</option>
            <option value="icmp">ICMP</option>
            <option value="wmi">WMI</option>
            <option value="winrm">WinRM</option>
          </select>
          <select
            value={selectedStatus ?? "All"}
            onChange={(e) => setSelectedStatus(e.target.value)}
            aria-label="Filter by status">
            <option value="">All Statuses</option>
            <option value="active">Active</option>
            <option value="inactive">Inactive</option>
            <option value="pending">Pending</option>
          </select>
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as any)}
            aria-label="Sort by">
            <option value="profileName">Profile Name</option>
            <option value="protocol">Protocol</option>
            <option value="deviceCount">Associated Devices</option>
            <option value="lastUpdated">Last Updated</option>
          </select>
          <select
            value={sortDesc ? "desc" : "asc"}
            onChange={(e) => setSortDesc(e.target.value === "desc")}
            aria-label="Sort direction">
            <option value="asc">Ascending</option>
            <option value="desc">Descending</option>
          </select>
        </div>

        {/* Inventory table */}
        <div className="section">
          <h3>Monitoring Profiles ({total} of {mockMonitoringConfigs.length})</h3>
          <table>
            <thead>
              <tr>
                <th
                  onClick={() => setSortBy("profileName")}
                  style={{ cursor: "pointer" }}
                >
                  Profile Name
                  <span style={{ marginLeft: "4px" }}>
                    {sortBy === "profileName" ? (sortDesc ? "▼" : "▲") : ""}
                  </span>
                </th>
                <th onClick={() => setSortBy("protocol")} style={{ cursor: "pointer" }}>
                  Protocol
                </th>
                <th onClick={() => setSortBy("deviceCount")} style={{ cursor: "pointer" }}>
                  Associated Devices
                </th>
                <th onClick={() => setSortBy("lastUpdated")} style={{ cursor: "pointer" }}>
                  Last Updated
                </th>
                <th style={{ width: "120px" }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {sortedConfigs.map((cfg) => (
                <tr key={cfg.id}>
                  <td>{cfg.name}</td>
                  <td>{cfg.protocol}</td>
                  <td>{cfg.associatedDeviceCount}</td>
                  <td>{formatPollingInterval(cfg.pollingInterval)}</td>
                  <td>{cfg.lastUpdated}</td>
                  <td>
                    <button
                      aria-label={`View profile ${cfg.id}`}
                    >
                      View
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {/* Pagination */}
          {total > pageSize && (
            <div className="section" aria-label="Pagination">
              <h3>Pagination</h3>
              <div>
                <button
                  onClick={() => setCurrentPage(Math.max(1, currentPage - 1))}
                  disabled={currentPage === 1}
                  aria-label="Previous page"
                >
                  ← Prev
                </button>
                <span>
                  Page {currentPage} of {totalPages}
                </span>
                <button
                  onClick={() => setCurrentPage(Math.min(currentPage + 1, totalPages))}
                  disabled={currentPage >= totalPages}
                  aria-label="Next page"
                >
                  Next →
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Device Monitoring Assignment */}
      <div className="section" aria-label="Device monitoring assignment">
        <h3>Device Monitoring Assignment</h3>
        <p>
          Each mock device is assigned a monitoring method. This assignment is read-only
          in the demo and labelled per-assignment.
        </p>
        <table>
          <thead>
            <tr>
              <th>Device</th>
              <th>Monitoring Method</th>
              <th>Assigned Profile</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {mockDeviceAssignments.map((assignment) => (
              <tr key={assignment.deviceId}>
                <td>{assignment.hostname}</td>
                <td>{assignment.monitoringMethod}</td>
                <td>{assignment.assignedProfile}</td>
                <td>
                  <span
                    className={`status-badge status-${assignment.status}`}
                    title={assignment.status}
                  >
                    {assignment.status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="demo-caption">
          {"Assignment status labels: "}
          {"configured"} = demo-configured profile | {"pending"} = profile pending setup | {"unsaved-demo"} = demo-only change, resets on page reload
        </p>
      </div>

      {/* Polling Interval Reference */}
      <div className="section" aria-label="Polling interval reference">
        <h3>Polling Interval Reference</h3>
        <p>
          The following intervals are configured demo values. They illustrate common
          monitoring polling frequencies and do not create real schedulers, timers, or
          background workers.
        </p>
        <ul>
          <li>30 seconds — high-frequency availability probing</li>
          <li>1 minute — standard polling interval</li>
          <li>5 minutes — default monitoring interval</li>
          <li>10 minutes — low-frequency summary polling</li>
          <li>15 minutes — reduced-interval summary polling</li>
        </ul>
        <p>
          No real polling jobs, schedulers, or timers are created. These values are illustrative only.
        </p>
      </div>

      {/* Credential Security Warning */}
      <div className="section" aria-label="Credential security">
        <h3>Credential Security</h3>
        <p>
          Credential provisioning is not available in this demo. Secure credential
          management requires a separately approved backend security design.
        </p>
        <p>
          Do not attempt to enter, store, or transmit real SNMP community strings,
          SNMP authentication/privacy credentials, Windows usernames or passwords, or
          SSH keys through this interface.
        </p>
        <p>
          All credential fields are represented only by placeholder references. No
          secrets are stored in frontend state, browser storage, mock files, or source
          code.
        </p>
      </div>
    </section>
  );
};

export default MonitoringConfiguration;