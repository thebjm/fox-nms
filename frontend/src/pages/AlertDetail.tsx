import React from "react";
import type { AlertMock } from "../mocks";

interface AlertDetailProps {
  alertId: string;
  alerts: any[];
}

// ---- Helper: get alert by ID from shared state ----
function getAlert(alertId: string, alerts: any[]): any | undefined {
  return alerts.find((a: any) => a.id === alertId);
}

// ---- Helper: get device info ----
function getDeviceInfo(deviceId: string, mockDevices: any[], mockInterfaces: any[]) {
  const device = mockDevices.find((d: any) => d.id === deviceId);
  if (!device) return { hostname: "Unknown", ip: "Unknown" };
  const iface = mockInterfaces.find((i: any) => i.deviceId === deviceId);
  const ip = iface ? iface.ip : device.ip;
  return { hostname: device.hostname, ip };
}

// ---- Helper: map severity ----
function severityInfo(severity: string) {
  const mapping: Record<string, { label: string; class: string }> = {
    critical: { label: "Critical", class: "critical" },
    major: { label: "Major", class: "major" },
    minor: { label: "Minor", class: "minor" },
    informational: { label: "Informational", class: "informational" },
  };
  return mapping[severity] || { label: severity, class: "informational" };
}

// ---- Helper: lifecycle label ----
function lifecycleLabel(status: string): string {
  const mapping: Record<string, string> = {
    active: "Active",
    acknowledged: "Acknowledged",
    resolved: "Resolved",
  };
  return mapping[status] || status;
}

// ---- Alert Detail component ----
const AlertDetail: React.FC<AlertDetailProps> = ({
  alertId,
  alerts,
}) => {
  const alert = getAlert(alertId, alerts);

  if (!alert) {
    return (
      <section aria-label="Alert detail not found">
        <h2>Alert Detail</h2>
        <p>Alert not found. <button onClick={() => window.history.back()}>← Back</button></p>
      </section>
    );
  }

  const { hostname, ip } = getDeviceInfo(alert.deviceId, [], []);
  const sevInfo = severityInfo(alert.severity);
  const lifecyleLbl = lifecycleLabel(alert.lifecycleStatus);

  return (
    <section aria-label={`Alert detail: ${alert.title}`}>
      <h2>Alert Detail — {alert.title}</h2>

      {/* Alert metadata */}
      <div className="detail-section">
        <h3>Alert Metadata</h3>
        <p><strong>Alert ID:</strong> {alert.id}</p>
        <p>
          <strong>Severity:</strong>
          <span className={sevInfo.class} title={alert.severity}>
            {sevInfo.label}
          </span>
        </p>
        <p>
          <strong>Lifecycle Status:</strong> {lifecyleLbl}
        </p>
        <p>
          <strong>Category:</strong> {alert.category}
        </p>
        <p>
          <strong>Device:</strong> {hostname} ({ip})
        </p>
        {alert.interfaceId && (
          <p>
            <strong>Related Interface:</strong> {alert.interfaceId}
          </p>
        )}
      </div>

      {/* Description */}
      <div className="detail-section">
        <h3>Description</h3>
        <p>{alert.description}</p>
      </div>

      {/* Timestamps */}
      <div className="detail-section">
        <h3>Occurrence Timestamps</h3>
        <p><strong>First Occurrence:</strong> {alert.firstOccurrence}</p>
        <p><strong>Last Occurrence:</strong> {alert.lastOccurrence}</p>
      </div>

      {/* Acknowledgement information */}
      <div className="detail-section">
        <h3>Acknowledgement</h3>
        {alert.lifecycleStatus === "acknowledged" ? (
          <>
            <p><strong>Acknowledged:</strong> Yes</p>
            <p><strong>Acknowledged At:</strong> {alert.acknowledgementTimestamp}</p>
            <p><strong>By Operator:</strong> {alert.acknowledgementOperator}</p>
          </>
        ) : (
          <p><strong>Acknowledged:</strong> No</p>
        )}
      </div>

      {/* Resolution information */}
      <div className="detail-section">
        <h3>Resolution</h3>
        {alert.lifecycleStatus === "resolved" ? (
          <>
            <p><strong>Resolved:</strong> Yes</p>
            <p><strong>Resolved At:</strong> {alert.resolutionTimestamp}</p>
            <p><strong>By Operator:</strong> {alert.resolutionOperator}</p>
            <p>
              <strong>Previous Acknowledgement:</strong> {alert.acknowledged ? "Yes" : "No"}</p>
          </>
        ) : (
          <p><strong>Resolved:</strong> No</p>
        )}
      </div>

      {/* Assignment */}
      <div className="detail-section">
        <h3>Assignment</h3>
        <p><strong>Assigned Team:</strong> {alert.assignedTeam}</p>
      </div>

      {/* Event History */}
      <div className="detail-section">
        <h3>Event History</h3>
        {alert.eventHistory.map((event: AlertMock["eventHistory"][number], idx: number) => (
          <div key={idx} className="event-item">
            <strong>{event.type}:</strong> {event.timestamp}
            <span>{event.details}</span>
          </div>
        ))}
      </div>

      {/* Back navigation */}
      <div style={{ marginTop: "1rem" }}>
        <button onClick={() => window.history.back()}>← Back to Alert Inventory</button>
      </div>
    </section>
  );
};

export default AlertDetail;