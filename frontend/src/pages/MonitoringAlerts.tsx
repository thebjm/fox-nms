import React from "react";

const demoDevices = [
  { id: "dev-001", hostname: "nms-core-01", ip: "10.0.1.1", type: "Switch", site: "DC-01", status: "up", cpu: "12%", mem: "34%", lastSeen: "2 min ago" },
  { id: "dev-002", hostname: "nms-core-02", ip: "10.0.1.2", type: "Router", site: "DC-01", status: "up", cpu: "8%", mem: "29%", lastSeen: "1 min ago" },
  { id: "dev-003", hostname: "nms-edge-01", ip: "10.0.2.1", type: "Firewall", site: "Edge", status: "down", cpu: "—", mem: "—", lastSeen: "14 min ago" },
  { id: "dev-004", hostname: "nms-edge-02", ip: "10.0.2.2", type: "Switch", site: "Edge", status: "up", cpu: "15%", mem: "41%", lastSeen: "30 sec ago" },
  { id: "dev-005", hostname: "nms-app-01", ip: "10.0.3.1", type: "App Server", site: "DC-01", status: "up", cpu: "23%", mem: "57%", lastSeen: "5 min ago" },
];

const MonitoringAlerts: React.FC = () => {
  const [searchTerm, setSearchTerm] = React.useState("");

  const filteredDevices = demoDevices.filter((d) =>
    d.hostname.toLowerCase().includes(searchTerm.toLowerCase()),
  );

  const handledSearch = (e: React.ChangeEvent<HTMLInputElement>) => {
    setSearchTerm(e.target.value);
  };

  const emptyStateMessage = filteredDevices.length
    ? null
    : <p>No devices match the current search criteria.</p>;

  return (
    <section className="monitoring-alerts" aria-label="Monitoring and alerts">
      <h2>Monitoring</h2>

      <div className="monitoring-search">
        <input
          type="text"
          placeholder="Search device…"
          value={searchTerm}
          onChange={handledSearch}
          aria-label="Search monitored devices"
        />
      </div>

      <div className="metrics-grid">
        <div className="metric-box">
          <h3>CPU Utilization</h3>
          <div className="metric-values">
            {filteredDevices.map((d) => (
              <div key={d.id} className="metric-item">
                <span>{d.hostname}</span>
                <span>{d.cpu}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="metric-box">
          <h3>Memory Utilization</h3>
          <div className="metric-values">
            {filteredDevices.map((d) => (
              <div key={d.id} className="metric-item">
                <span>{d.hostname}</span>
                <span>{d.mem}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="metric-box">
          <h3>Interface Utilization</h3>
          <div className="metric-values">
            <div className="metric-item">
              <span>nms-core-01</span>
              <span>4.2 Mbps / 100 Mbps</span>
            </div>
            <div className="metric-item">
              <span>nms-core-02</span>
              <span>1.8 Mbps / 100 Mbps</span>
            </div>
          </div>
        </div>
      </div>

      <h3>Active Alerts</h3>
      <div className="alerts-list">
        <div className="alert-item">
          <span className="alert-severity critical">Critical</span>
          <span className="alert-device">nms-edge-01</span>
          <span className="alert-desc">Device unreachable</span>
          <span className="alert-time">2026-01-15 14:20</span>
        </div>
        <div className="alert-item">
          <span className="alert-severity warning">Warning</span>
          <span className="alert-device">nms-app-01</span>
	  <span className="alert-disk">Disk usage &gt;85%</span>
          <span className="alert-time">2026-01-15 13:45</span>
        </div>
      </div>
          
      {emptyStateMessage}
    </section>
  );
};

export default MonitoringAlerts;