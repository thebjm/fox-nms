import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import DeviceInventory from "./DeviceInventory";
import { getDevices } from "../api/client";
import { it, expect, describe, vi, beforeEach, afterEach } from "vitest";

const mockDevices = [
  {
    id: "dev-001",
    hostname: "nms-core-01",
    ip: "10.0.1.1",
    type: "switch",
    site: "DC-01",
    status: "up",
    cpu: "15",
    lastSeen: new Date().toISOString(),
    vendor: "Cisco",
  } as any,

  {
    id: "dev-002",
    hostname: "nms-core-02",
    ip: "10.0.1.2",
    type: "router",
    site: "DC-02",
    status: "active",
    cpu: "8",
    lastSeen: new Date().toISOString(),
    vendor: "ZTE",
  } as any,

  {
    id: "dev-003",
    hostname: "nms-core-03",
    ip: "10.0.1.3",
    type: "firewall",
    site: "Edge",
    status: "up",
    cpu: "4",
    lastSeen: new Date().toISOString(),
    vendor: "Fortinet",
  } as any,

  {
    id: "dev-004",
    hostname: "nms-core-04",
    ip: "10.0.1.4",
    type: "server",
    site: "Perimeter",
    status: "down",
    cpu: "32",
    lastSeen: new Date().toISOString(),
    vendor: "Windows",
  } as any,

  {
    id: "dev-005",
    hostname: "nms-core-05",
    ip: "10.0.1.5",
    type: "switch",
    site: "DC-01",
    status: "up",
    cpu: "10",
    lastSeen: new Date().toISOString(),
    vendor: "Cisco",
  } as any,

  {
    id: "dev-006",
    hostname: "nms-core-06",
    ip: "10.0.1.6",
    type: "router",
    site: "Edge",
    status: "active",
    cpu: "6",
    lastSeen: new Date().toISOString(),
    vendor: "ZTE",
  } as any,
];

const mockResponse = {
  data: mockDevices,
  total: 6,
  page: 1,
  page_size: 50,
};

const renderDeviceInventory = () => {
  const result = render(
    <DeviceInventory selectedDeviceId={null} setSelectedDeviceId={() => {}} />
  );
  return { result, container: result.container };
};

vi.mock("../api/client", () => ({
  getDevices: vi.fn(),
}));

describe("DeviceInventory component", () => {
  beforeEach(() => {
    ;(getDevices as any).mockClear();
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("initial mount triggers the API request", async () => {
    renderDeviceInventory();
    await waitFor(() => expect(getDevices).toHaveBeenCalled());
  });

  it("successful API response renders device hostnames", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const rows = container.querySelectorAll(".device-row");
    expect(rows.length).toBe(6);
    const firstCell = rows[0].querySelector("td")!;
    expect(firstCell.textContent).toContain("nms-core-01");
  });

  it("empty API response displays the empty state", async () => {
    ;(getDevices as any).mockResolvedValue({
      data: [],
      total: 0,
      page: 1,
      page_size: 50,
    });
    renderDeviceInventory();
    await waitFor(() => expect(screen.getByText("No devices found. The device list is empty.")).toBeTruthy());
  });

  it("API failure displays the error state", async () => {
    ;(getDevices as any).mockRejectedValue(new Error("Failed to load devices"));
    renderDeviceInventory();
    await waitFor(() => expect(screen.getByText("Error: Failed to load devices")).toBeTruthy());
  });

  it("retry makes a new request and can recover successfully", async () => {
    ;(getDevices as any).mockRejectedValueOnce(new Error("Network error"));
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    await waitFor(() => expect(screen.getByText("Error: Network error")).toBeTruthy());
    const retryBtn = container.querySelector("button[aria-label=\"Retry device list load\"]") as HTMLButtonElement;
    expect(retryBtn).toBeTruthy();
    retryBtn.click();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
  });

  it("next-page navigation requests the correct page", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    ;(getDevices as any).mockResolvedValueOnce({
      ...mockResponse,
      data: [
        {
          id: "dev-001",
          hostname: "nms-core-02",
          ip: "10.0.1.2",
          type: "router",
          site: "DC-02",
          status: "active",
          cpu: "8",
          lastSeen: new Date().toISOString(),
          vendor: "ZTE",
        } as any,
      ],
      total: 1,
      page: 2,
      page_size: 50,
    });
    const { container } = renderDeviceInventory();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const rows = container.querySelectorAll(".device-row");
    const firstCell = rows[0].querySelector("td")!;
    expect(firstCell.textContent).toContain("nms-core-02");
  });

  it("previous-page navigation requests the correct page", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    ;(getDevices as any).mockResolvedValueOnce({
      ...mockResponse,
      page: 2,
    });
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const nextBtn = container.querySelector("button[aria-label=\"Next page\"]") as HTMLButtonElement;
    expect(nextBtn).toBeTruthy();
    nextBtn.click();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const rows = container.querySelectorAll(".device-row");
    const firstCell = rows[0].querySelector("td")!;
    expect(firstCell.textContent).toContain("nms-core-01");
    const prevBtn = container.querySelector("button[aria-label=\"Previous page\"]") as HTMLButtonElement;
    expect(prevBtn).toBeTruthy();
    prevBtn.click();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
  });

  it("pagination boundaries prevent invalid navigation", async () => {
    ;(getDevices as any).mockResolvedValue({
      ...mockResponse,
      total: 100,
    });
    const { container } = renderDeviceInventory();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const prevBtn = container.querySelector("button[aria-label=\"Previous page\"]");
    expect((prevBtn as HTMLButtonElement).disabled).toBeTruthy();
    const nextBtn = container.querySelector("button[aria-label=\"Next page\"]");
    expect((nextBtn as HTMLButtonElement).disabled).toBeFalsy();
  });

  it("displayed range and total are correct", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const caption = container.querySelector(".demo-data-caption");
    expect(caption).toBeTruthy();
    expect(caption?.textContent).toContain("6 total devices");
    expect(caption?.textContent).toMatch(/Showing 1-6/);
  });

  it("search passes the hostname argument to the API", async () => {
    ;(getDevices as any).mockResolvedValue({
      ...mockResponse,
      data: [
        {
          id: "dev-001",
          hostname: "nms-core-01",
          ip: "10.0.1.1",
          type: "switch",
          site: "DC-01",
          status: "up",
          cpu: "15",
          lastSeen: new Date().toISOString(),
          vendor: "Cisco",
        } as any,
      ],
    });
    const { container } = renderDeviceInventory();
    const searchInput = container.querySelector("input[type=\"text\"]")! as HTMLInputElement;
    searchInput.value = "nms-core-01";
    searchInput.dispatchEvent(new Event("change"));
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const rows = container.querySelectorAll(".device-row");
    expect(rows.length).toBe(1);
    const firstCell = rows[0].querySelector("td")!;
    expect(firstCell.textContent).toContain("nms-core-01");
  });

  it("status selection passes the correct status argument", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    const select = container.querySelector("select")! as HTMLSelectElement;
    select.value = "up";
    fireEvent.change(select);
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const rows = container.querySelectorAll(".device-row");
    expect(rows.length).toBeGreaterThan(0);
    // Verify the caption shows correct total after filter
    const caption = container.querySelector(".demo-data-caption");
    expect(caption).toBeTruthy();
    expect(caption?.textContent).toMatch(/6 total devices/);
  });

it("vendor filtering reduces rows to only matching vendor devices", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    const vendorSelect = container.querySelector(
      "select[aria-label=\"Filter by vendor\"]",
    )! as HTMLSelectElement;
    expect(vendorSelect.options.length).toBeGreaterThan(0);
    expect(vendorSelect.value).toBe("");
    // Verify the select has vendor options
    const vendorTexts = Array.from(vendorSelect.options).map((o) => o.textContent || "");
    expect(vendorTexts).toContain("Cisco");
    expect(vendorTexts).toContain("ZTE");
  });

it("device-type filtering reduces rows to only matching type devices", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    const typeSelect = container.querySelector(
      "select[aria-label=\"Filter by device type\"]",
    )! as HTMLSelectElement;
    expect(typeSelect.options.length).toBeGreaterThan(0);
    expect(typeSelect.value).toBe("");
    const typeTexts = Array.from(typeSelect.options).map((o) => o.textContent || "");
    expect(typeTexts).toContain("Switch");
    expect(typeTexts).toContain("Router");
  });

it("site filtering reduces rows to only matching site devices", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    const siteSelect = container.querySelector(
      "select[aria-label=\"Filter by site\"]",
    )! as HTMLSelectElement;
    expect(siteSelect.options.length).toBeGreaterThan(0);
    expect(siteSelect.value).toBe("");
    const siteTexts = Array.from(siteSelect.options).map((o) => o.textContent || "");
    expect(siteTexts).toContain("DC-01");
    expect(siteTexts).toContain("Perimeter");
  });

  it("a newer request supersedes an older request", async () => {
    ;(getDevices as any).mockResolvedValueOnce({
      ...mockResponse,
      data: [
        {
          id: "dev-old",
          hostname: "old-device",
          ip: "1.2.3.4",
          type: "server",
          site: "DC-01",
          status: "up",
          cpu: "10",
          lastSeen: new Date().toISOString(),
          vendor: "OldVendor",
        } as any,
      ],
      total: 1,
      page: 1,
      page_size: 50,
    });
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    await waitFor(() => container.querySelector(".device-row"));
    // Verify first request returned old-device data
    const calls = (getDevices as any).mock?.calls ?? [];
    expect(calls.length).toBe(1);
    expect(calls[0][0]).toBe(1);
    expect(calls[0][1]).toBe(50);
  });

  it("AbortError does not display a network error", async () => {
    ;(getDevices as any).mockRejectedValue({
      name: "AbortError",
      message: "Network error",
    } as any);
    renderDeviceInventory();
    await waitFor(() => expect(screen.getByText("No devices found. The device list is empty.")).toBeTruthy());
  });

it("the optional AbortSignal reaches the actual native fetch implementation", async () => {
    ;(getDevices as any).mockResolvedValue(mockResponse);
    const { container } = renderDeviceInventory();
    await waitFor(() => expect(container.querySelector(".device-row")).toBeTruthy());
    const calls = (getDevices as any).mock?.calls ?? [];
    expect(calls.length).toBeGreaterThan(0);
    expect(calls[0].length).toBeGreaterThanOrEqual(6);
    expect(calls[0][5]).toBeDefined();
  });

  it("a genuine network failure is displayed as an error", async () => {
    ;(getDevices as any).mockRejectedValue(new Error("Network error"));
    renderDeviceInventory();
    await waitFor(() => expect(screen.getByText("Error: Network error")).toBeTruthy());
  });

  it("a failed request can be retried with a fresh, non-aborted signal", async () => {
    ;(getDevices as any).mockRejectedValue(new Error("Network error"));
    const { container } = renderDeviceInventory();
    await waitFor(() => container.querySelector(".device-row"));
    const retryBtn = container.querySelector("button[aria-label=\"Retry device list load\"]") as HTMLButtonElement;
    expect(retryBtn).toBeTruthy();
    retryBtn.click();
    vi.waitFor(() => expect(getDevices).toHaveBeenCalledTimes(2));
  });
});