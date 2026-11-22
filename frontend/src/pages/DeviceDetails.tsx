import React, { useEffect, useState } from "react";
import { getDeviceDetail } from "../api/client";

interface DeviceDetailProps {
  selectedDeviceId: string | null;
  setSelectedDeviceId: (id: string | null) => void;
}

interface DeviceDetailData {
  id: string;
  hostname: string;
  mgmt_ip: string;
  device_type: string;
  status: string;
  last_seen_at: string | null;
  created_at: string;
  updated_at: string;
}

type DeviceDetailState =
  | { status: "loading" }
  | { status: "success"; deviceId: string; data: DeviceDetailData }
  | {
      status: "error";
      deviceId: string;
      type: "404" | "network";
      error: string;
    };

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null;

const isAbortError = (error: unknown): boolean =>
  isRecord(error) && error.name === "AbortError";

const isNotFoundError = (error: unknown): boolean =>
  isRecord(error) && error.name === "NotFoundError";

const DeviceDetails: React.FC<DeviceDetailProps> = ({
  selectedDeviceId,
  setSelectedDeviceId,
}) => {
  const [deviceDetail, setDeviceDetail] = useState<DeviceDetailState>({
    status: "loading",
  });
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    if (!selectedDeviceId) {
      setDeviceDetail({ status: "loading" });
      return;
    }

    const deviceId = selectedDeviceId;
    const controller = new AbortController();
    let cancelled = false;

    setDeviceDetail({ status: "loading" });

    getDeviceDetail(deviceId, controller.signal)
      .then((result) => {
        if (cancelled) return;
        if (!result || !result.data) {
          setDeviceDetail({
            status: "error",
            deviceId,
            type: "network",
            error: "Unexpected response from server",
          });
          return;
        }
        setDeviceDetail({ status: "success", deviceId, data: result.data });
      })
      .catch((error: unknown) => {
        if (cancelled || isAbortError(error)) return;
        if (isNotFoundError(error)) {
          setDeviceDetail({
            status: "error",
            deviceId,
            type: "404",
            error: "Device not found",
          });
          return;
        }
        setDeviceDetail({
          status: "error",
          deviceId,
          type: "network",
          error:
            error instanceof Error
              ? error.message
              : "Failed to load device details",
        });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [selectedDeviceId, retryCount]);

  const handleRetry = () => {
    setDeviceDetail({ status: "loading" });
    setRetryCount((count) => count + 1);
  };

  const loadingView = (
    <div aria-label="Device detail loading">
      <h2>Device Detail</h2>
      <p>Loading device data…</p>
    </div>
  );

  if (deviceDetail.status === "loading") {
    return loadingView;
  }

  if (deviceDetail.deviceId !== selectedDeviceId) {
    return loadingView;
  }

  if (deviceDetail.status === "error") {
    if (deviceDetail.type === "404") {
      return (
        <div aria-label="Device not found">
          <h2>Device Detail</h2>
          <p>Device not found. <button onClick={() => setSelectedDeviceId(null)}>Back to Inventory</button></p>
        </div>
      );
    }
    return (
      <div aria-label="Device detail error">
        <h2>Device Detail</h2>
        <p>
          Error: {deviceDetail.error}. <button onClick={handleRetry}>Retry</button>{" "}
          <button onClick={() => setSelectedDeviceId(null)}>Back to Inventory</button>
        </p>
      </div>
    );
  }

  const data = deviceDetail.data;

  const statusMap: Record<string, string> = {
    active: "Active",
    unreachable: "Unreachable",
    pending: "Pending",
    retired: "Retired",
  };
  const displayStatus = statusMap[data.status] || data.status;

  const interfaceSummary = <p>Not available from current backend API.</p>;

  return (
    <section aria-label="Device detail view">
      <h2>Device Detail — {data.hostname}</h2>

      <div className="detail-section">
        <h3>Identification</h3>
        <table>
          <tbody>
            <tr>
              <th>Identifier</th>
              <td>{data.id}</td>
            </tr>
            <tr>
              <th>Management IP</th>
              <td>{data.mgmt_ip}</td>
            </tr>
            <tr>
              <th>Device type</th>
              <td>{data.device_type}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div className="detail-section">
        <h3>Status</h3>
        <p>
          <span className="status-badge" aria-label={`Status: ${displayStatus}`}>
            {displayStatus}
          </span>
        </p>
      </div>

      <div className="detail-section">
        <h3>Last Successful Poll</h3>
        <p>{data.last_seen_at || "Not available from current backend API."}</p>
      </div>

      <div className="detail-section">
        <h3>Timeline</h3>
        <p>Created: {data.created_at}</p>
        <p>Last updated: {data.updated_at}</p>
      </div>

      <div className="detail-section">
        <h3>Availability History</h3>
        <p>Not available from current backend API.</p>
      </div>

      <div className="detail-section">
        <h3>Interface Summary</h3>
        {interfaceSummary}
      </div>

      <div className="detail-section">
        <h3>Resource Utilization</h3>
        <p>Not available from current backend API.</p>
      </div>

      <p>
        <button onClick={() => setSelectedDeviceId(null)} aria-label="Back to Inventory">
          Back to Inventory
        </button>
      </p>
    </section>
  );
};

export default DeviceDetails;
