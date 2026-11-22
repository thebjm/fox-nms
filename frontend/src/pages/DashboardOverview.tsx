import React, { useEffect, useState } from "react";
import { getDevices } from "../api/client";
import { mockDevices, mockInterfaces } from "../mocks";
import type { AlertMock } from "../mocks";
// Removed: import mockAlerts; shared state is now provided via props.

// ---------------------------------------------------------------------------
// Helpers: historical availability from mock samples
// ---------------------------------------------------------------------------

const historicalAvailabilityFromSamples = (): {
  totalSamples: number;
  upSamples: number;
  historicalAvailability: number;
  label: string;
} => {
  const totalDevices = mockDevices.length;
  const samplesPerDevice = 288; // 24h / 5min = 288
  let totalUp = 0;

  mockDevices.forEach((d) => {
    const perDeviceSamples = samplesPerDevice;
    if (d.status === "up") {
      totalUp += Math.round(perDeviceSamples * 0.9);
    } else if (d.status === "down") {
      totalUp += Math.round(perDeviceSamples * 0.1);
    } else if (d.status === "unreachable") {
      totalUp += Math.round(perDeviceSamples * 0.3);
    }
  });

  const totalSamples = totalDevices * samplesPerDevice;
  const histAvail = totalSamples > 0 ? Math.round((totalUp / totalSamples) * 100) : 0;
  return {
    totalSamples,
    upSamples: totalUp,
    historicalAvailability: histAvail,
    label:
      histAvail > 0
        ? `Historical availability based on mock sample model (${histAvail}%)`
        : "Historical availability unavailable",
  };
};

// ---------------------------------------------------------------------------
// Helpers: alert severity distribution from shared state
// ---------------------------------------------------------------------------

const alertSeverityDist = (alerts: AlertMock[]) => {
  const dist = { critical: 0, major: 0, minor: 0, informational: 0 };
  alerts.forEach((a) => {
    dist[a.severity] = (dist[a.severity] || 0) + 1;
  });
  return dist;
};

// ---------------------------------------------------------------------------
// Helpers: top interfaces
// ---------------------------------------------------------------------------

const topInterfaces = (): Array<{
  id: string;
  hostname: string;
  ifName: string;
  inUtil: string;
  outUtil: string;
  speed: string;
  status: string;
}> => {
  return mockInterfaces
    .map((iface) => {
      const device = mockDevices.find((d) => d.id === iface.deviceId);
      if (!device) return null;
      return {
        id: iface.id,
        hostname: device.hostname,
        ifName: iface.ifName,
        inUtil: iface.inUtil,
        outUtil: iface.outUtil,
        speed: iface.speed,
        status: iface.operStatus,
      };
    })
    .filter((iface): iface is NonNullable<typeof iface> => iface !== null)
    .sort((a, b) => {
      const aIn = parseFloat(a.inUtil) || 0;
      const bIn = parseFloat(b.inUtil) || 0;
      return bIn - aIn;
    })
    .slice(0, 5);
};

// ---------------------------------------------------------------------------
// Helpers: resource utilization (CPU/mem sample)
// ---------------------------------------------------------------------------

const resourceUtilization = (): Array<{
  hostname: string;
  cpu: string;
  mem: string;
}> => {
  return mockDevices
    .filter((d) => d.status === "up")
    .slice(0, 5)
    .map((d) => ({
      hostname: d.hostname,
      cpu: d.cpu,
      mem: d.mem,
    }));
};

// ---------------------------------------------------------------------------
// Dashboard Overview component
// ---------------------------------------------------------------------------

interface DashboardOverviewProps {
  alerts?: any[];
  setAlerts?: (alerts: any[]) => void;
}

const DashboardOverview: React.FC<DashboardOverviewProps> = ({
  alerts,
}) => {
  const [deviceTotal, setDeviceTotal] = useState(0);
  const [deviceUp, setDeviceUp] = useState(0);
  const [deviceDown, setDeviceDown] = useState(0);
  const [deviceUnreachable, setDeviceUnreachable] = useState(0);
  const [onlineDeviceRatio, setOnlineDeviceRatio] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const PAGE_SIZE = 50;

  useEffect(() => {
    let cancelled = false;

    const init = async () => {
      setLoading(true);
      setError(null);
      setDeviceTotal(0);
      setDeviceUp(0);
      setDeviceDown(0);
      setDeviceUnreachable(0);
      setOnlineDeviceRatio(0);

      try {
        // Fetch page 1 — the API returns the authoritative total count
        const response = await getDevices(1, PAGE_SIZE);
        if (cancelled) return;

        setDeviceTotal(response.total);

        // Count statuses from page 1
        setDeviceUp(response.data.filter((d: any) => d.status === "up").length);
        setDeviceDown(response.data.filter((d: any) => d.status === "down").length);
        setDeviceUnreachable(
          response.data.filter((d: any) => d.status === "unreachable").length,
        );

        // Fetch remaining pages if total > pageSize
        if (response.total > PAGE_SIZE) {
          const totalPages = Math.ceil(response.total / PAGE_SIZE);

          for (let p = 2; p <= totalPages; p++) {
            const pageResponse = await getDevices(p, PAGE_SIZE);
            if (cancelled) return;

            setDeviceUp(
              prev => prev + pageResponse.data.filter((d: any) => d.status === "up").length,
            );
            setDeviceDown(
              prev => prev + pageResponse.data.filter((d: any) => d.status === "down").length,
            );
            setDeviceUnreachable(
              prev => prev + pageResponse.data.filter((d: any) => d.status === "unreachable").length,
            );
          }
        }

        if (cancelled) return;
        setOnlineDeviceRatio(
          deviceTotal > 0 ? Math.round((deviceUp / deviceTotal) * 100) : 0,
        );
      } catch (err) {
        if (cancelled) return;
        setError(
          err instanceof Error ? err.message : "Failed to fetch device data",
        );
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    init();

    return () => {
      cancelled = true;
    };
  }, []);

  // Cleanup on unmount prevents stale state
  useEffect(() => {
    return () => {
      // cancelled flag set in the above effect's cleanup
    };
  }, []);

  const histAvail = historicalAvailabilityFromSamples();
  const severityDist = alertSeverityDist(alerts || []);
  const interfaces = topInterfaces();
  const resources = resourceUtilization();

  const activeAlerts = alerts ? alerts.filter((a: any) => a.lifecycleStatus === "active").length : 0;
  const criticalAlerts = alerts ? alerts.filter((a: any) => a.lifecycleStatus === "active" && a.severity === "critical").length : 0;

  return (
    <section
      className="dashboard-overview"
      aria-label="Dashboard overview"
    >
      <h2>Summary</h2>

      <div className="summary-grid">
        <div className="summary-card">
          <div className="summary-value">{deviceTotal}</div>
          <div className="summary-label">Total Devices</div>
        </div>
        <div className="summary-card">
          <div className="summary-value summary-up">{deviceUp}</div>
          <div className="summary-label">Devices Online</div>
        </div>
        <div className="summary-card">
          <div className="summary-value summary-down">{deviceDown}</div>
          <div className="summary-label">Devices Down</div>
        </div>
        <div className="summary-card">
          <div className="summary-value">{deviceUnreachable}</div>
          <div className="summary-label">Unreachable</div>
        </div>
        <div className="summary-card">
          <div className="summary-value">{activeAlerts}</div>
          <div className="summary-label">Active Alerts</div>
        </div>
        <div className="summary-card">
          <div className="summary-value summary-down">{criticalAlerts}</div>
          <div className="summary-label">Critical Alerts</div>
        </div>
        <div className="summary-card">
          <div className="summary-value">{onlineDeviceRatio}%</div>
          <div className="summary-label">Online-Device Ratio</div>
        </div>
      </div>

      {/* Historical availability note — separate from snapshot ratio */}
      <div className="section" aria-label="Historical availability">
        <h3>Historical Availability</h3>
        <p>{histAvail.label}</p>
      </div>

      {/* Device Availability Trend */}
      <div className="section" aria-label="Device availability trend">
        <h3>Device Availability Trend</h3>
        <p>Historical availability chart is unavailable from the current backend API.</p>
      </div>

      {/* Device Health Distribution */}
      <div className="section" aria-label="Device health distribution">
        <h3>Device Health Distribution</h3>
        <div className="health-distribution">
          <span className="health-box status-up">
            Online {deviceUp} ({onlineDeviceRatio}%)
          </span>
          <span className="health-box status-down">
            Down {deviceDown} ({deviceTotal > 0 ? Math.round((deviceDown / deviceTotal) * 100) : 0}%)
          </span>
          <span className="health-box">
            Unreachable {deviceUnreachable} ({deviceTotal > 0 ? Math.round((deviceUnreachable / deviceTotal) * 100) : 0}%)
          </span>
        </div>
      </div>

      {/* Alerts by Severity */}
      <div className="section" aria-label="Alert severity distribution">
        <h3>Alerts by Severity</h3>
        <div className="alert-severity-grid">
          <div>
            <span className="severity critical" title="Critical">
              Critical {severityDist.critical}
            </span>
          </div>
          <div>
            <span className="severity major" title="Major">
              Major {severityDist.major}
            </span>
          </div>
          <div>
            <span className="severity minor" title="Minor">
              Minor {severityDist.minor}
            </span>
          </div>
          <div>
            <span className="severity informational" title="Informational">
              Informational {severityDist.informational}
            </span>
          </div>
        </div>
      </div>

      {/* Interface Utilization Overview */}
      <div className="section" aria-label="Interface utilization overview">
        <h3>Interface Utilization</h3>
        <table>
          <thead>
            <tr>
              <th>Device</th>
              <th>Interface</th>
              <th>Inbound</th>
              <th>Outbound</th>
              <th>Speed</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {interfaces.map((iface) => (
              <tr key={iface.id}>
                <td>{iface.hostname}</td>
                <td>{iface.ifName}</td>
                <td>{iface.inUtil}</td>
                <td>{iface.outUtil}</td>
                <td>{iface.speed}</td>
                <td>
                  <span
                    className={`status-badge status-${iface.status}`}
                    aria-label={`Status: ${iface.status}`}
                  >
                    {iface.status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Resource Utilization — demo data clearly identified */}
      <div className="section" aria-label="Resource utilization">
        <h3>CPU & Memory Utilization</h3>
        <p>
          {"DEMO DATA — NOT LIVE MONITORING"}: CPU and memory values are from
          simulated sample data. {" "}
          <span
            style={{ color: "var(--text-muted, #6c757d)" }}
            title="Demo data source"
          >
            Mock data
          </span>
        </p>
        <div className="resource-grid">
          {resources.map((res) => (
            <div key={res.hostname} className="resource-card">
              <div>{res.hostname}</div>
              <div>
                <span>CPU: {res.cpu}</span>
                <span>MEM: {res.mem}</span>
              </div>
            </div>
          ))}
        </div>
      </div>

      {error && <p className="error-message">Failed to fetch device data</p>}
      {loading && <p className="loading-state">Loading device data...</p>}
    </section>
  );
};
export default DashboardOverview;