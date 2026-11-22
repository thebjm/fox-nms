import React from "react";
import { mockDevices, mockInterfaces, interfaceTrafficSamples } from "../mocks";
import { InterfaceMock } from "../mocks";

type SortKey =
  | "hostname"
  | "ifName"
  | "speed"
  | "status"
  | "inUtil"
  | "outUtil"
  | "errors"
  | "discards";

const totalInterfaces = mockInterfaces.length;
const administrativelyDisabled = mockInterfaces.filter((i) => i.adminStatus === "down").length;
const down = mockInterfaces.filter((i) => i.adminStatus === "up" && i.operStatus === "down").length;
const operational = mockInterfaces.filter((i) => i.adminStatus === "up" && i.operStatus === "up").length;
const interfacesWithErrors = mockInterfaces.filter((i) => i.errors > 0).length;
const highUtilIntfs = mockInterfaces.filter((i) => parseFloat(i.inUtil) > 80 || parseFloat(i.outUtil) > 80).length;

function applyInterfaceFilters(
  searchTerm: string,
  deviceFilter: string | null,
  vendorFilter: string | null,
  statusFilter: string | null,
  utilFilter: string | null,
): InterfaceMock[] {
  let result = [...mockInterfaces];
  if (searchTerm) {
    const term = searchTerm.toLowerCase();
    result = result.filter(i => i.hostname.toLowerCase().includes(term) || i.ifName.toLowerCase().includes(term) || i.description.toLowerCase().includes(term));
  }
  if (deviceFilter) { result = result.filter(i => i.deviceId === deviceFilter); }
  if (vendorFilter) {
    result = result.filter(i => {
      const device = mockDevices.find(d => d.id === i.deviceId);
      return device && device.vendor === vendorFilter;
    });
  }
  if (statusFilter) { result = result.filter(i => i.operStatus === statusFilter); }
  if (utilFilter) {
    const threshold = parseFloat(utilFilter);
    result = result.filter(i => parseFloat(i.inUtil) >= threshold || parseFloat(i.outUtil) >= threshold);
  }
  return result;
}

function sortInterfaces(interfaces: InterfaceMock[], sortBy: SortKey, sortDesc: boolean): InterfaceMock[] {
  const comparators: Record<SortKey, (a: InterfaceMock, b: InterfaceMock) => number> = {
    hostname: (a, b) => a.hostname.localeCompare(b.hostname),
    ifName: (a, b) => a.ifName.localeCompare(b.ifName),
    speed: (a, b) => parseFloat(a.speed) - parseFloat(b.speed),
    status: (a, b) => mapOperStatus(a.operStatus) > mapOperStatus(b.operStatus) ? 1 : -1,
    inUtil: (a, b) => parseFloat(a.inUtil) - parseFloat(b.inUtil),
    outUtil: (a, b) => parseFloat(a.outUtil) - parseFloat(b.outUtil),
    errors: (a, b) => a.errors - b.errors,
    discards: (a, b) => a.discards - b.discards,
  };
  const compare = comparators[sortBy] || comparators.hostname;
  const result = [...interfaces].sort(compare);
  return sortDesc ? result.reverse() : result;
}

const trafficChartPaths: Record<string, { inbound: string; outbound: string }> = {};
mockInterfaces.forEach((iface) => {
  const samples = interfaceTrafficSamples[iface.id] || [];
  if (samples.length === 0) return;
  const sampleCount = samples.length;
  const margin = { top: 20, right: 40, bottom: 50, left: 50 };
  const chartWidth = 800 - margin.left - margin.right;
  const chartHeight = 400 - margin.top - margin.bottom;
  const x = (i: number) => margin.left + (i / Math.max(1, sampleCount - 1)) * chartWidth;
  const y = (util: number) => margin.top + ((100 - util) / 100) * chartHeight;
  const buildPath = (utils: number[]) => {
    const points = utils.map((u, i) => [x(i), y(u)]);
    const flat = points.flat();
    return `M${flat.join(" L")}`;
  };
  const inboundUtils = samples.map((s) => parseFloat(s.inUtil)).map((u) => Math.max(0, Math.min(100, u)));
  const outboundUtils = samples.map((s) => parseFloat(s.outUtil)).map((u) => Math.max(0, Math.min(100, u)));
  trafficChartPaths[iface.id] = { inbound: buildPath(inboundUtils), outbound: buildPath(outboundUtils) };
});

const InterfacesOverview = () => {
  const [searchTerm, setSearchTerm] = React.useState("");
  const [deviceFilter, setDeviceFilter] = React.useState<string | null>(null);
  const [vendorFilter, setVendorFilter] = React.useState<string | null>(null);
  const [statusFilter, setStatusFilter] = React.useState<string | null>(null);
  const [utilFilter, setUtilFilter] = React.useState<string | null>(null);
  const [sortBy, setSortBy] = React.useState<SortKey>("hostname");
  const [sortDesc, setSortDesc] = React.useState(false);

  const filtered = applyInterfaceFilters(searchTerm, deviceFilter, vendorFilter, statusFilter, utilFilter);
  const sorted = sortInterfaces(filtered, sortBy, sortDesc);
  const [selectedIfaceId, setSelectedIfaceId] = React.useState<string | null>(null);
  const trafficSamples = selectedIfaceId ? interfaceTrafficSamples[selectedIfaceId] || [] : [];

  // Traffic chart calculations - OUTSIDE JSX
  const sampleCount = trafficSamples.length;
  const margin = { top: 20, right: 40, bottom: 50, left: 50 };
  const chartWidth = 800 - margin.left - margin.right;
  const chartHeight = 400 - margin.top - margin.bottom;
  const x = (i: number) => margin.left + (i / Math.max(1, sampleCount - 1)) * chartWidth;
  const y = (util: number) => margin.top + ((100 - util) / 100) * chartHeight;
  const tickStep = Math.max(1, Math.floor(sampleCount / 12));
  const xAxisTicks = Array.from(
    { length: Math.ceil(sampleCount / tickStep) },
    (_, i) => i * tickStep,
  );
  const yTickValues = [0, 20, 40, 60, 80, 100];

  return (
    <section className="dashboard-overview" aria-label="Interfaces overview">
      <h2>Interfaces</h2>
      <div className="summary-grid">
        <div className="summary-card"><div className="summary-value">{totalInterfaces}</div><div className="summary-label">Total Interfaces</div></div>
        <div className="summary-card"><div className="summary-value summary-up">{operational}</div><div className="summary-label">Operational</div></div>
        <div className="summary-card"><div className="summary-value summary-down">{down}</div><div className="summary-label">Down</div></div>
        <div className="summary-card"><div className="summary-value">{administrativelyDisabled}</div><div className="summary-label">Admin Disabled</div></div>
        <div className="summary-card"><div className="summary-value">{interfacesWithErrors}</div><div className="summary-label">With Errors</div></div>
        <div className="summary-card"><div className="summary-value">{highUtilIntfs}</div><div className="summary-label">High Utilization {">"}80%</div></div>
      </div>
      <div className="section" aria-label="Interface inventory">
        <h3>Interface Inventory</h3>
        <div className="interface-filters">
          <input placeholder="Search hostname, interface, or description…" value={searchTerm} onChange={(e) => setSearchTerm(e.target.value)} aria-label="Search interfaces" />
          <select value={deviceFilter ?? "All"} onChange={(e) => setDeviceFilter(e.target.value)} aria-label="Filter by device">
            <option value="">All Devices</option>{mockDevices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
          </select>
          <select value={vendorFilter ?? "All"} onChange={(e) => setVendorFilter(e.target.value)} aria-label="Filter by vendor">
            <option value="">All Vendors</option><option value="Cisco">Cisco</option><option value="ZTE">ZTE</option><option value="Fortinet">Fortinet</option><option value="Windows">Windows</option>
          </select>
          <select value={statusFilter ?? "All"} onChange={(e) => setStatusFilter(e.target.value)} aria-label="Filter by status">
            <option value="">All Statuses</option><option value="up">Operational Up</option><option value="down">Down</option>
          </select>
          <select value={utilFilter ?? "All"} onChange={(e) => setUtilFilter(e.target.value)} aria-label="Filter by utilization threshold">
            <option value="">All Utilization</option><option value="80">Above 80%</option><option value="90">Above 90%</option>
          </select>
          <select value={sortBy} onChange={(e) => setSortBy(e.target.value as SortKey)}>
            <option value="hostname">Hostname</option><option value="ifName">Interface</option><option value="speed">Speed</option><option value="status">Status</option><option value="inUtil">Inbound Utilization</option><option value="outUtil">Outbound Utilization</option><option value="errors">Errors</option><option value="discards">Discards</option>
          </select>
          <select value={sortDesc ? "desc" : "asc"} onChange={(e) => setSortDesc(e.target.value === "desc")}>
            <option value="asc">Ascending</option><option value="desc">Descending</option>
          </select>
          <span className="demo-data-caption">{sorted.length} of {totalInterfaces} interfaces (page 1 of 1)</span>
        </div>
        <table><thead><tr>
          <th onClick={() => setSortBy("hostname")} style={{ cursor: "pointer" }}>Hostname <span style={{ marginLeft: "4px" }}>{sortBy === "hostname" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th onClick={() => setSortBy("ifName")} style={{ cursor: "pointer" }}>Interface <span style={{ marginLeft: "4px" }}>{sortBy === "ifName" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th>Description</th>
          <th>Vendor</th>
          <th onClick={() => setSortBy("speed")} style={{ cursor: "pointer" }}>Speed <span style={{ marginLeft: "4px" }}>{sortBy === "speed" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th>Admin Status</th>
          <th onClick={() => setSortBy("status")} style={{ cursor: "pointer" }}>Oper Status <span style={{ marginLeft: "4px" }}>{sortBy === "status" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th onClick={() => setSortBy("inUtil")} style={{ cursor: "pointer" }}>Inbound Util. <span style={{ marginLeft: "4px" }}>{sortBy === "inUtil" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th onClick={() => setSortBy("outUtil")} style={{ cursor: "pointer" }}>Outbound Util. <span style={{ marginLeft: "4px" }}>{sortBy === "outUtil" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th onClick={() => setSortBy("errors")} style={{ cursor: "pointer" }}>Errors <span style={{ marginLeft: "4px" }}>{sortBy === "errors" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th onClick={() => setSortBy("discards")} style={{ cursor: "pointer" }}>Discards <span style={{ marginLeft: "4px" }}>{sortBy === "discards" ? sortDesc ? "▲" : "▼" : ""}</span></th>
          <th style={{ width: "120px" }}>Actions</th>
        </tr></thead><tbody>{sorted.map((iface) => <tr key={iface.id}><td>{iface.hostname}</td><td>{iface.ifName}</td><td>{iface.description}</td><td>{mockDevices.find((d) => d.id === iface.deviceId)?.vendor}</td><td>{iface.speed}</td><td><span className={`status-badge status-${iface.adminStatus}`} aria-label={`Admin: ${iface.adminStatus}`}>{mapAdminStatus(iface.adminStatus)}</span></td><td><span className={`status-badge status-${iface.operStatus}`} aria-label={`Oper: ${iface.operStatus}`}>{mapOperStatus(iface.operStatus)}</span></td><td>{iface.inUtil}%</td><td>{iface.outUtil}%</td><td>{iface.errors}</td><td>{iface.discards}</td><td><button aria-label="View interface details" onClick={() => setSelectedIfaceId(iface.id)}>Details</button></td></tr>)}</tbody></table>
      </div>
      {selectedIfaceId && <div aria-label="Traffic visualization"><h3>Traffic Utilization — {selectedIfaceId}</h3>{trafficChartPaths[selectedIfaceId] && (<svg width="800" height="400" className="traffic-svg" role="img" aria-label="Traffic chart"><defs><filter id="shadow" x="0" y="0" width="200" height="200"><feDropShadow dx="2" dy="2" stdDeviation="2" flood-opacity="0.2"/></filter></defs><g filter="url(#shadow)"><path d={trafficChartPaths[selectedIfaceId].inbound} stroke="steelblue" strokeWidth="2" fill="none" aria-label="Inbound"/><path d={trafficChartPaths[selectedIfaceId].outbound} stroke="#fab005" strokeWidth="2" fill="none" aria-label="Outbound"/></g>{xAxisTicks.map((i) => <g key={i}><line x1={x(i)} y1={0} x2={x(i)} y2={4} stroke="#aaa"/><text x={x(i)} y={14} textAnchor="middle" fill="#666">{interfaceTrafficSamples[selectedIfaceId]?.[i]?.timestamp ? new Date(interfaceTrafficSamples[selectedIfaceId][i]?.timestamp).toLocaleTimeString("en-US", {hour: "numeric", minute: "2-digit"}) : i}</text></g>)}{yTickValues.map((val) => <g key={val}><line x1={0} y1={y(val)} x2={6} y2={y(val)} stroke="#aaa"/><text x={0} y={y(val)+4} textAnchor="end" fill="#666">{val}%</text></g>)}</svg>)}</div>}
  </section>
  );
};

function mapAdminStatus(status: "up" | "down"): string {
  return status === "up" ? "Enabled" : "Disabled";
}

function mapOperStatus(status: "up" | "down"): string {
  return status === "up" ? "Up" : "Down";
}

export default InterfacesOverview;
