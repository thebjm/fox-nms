import React from "react";
import { mockDevices } from "../mocks";
import type { AlertMock, DeviceMock } from "../mocks";

interface AlertInventoryProps {
  alerts: AlertMock[];
  setAlerts: (alerts: AlertMock[]) => void;
}

// ---- Helper: map device ID to hostname and IP ----
function getDeviceInfo(deviceId: string, devices: DeviceMock[]) {
  const device = devices.find((d) => d.id === deviceId);
  if (!device) return { hostname: "Unknown", ip: "Unknown" };
  return { hostname: device.hostname, ip: device.ip };
}

// ---- Helper: map severity to badge class ----
function severityClass(severity: string): string {
  return `alert-severity ${severity}`;
}

// ---- Helper: map lifecycle status to label ----
function lifecycleLabel(status: string): string {
  const mapping: Record<string, string> = {
    active: "Active",
    acknowledged: "Acknowledged",
    resolved: "Resolved",
  };
  return mapping[status] || status;
}

// ---- Filter functions ----

function applyAlertSearch(
  alerts: any[],
  searchTerm: string,
): any[] {
  if (!searchTerm.trim()) return alerts;
  const term = searchTerm.toLowerCase();
  return alerts.filter(
    (a) =>
      a.title.toLowerCase().includes(term) ||
      a.id.toLowerCase().includes(term) ||
      a.hostname.toLowerCase().includes(term) ||
      a.ip.toLowerCase().includes(term) ||
      a.description.toLowerCase().includes(term),
  );
}

function applyAlertSeverityFilter(
  alerts: any[],
  severity: string | "",
): any[] {
  if (!severity) return alerts;
  return alerts.filter((a: any) => a.severity === severity);
}

function applyAlertLifecycleFilter(
  alerts: any[],
  lifecycle: string | "",
): any[] {
  if (!lifecycle) return alerts;
  return alerts.filter((a: any) => a.lifecycleStatus === lifecycle);
}

function applyAlertVendorFilter(
  alerts: any[],
  vendor: string | "",
  mockDevices: any[],
): any[] {
  if (!vendor) return alerts;
  return alerts.filter((a: any) => {
    const device = mockDevices.find((d: any) => d.id === a.deviceId);
    return device && device.vendor === vendor;
  });
}

function applyAlertDeviceFilter(
  alerts: any[],
  deviceId: string | "",
): any[] {
  if (!deviceId) return alerts;
  return alerts.filter((a: any) => a.deviceId === deviceId);
}

function applyAlertCategoryFilter(
  alerts: any[],
  category: string | "",
): any[] {
  if (!category) return alerts;
  return alerts.filter((a: any) => a.category === category);
}

// ---- Sort function ----

function sortAlerts(
  alerts: any[],
  sortField: "severity" | "firstOccurrence" | "lastOccurrence" | "hostname" | "status",
  direction: "asc" | "desc",
): any[] {
  const compare = (
    a: any,
    b: any,
  ): number => {
    switch (sortField) {
      case "severity": {
        const severityOrder: Record<string, number> = {
          critical: 4,
          major: 3,
          minor: 2,
          informational: 1,
        };
        const aOrder = severityOrder[a.severity] || 0;
        const bOrder = severityOrder[b.severity] || 0;
        return direction === "asc" ? aOrder - bOrder : bOrder - aOrder;
      }
      case "firstOccurrence":
        return direction === "asc"
          ? new Date(a.firstOccurrence).getTime() - new Date(b.firstOccurrence).getTime()
          : new Date(b.firstOccurrence).getTime() - new Date(a.firstOccurrence).getTime();
      case "lastOccurrence":
        return direction === "asc"
          ? new Date(a.lastOccurrence).getTime() - new Date(b.lastOccurrence).getTime()
          : new Date(b.lastOccurrence).getTime() - new Date(a.lastOccurrence).getTime();
      case "hostname":
        return direction === "asc"
          ? a.hostname.localeCompare(b.hostname)
          : b.hostname.localeCompare(a.hostname);
      case "status":
        return direction === "asc"
          ? lifecycleLabel(a.lifecycleStatus).localeCompare(lifecycleLabel(b.lifecycleStatus))
          : lifecycleLabel(b.lifecycleStatus).localeCompare(lifecycleLabel(a.lifecycleStatus));
      default:
        return 0;
    }
  };
  return [...alerts].sort(compare);
}

// ---- Pagination helper ----

function getPageBounds(
  totalItems: number,
  pageSize: number,
  currentPage: number,
): { start: number; end: number } {
  const start = (currentPage - 1) * pageSize;
  const end = Math.min(start + pageSize, totalItems);
  return { start, end };
}

// ---- Alert Inventory component ----
const AlertInventory: React.FC<AlertInventoryProps> = ({
  alerts,
  setAlerts,
}) => {
  const updateAlerts = setAlerts as React.Dispatch<React.SetStateAction<AlertMock[]>>;
  const [searchTerm, setSearchTerm] = React.useState("");
  const [sortBy, setSortBy] = React.useState<
    "severity" | "firstOccurrence" | "lastOccurrence" | "hostname" | "status"
  >("severity");
  const [sortDesc] = React.useState(false);
  const [page, setPage] = React.useState(1);
  const pageSize = 10;

  // --- Filters ---
  const [severityFilter, setSeverityFilter] = React.useState<string | "">("");
  const [lifecycleFilter, setLifecycleFilter] = React.useState<string | "">("");
  const [vendorFilter, setVendorFilter] = React.useState<string | "">("");
  const [deviceFilter, setDeviceFilter] = React.useState<string | "">("");
  const [categoryFilter, setCategoryFilter] = React.useState<string>("");

  // --- Filtered & sorted alerts, derived from shared state ---
  let filtered = alerts;

  filtered = applyAlertSearch(filtered, searchTerm);
  filtered = applyAlertSeverityFilter(filtered, severityFilter);
  filtered = applyAlertLifecycleFilter(filtered, lifecycleFilter);
  filtered = applyAlertVendorFilter(filtered, vendorFilter, mockDevices);
  filtered = applyAlertDeviceFilter(filtered, deviceFilter);
  filtered = applyAlertCategoryFilter(filtered, categoryFilter);

  filtered = sortAlerts(filtered, sortBy, sortDesc ? "desc" : "asc");

  const { start, end } = getPageBounds(filtered.length, pageSize, page);
  const pageAlerts = filtered.slice(start, end);

  // --- KPI calculations from filtered dataset ---
  const totalActive = filtered.filter((a: any) => a.lifecycleStatus === "active").length;
  const totalAcknowledged = filtered.filter((a: any) => a.lifecycleStatus === "acknowledged").length;
  const totalResolved = filtered.filter((a: any) => a.lifecycleStatus === "resolved").length;

  // --- Filter option populations (derived from shared state) ---
  const allVendors = [...new Set(mockDevices.map((d) => d.vendor))];
  const allDevices = [...new Set(filtered.map((a: any) => a.deviceId))];
  const allCategories = [...new Set(filtered.map((a: any) => a.category))];

  // --- Demo team options for assignment ---
  const teamOptions: AlertMock["assignedTeam"][] = [
    "team-alpha",
    "team-beta",
    "team-gamma",
    "unassigned",
  ];

  // --- Acknowledge action: updates shared state ---
  const handleAcknowledge = (alertId: string) => {
    updateAlerts((prev) => {
      const alert = prev.find((a) => a.id === alertId);
      if (!alert || alert.lifecycleStatus !== "active") return prev;
      const updated: AlertMock = {
        ...alert,
        lifecycleStatus: "acknowledged",
        acknowledged: true,
        acknowledgementTimestamp: new Date().toISOString(),
        acknowledgementOperator: "team-alpha",
      };
      return prev.map((a) => (a.id === alertId ? updated : a));
    });
  };

  // --- Resolve action: updates shared state ---
  const handleResolve = (alertId: string) => {
    updateAlerts((prev) => {
      const alert = prev.find((a) => a.id === alertId);
      if (!alert) return prev;
      const updated: AlertMock = {
        ...alert,
        lifecycleStatus: "resolved",
        resolutionTimestamp: new Date().toISOString(),
      };
      return prev.map((a) => (a.id === alertId ? updated : a));
    });
  };

  // --- Assign action: updates shared state ---
  const handleAssign = (alertId: string, team: AlertMock["assignedTeam"]) => {
    updateAlerts((prev) => {
      const alert = prev.find((a) => a.id === alertId);
      if (!alert) return prev;
      const newEvent: AlertMock["eventHistory"][number] = {
        type: "assignment",
        timestamp: new Date().toISOString(),
        details: `Reassigned to ${team}`,
      };
      return prev.map((a) => {
        if (a.id === alertId) {
          return { ...a, assignedTeam: team, eventHistory: [...a.eventHistory, newEvent] };
        }
        return a;
      });
    });
  };

  return (
    <section
      className="dashboard-overview"
      aria-label="Alert inventory"
    >
      <h2>Alert Inventory</h2>

      {/* KPI Grid */}
      <div className="summary-grid">
        <div className="summary-card">
          <div className="summary-value">{totalActive}</div>
          <div className="summary-label">Active Alerts</div>
        </div>
        <div className="summary-card">
          <div className="summary-value">{totalAcknowledged}</div>
          <div className="summary-label">Acknowledged</div>
        </div>
        <div className="summary-card">
          <div className="summary-value">{totalResolved}</div>
          <div className="summary-label">Resolved</div>
        </div>
        <div className="summary-card">
          <div className="summary-value">{filtered.length}</div>
          <div className="summary-label">Total (filtered)</div>
        </div>
      </div>

      {/* Filters */}
      <div className="section" aria-label="Alert filters">
        <h3>Filters</h3>
        <div className="interface-filters">
          <input
            type="text"
            placeholder="Search alert title, ID, hostname, IP, or description…"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            aria-label="Search alerts"
          />
          <select
            value={severityFilter ?? "All"}
            onChange={(e) => setSeverityFilter(e.target.value)}
            aria-label="Filter by severity">
            <option value="">All Severities</option>
            <option value="critical">Critical</option>
            <option value="major">Major</option>
            <option value="minor">Minor</option>
            <option value="informational">Informational</option>
          </select>
          <select
            value={lifecycleFilter ?? "All"}
            onChange={(e) => setLifecycleFilter(e.target.value)}
            aria-label="Filter by lifecycle status">
            <option value="">All Lifecycle States</option>
            <option value="active">Active</option>
            <option value="acknowledged">Acknowledged</option>
            <option value="resolved">Resolved</option>
          </select>
          <select
            value={vendorFilter ?? "All"}
            onChange={(e) => setVendorFilter(e.target.value)}
            aria-label="Filter by vendor">
            <option value="">All Vendors</option>
            {allVendors.map((v: string) => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>
          <select
            value={deviceFilter ?? "All"}
            onChange={(e) => setDeviceFilter(e.target.value)}
            aria-label="Filter by device">
            <option value="">All Devices</option>
            {allDevices.map((d: string) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
          <select
            value={categoryFilter ?? "All"}
            onChange={(e) => setCategoryFilter(e.target.value)}
            aria-label="Filter by category">
            <option value="">All Categories</option>
            {allCategories.map((c: string) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
          <button
            onClick={() => {
              setSearchTerm("");
              setSeverityFilter("");
              setLifecycleFilter("");
              setVendorFilter("");
              setDeviceFilter("");
              setCategoryFilter("");
            }}
            aria-label="Clear all filters">
            Clear filters
          </button>
          <span className="demo-data-caption">
            {filtered.length} of {alerts.length} alerts
          </span>
        </div>
      </div>

      {/* Alert table */}
      <div className="section" aria-label="Alert table">
        <h3>Alert Table</h3>
        {pageAlerts.length === 0 && (
          <p>No alerts match the current filter criteria.</p>
        )}
        <table>
          <thead>
            <tr>
              <th
                onClick={() => setSortBy("severity")}
                style={{ cursor: "pointer" }}
              >
                Severity <span style={{ marginLeft: "4px" }}>
                  {sortBy === "severity" ? (sortDesc ? "▲" : "▼") : ""}
                </span>
              </th>
              <th>Alert ID</th>
              <th>Title</th>
              <th onClick={() => setSortBy("hostname")} style={{ cursor: "pointer" }}>
                Hostname
              </th>
              <th>IP</th>
              <th>Category</th>
              <th onClick={() => setSortBy("status")} style={{ cursor: "pointer" }}>
                Status
              </th>
              <th style={{ width: "120px" }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {pageAlerts.map((alert) => (
              <tr key={alert.id}>
                <td>
                  <span className={severityClass(alert.severity)} title={alert.severity}>
                    {alert.severity}
                  </span>
                </td>
                <td>{alert.id}</td>
                <td>{alert.title}</td>
                <td>
                  {getDeviceInfo(alert.deviceId, mockDevices).hostname}
                </td>
                <td>
                  {getDeviceInfo(alert.deviceId, mockDevices).ip}
                </td>
                <td>{alert.category}</td>
                <td>{lifecycleLabel(alert.lifecycleStatus)}</td>
                <td>
                  <div style={{ display: "flex", gap: "4px" }}>
                    {alert.lifecycleStatus === "active" && (
                      <button
                        onClick={() => handleAcknowledge(alert.id)}
                        aria-label={`Acknowledge alert ${alert.id}`}
                        style={{ minWidth: "80px" }}
                      >
                        Acknowledge
                      </button>
                    )}
                    {alert.lifecycleStatus !== "resolved" && (
                      <button
                        onClick={() => handleResolve(alert.id)}
                        aria-label={`Resolve alert ${alert.id}`}
                        style={{ minWidth: "80px" }}
                      >
                        Resolve
                      </button>
                    )}
                    <select
                      onChange={(e) =>
                        handleAssign(
                          alert.id,
                          e.target.value as AlertMock["assignedTeam"],
                        )
                      }
                      style={{ minWidth: "100px" }}
                    >
                      {teamOptions.map((t: string) => (
                        <option key={t} value={t}>
                          {t === "unassigned" ? "Unassigned" : `${t}`}
                        </option>
                      ))}
                    </select>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      {filtered.length > pageSize && (
        <div className="section" aria-label="Pagination">
          <h3>Pagination</h3>
          <div>
            <button
              onClick={() => setPage(Math.max(1, page - 1))}
              disabled={page === 1}
              aria-label="Previous page"
            >
              ← Prev
            </button>
            <span>
              Page {page} of {Math.max(1, Math.ceil(filtered.length / pageSize))}
            </span>
            <button
              onClick={() => setPage(Math.min(page + 1, Math.ceil(filtered.length / pageSize)))}
              disabled={page >= Math.ceil(filtered.length / pageSize)}
              aria-label="Next page"
            >
              Next →
            </button>
          </div>
        </div>
      )}
    </section>
  );
};

export default AlertInventory;