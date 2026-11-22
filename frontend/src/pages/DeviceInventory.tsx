import React, { useState, useEffect, useRef } from "react";
import { getDevices } from "../api/client";

interface DeviceInventoryProps {
  selectedDeviceId: string | null;
  setSelectedDeviceId: (id: string | null) => void;
}

interface Device {
  id: string;
  hostname: string;
  ip: string;
  type: string;
  site: string;
  status: "up" | "down" | "unreachable";
  cpu: string;
  mem: string;
  uptime: string;
  lastSeen: string;
  vendor: string;
}

const mapResponseDevice = (d: {
  id: string;
  hostname: string;
  ip: string;
  type: string;
  site: string;
  status: "up" | "down" | "unreachable";
  cpu: string;
  mem: string;
  lastSeen: string;
}): Device => ({
  id: d.id,
  hostname: d.hostname,
  ip: d.ip || "",
  type: d.type,
  site: d.site || "",
  status: d.status,
  cpu: d.cpu || "",
  mem: d.mem || "",
  uptime: "—",
  lastSeen: d.lastSeen || "—",
  vendor: "—",
});

const DeviceInventory: React.FC<DeviceInventoryProps> = ({
  setSelectedDeviceId,
}) => {
  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState<string | null>(null);
  const [vendorFilter, setVendorFilter] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState<string | null>(null);
  const [siteFilter, setSiteFilter] = useState<string | null>(null);

  const [isLoading, setIsLoading] = useState(true);
  const [apiError, setApiError] = useState<string | null>(null);
  const [list, setList] = useState<{
    data: Device[];
    total: number;
    page: number;
    pageSize: number;
  }>({
    data: [],
    total: 0,
    page: 1,
    pageSize: 50,
  });
  const [page, setPage] = useState(1);
  const abortRef = useRef<AbortController | null>(null);
  let staleId = 0;

  useEffect(() => {
    abortRef.current = new AbortController();
    fetchDevices();
    return () => {
      if (abortRef.current) {
        abortRef.current.abort();
      }
    };
  }, []);

  const fetchDevices = async (overwrite = false) => {
    if (abortRef.current) {
      abortRef.current.abort();
    }
    abortRef.current = new AbortController();

    const reqId = Date.now();
    if (overwrite || reqId > staleId) {
      staleId = reqId;
      setIsLoading(true);
      setApiError(null);
      try {
        const hostname = searchTerm.trim().length > 0 ? searchTerm : undefined;
        const status = statusFilter || undefined;

        const response = await getDevices(page, 50, status, undefined, hostname, abortRef.current.signal);

        const mapped = response.data.map(mapResponseDevice);
        setList({
          data: mapped,
          total: response.total,
          page: response.page,
          pageSize: response.page_size,
        });
        setIsLoading(false);
        staleId = Date.now();
      } catch (error: any) {
        if (error.name !== "AbortError") {
          setApiError(
            error instanceof Error ? error.message : "Failed to load devices",
          );
        }
        setList({
          data: [],
          total: 0,
          page: 1,
          pageSize: 50,
        });
        setIsLoading(false);
      }
    }
  };

  useEffect(() => {
    return () => {
      if (abortRef.current) {
        abortRef.current.abort();
      }
    };
  }, []);

  const goToPage = (targetPage: number) => {
    const maxPage = Math.max(1, Math.ceil(list.total / 50));
    if (targetPage >= 1 && targetPage <= maxPage) {
      setPage(targetPage);
    }
  };

  const handlePrev = () => {
    goToPage(page - 1);
  };

  const handleNext = () => {
    goToPage(page + 1);
  };

  const handledSearch = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.value;
    setSearchTerm(value);
    setPage(1);
    fetchDevices(true);
  };

  const handledStatusChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const value = e.target.value;
    if (value === "") {
      setStatusFilter(null);
    } else {
      setStatusFilter(value as "up" | "down");
    }
    setPage(1);
    fetchDevices(true);
  };

  const handledVendorChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const value = e.target.value;
    if (value === "") {
      setVendorFilter(null);
    } else {
      setVendorFilter(value);
    }
    applyClientSideFilters();
  };

  const handledTypeChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const value = e.target.value;
    if (value === "") {
      setTypeFilter(null);
    } else {
      setTypeFilter(value);
    }
    applyClientSideFilters();
  };

  const handledSiteChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const value = e.target.value;
    if (value === "") {
      setSiteFilter(null);
    } else {
      setSiteFilter(value);
    }
    applyClientSideFilters();
  };

  const applyClientSideFilters = () => {
    let filtered = list.data;

    if (typeFilter) {
      filtered = filtered.filter(
        (d) => d.type.toLowerCase() === typeFilter.toLowerCase(),
      );
    }

    if (siteFilter) {
      filtered = filtered.filter((d) => d.site === siteFilter);
    }

    if (vendorFilter) {
      filtered = filtered.filter((d) => d.vendor === vendorFilter);
    }

    setList((prev) => ({ ...prev, data: filtered, page: 1 }));
  };

  const mappedDevices = list.data.map((d) => ({
    id: d.id,
    hostname: d.hostname,
    ip: d.ip,
    type: d.type,
    site: d.site,
    status: d.status,
    cpu: d.cpu || "--",
    mem: d.mem || "--",
    uptime: d.uptime || "--",
    lastSeen: d.lastSeen || "—",
    vendor: d.vendor || "--",
  }));

  const sortedDevices = [...mappedDevices].sort((a, b) =>
    a.hostname.localeCompare(b.hostname),
  );

  const tableRows = sortedDevices.map((device) => (
    <tr
      key={device.id}
      className="device-row"
      onClick={() => {
        setSelectedDeviceId(device.id);
      }}
    >
      <td>{device.hostname}</td>
      <td>{device.ip}</td>
      <td>{device.type}</td>
      <td>{device.site}</td>
      <td>
        <span
          className={`status-badge status-${device.status}`}
          aria-label={`Status: ${device.status}`}
        >
          {device.status}
        </span>
      </td>
      <td>{device.cpu}</td>
      <td>{device.mem}</td>
      <td>{device.uptime}</td>
      <td>{device.lastSeen}</td>
    </tr>
  ));

  const lastPage = list.total > 0 ? Math.ceil(list.total / 50) : 1;
  const startIdx = (list.page - 1) * 50 + 1;
  const endIdx = Math.min(list.page * 50, list.total);
  const isLastPage = list.page >= lastPage;
  const isFirstPage = list.page <= 1;

  return (
    <section className="device-inventory" aria-label="Device inventory">
      <h2>Device Inventory</h2>

      <div className="inventory-filters">
        <input
          type="text"
          placeholder="Search by hostname…"
          value={searchTerm}
          onChange={handledSearch}
          aria-label="Search devices"
        />
        <select
          value={statusFilter ?? "All"}
          onChange={handledStatusChange}
          aria-label="Filter by status">
          <option value="">All</option>
          <option value="up">Up</option>
          <option value="down">Down</option>
        </select>
        <select
          value={vendorFilter ?? "All"}
          onChange={handledVendorChange}
          aria-label="Filter by vendor">
          <option value="">All</option>
          <option value="Cisco">Cisco</option>
          <option value="ZTE">ZTE</option>
          <option value="Fortinet">Fortinet</option>
          <option value="Windows">Windows</option>
        </select>
        <select
          value={typeFilter ?? "All"}
          onChange={handledTypeChange}
          aria-label="Filter by device type">
          <option value="">All</option>
          <option value="router">Router</option>
          <option value="switch">Switch</option>
          <option value="firewall">Firewall</option>
          <option value="server">Server</option>
        </select>
        <select
          value={siteFilter ?? "All"}
          onChange={handledSiteChange}
          aria-label="Filter by site">
          <option value="">All</option>
          <option value="DC-01">DC-01</option>
          <option value="Edge">Edge</option>
          <option value="Perimeter">Perimeter</option>
        </select>
      </div>

      {isLoading ? (
        <p>Loading devices…</p>
      ) : apiError ? (
        <div>
          <p style={{ color: "red" }}>Error: {apiError}</p>
          <button
            onClick={() => {
              setList({
                data: [],
                total: 0,
                page: 1,
                pageSize: 50,
              });
              setPage(1);
              fetchDevices(true);
            }}
            aria-label="Retry device list load"
          >
            Retry
          </button>
        </div>
      ) : list.total === 0 ? (
        <p>No devices found. The device list is empty.</p>
      ) : (
        <div>
          <table>
            <thead>
              <tr>
                <th>Hostname</th>
                <th>Management IP</th>
                <th>Type</th>
                <th>Site</th>
                <th>Status</th>
                <th>CPU</th>
                <th>Memory</th>
                <th>Uptime</th>
                <th>Last Seen</th>
              </tr>
            </thead>
            <tbody>{tableRows}</tbody>
          </table>

          <p className="demo-data-caption">
            Showing {startIdx}-{endIdx} of {list.total} total devices·
            Page {list.page} of {lastPage} page
          </p>

          <p className="demo-data-retry">
            <button
              onClick={() => handlePrev()}
              aria-label="Previous page"
              disabled={isFirstPage}>
              Previous
            </button>
            <span>{list.page} of {lastPage}</span>
            <button
              onClick={() => handleNext()}
              aria-label="Next page"
              disabled={isLastPage}>
              Next
            </button>
          </p>
        </div>
      )}
    </section>
  );
};

export default DeviceInventory;
