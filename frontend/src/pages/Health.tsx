import { useEffect, useState } from "react";
import { getApiHealth, type ApiHealth } from "../api/client";

export default function Health() {
  const [body, setBody] = useState<string>("loading…");
  const [status, setStatus] = useState<string | null>(null);
  const [appVersion, setAppVersion] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    let active = true;

    const loadHealth = async () => {
      setRefreshing(true);
      try {
        const h: ApiHealth = await getApiHealth();
        if (active) {
          setStatus(h.status);
          setAppVersion(h.app_version);
          const neutralized = h.status.startsWith("=") ? "'" + h.status : h.status;
          setBody(`API: ${neutralized} (${h.app_version})`);
        }
      } catch (e) {
        if (active) {
          setStatus(null);
          setAppVersion(null);
          setBody(`API unreachable: ${e instanceof Error ? e.message : String(e)}`);
        }
      } finally {
        if (active) {
          setRefreshing(false);
        }
      }
    };

    loadHealth();

    const interval = setInterval(loadHealth, 10000);
    return () => {
      active = false;
      clearInterval(interval);
    };
  }, []);

  const neutralizeFormula = (value: string): string => {
    if (value.startsWith("=")) {
      return "'" + value;
    }
    return value;
  };

  const escapeCsvCell = (cell: string): string => {
    const escaped = cell.replace(/"/g, '""');
    if (cell.includes(",") || cell.includes('"') || cell.includes("\n")) {
      return `"${escaped}"`;
    }
    return escaped;
  };

  const exportCsv = () => {
    const statusField = neutralizeFormula(status ?? "unknown");
    const appVersionField = appVersion ?? "1.0.0";

    const csvContent =
      "timestamp,api_status,app_version\n" +
      `${new Date().toISOString()},${escapeCsvCell(statusField)},${escapeCsvCell(appVersionField)}`;

    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = window.URL.createObjectURL(blob);

    const downloadLink = document.createElement("a");
    downloadLink.href = url;
    downloadLink.download = "health-data.csv";
    downloadLink.click();

    window.URL.revokeObjectURL(url);
  };

  const refreshHealth = () => {
    const loadHealth = async () => {
      try {
        const h: ApiHealth = await getApiHealth();
        setStatus(h.status);
        setAppVersion(h.app_version);
        const neutralized = h.status.startsWith("=") ? "'" + h.status : h.status;
        setBody(`API: ${neutralized} (${h.app_version})`);
      } catch (e) {
        setStatus(null);
        setAppVersion(null);
        setBody(`API unreachable: ${e instanceof Error ? e.message : String(e)}`);
      }
    };
    loadHealth();
  }

  return (
    <section data-testid="api-health">
      <div>
        <span>{body}</span>
        {refreshing ? (
          <button
            aria-label="Refresh API health"
            disabled
          >
            Refreshing…
          </button>
        ) : (
          <button
            aria-label="Refresh API health"
            onClick={refreshHealth}
          >
            Refresh
          </button>
        )}
        <button
          aria-label="Export health CSV"
          onClick={exportCsv}
          disabled={status === null || body.startsWith("loading")}
        >
          Export
        </button>
      </div>
    </section>
  );
}