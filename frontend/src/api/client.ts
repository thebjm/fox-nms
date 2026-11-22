export interface ApiHealth {
  status: string;
  api_version: string;
  app_version: string;
}

// Relative request: same-origin /api/v1/health, proxied by Vite dev server
// to the API container with no path rewrite.
export async function getApiHealth(): Promise<ApiHealth> {
  const r = await fetch("/api/v1/health");
  if (!r.ok) {
    throw new Error(`health ${r.status}`);
  }
  return (await r.json()) as ApiHealth;
}

// Relative request: same-origin /api/v1/devices/{device_id}, proxied by Vite dev server
// to the NMS API container. Returns a single device detail record.
export async function getDeviceDetail(
  deviceId: string,
  signal?: AbortSignal,
): Promise<{ data: { id: string; hostname: string; mgmt_ip: string; device_type: string; status: string; last_seen_at: string | null; created_at: string; updated_at: string } }> {
  const r = await fetch(`/api/v1/devices/${deviceId}`, { signal });
  if (r.status === 404) {
    throw { name: "NotFoundError", message: "Device not found" } as const;
  }
  if (!r.ok) {
    throw new Error(`devices ${r.status}`);
  }
  return (await r.json()) as Promise<{
    data: {
      id: string;
      hostname: string;
      mgmt_ip: string;
      device_type: string;
      status: string;
      last_seen_at: string | null;
      created_at: string;
      updated_at: string;
    };
  }>;
}

// Relative request: same-origin /api/v1/devices, proxied by Vite dev server
// to the NMS API container. Returns a paginated, filtered device list.
export async function getDevices(
  page: number,
  pageSize: number,
  status?: string | null,
  site?: string | null,
  hostname?: string,
  signal?: AbortSignal,
): Promise<{
  data: {
    id: string;
    hostname: string;
    ip: string;
    type: string;
    site: string;
    status: "up" | "down" | "unreachable";
    cpu: string;
    mem: string;
    lastSeen: string;
  }[];
  total: number;
  page: number;
  page_size: number;
}> {
  const url = new URL(`/api/v1/devices`, typeof window !== "undefined" ? window.location.origin : "");
  url.searchParams.set("page", String(page));
  url.searchParams.set("page_size", String(pageSize));
  if (status) {
    url.searchParams.set("status", status);
  }
  if (site) {
    url.searchParams.set("site", site);
  }
  if (hostname) {
    url.searchParams.set("hostname", hostname);
  }
  const r = await fetch(url, { signal });
  if (!r.ok) {
    throw new Error(`devices ${r.status}`);
  }
  return (await r.json()) as Promise<{
    data: {
      id: string;
      hostname: string;
      ip: string;
      type: string;
      site: string;
      status: "up" | "down" | "unreachable";
      cpu: string;
      mem: string;
      lastSeen: string;
    }[];
    total: number;
    page: number;
    page_size: number;
  }>;
}
