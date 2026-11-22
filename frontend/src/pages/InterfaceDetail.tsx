import React from "react";
import { mockDevices } from "../mocks";
import { mockInterfaces } from "../mocks";

interface InterfaceDetailProps {
  interfaceId: string;
}

const getDeviceById = (deviceId: string) => mockDevices.find((d) => d.id === deviceId);

const InterfaceDetail: React.FC<InterfaceDetailProps> = ({ interfaceId }) => {
  const iface = mockInterfaces.find((i) => i.id === interfaceId);
  const device = getDeviceById(iface?.deviceId ?? "");

  if (!iface || !device) {
    return <div>Interface detail not found.</div>;
  }

  return (
    <section
      className="device-detail"
      aria-label={`Interface detail: ${iface.ifName}`}
    >
      <h2>Interface Details</h2>

      <div className="detail-grid">
        {/* Device context */}
        <div className="detail-section">
          <h3>Device</h3>
          <p><strong>Hostname:</strong> {device.hostname}</p>
          <p><strong>IP:</strong> {device.ip}</p>
          <p><strong>Vendor:</strong> {device.vendor}</p>
          <p><strong>Model:</strong> {device.model}</p>
          <p><strong>Type:</strong> {device.type}</p>
          <p><strong>Site:</strong> {device.site}</p>
          <p><strong>Status:</strong> {device.status}</p>
          <p><strong>CPU:</strong> {device.cpu}</p>
          <p><strong>Memory:</strong> {device.mem}</p>
          <p><strong>Uptime:</strong> {device.uptime}</p>
          <p><strong>Last Seen:</strong> {device.lastSeen}</p>
        </div>

        {/* Interface summary */}
        <div className="detail-section">
          <h3>Interface Summary</h3>
          <p><strong>Interface:</strong> {iface.ifName}</p>
          <p><strong>Description:</strong> {iface.description}</p>
          <p><strong>Type:</strong> {mapIfType(iface.ifType)}</p>
          <p><strong>Speed:</strong> {iface.speed}</p>
          <p><strong>Admin Status:</strong> {mapAdminStatus(iface.adminStatus)}</p>
          <p><strong>Oper Status:</strong> {mapOperStatus(iface.operStatus)}</p>
          <p><strong>Errors:</strong> {iface.errors}</p>
          <p><strong>Discards:</strong> {iface.discards}</p>
          <p><strong>Last Sample:</strong> {iface.lastSample}</p>
        </div>

        {/* Traffic KPIs */}
        <div className="detail-section">
          <h3>Traffic KPIs</h3>
          <p>
            <strong>Inbound Rate:</strong> {iface.inRate}
          </p>
          <p>
            <strong>Outbound Rate:</strong> {iface.outRate}
          </p>
          <p>
            <strong>Inbound Utilization:</strong> {iface.inUtil}%
          </p>
          <p>
            <strong>Outbound Utilization:</strong> {iface.outUtil}%
          </p>
        </div>
      </div>

      {/* Back button */}
      <button
        onClick={() => window.history.back()}
        aria-label="Back to interface list"
      >
        ← Back
      </button>
    </section>
  );
};

function mapIfType(ifType: string): string {
  const mapping: Record<string, string> = {
    ethernetCsmacd: "Ethernet",
    physical: "Physical",
  };
  return mapping[ifType] || ifType;
}

function mapAdminStatus(status: "up" | "down"): string {
  return status === "up" ? "Enabled" : "Disabled";
}

function mapOperStatus(status: "up" | "down"): string {
  return status === "up" ? "Up" : "Down";
}

export default InterfaceDetail;