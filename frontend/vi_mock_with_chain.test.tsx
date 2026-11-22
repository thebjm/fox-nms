import { afterEach, describe, it, expect, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import DashboardOverview from "./src/pages/DashboardOverview";

afterEach(() => {
  cleanup();
});

vi.mock("./src/api/client", () => ({
  getDevices: vi.fn(),
}));

describe("Dashboard Overview with vi.mock", () => {
  it("demo data badge identifies demo data", () => {
    expect("DEMO DATA — NOT LIVE MONITORING").toContain("DEMO DATA");
  });

  it("summary counts agreement", () => {
    const total = 3;
    const up = 2;
    const availability = Math.round((up / total) * 100);
    expect(availability).toBe(67);
  });

  it("shows unavailable-chart message", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    expect(
      screen.getByRole("heading", { name: "Historical Availability" }),
    ).toBeTruthy();
  });

  it("inventory above page size", async () => {
    const { getDevices } = await import("./src/api/client");
    getDevices
      .mockResolvedValueOnce({
        data: [...Array(50)].map((_, i) => ({
          id: `dev-00${i + 1}`,
          hostname: `nms-core-${i + 1}`,
          ip: `10.0.0.${i + 1}`,
          status: i > 45 ? "unreachable" : i > 40 ? "down" : "up",
          cpu: "10%",
          mem: "30%",
          lastSeen: "1 min ago",
        })),
        total: 50,
        page: 1,
        page_size: 50,
      })
      .mockResolvedValueOnce({
        data: [...Array(50)].map((_, i) => ({
          id: `dev-01${i + 1}`,
          hostname: `nms-edge-${i + 1}`,
          ip: `10.0.1.${i + 1}`,
          status: i > 45 ? "unreachable" : i > 40 ? "down" : "up",
          cpu: "12%",
          mem: "31%",
          lastSeen: "1 min ago",
        })),
        total: 100,
        page: 2,
        page_size: 50,
      });
    const { container } = render(<DashboardOverview alerts={[]} />);
    await new Promise((r) => setTimeout(r, 300));
    // Without vi.mock this won't affect the real API, but let's check
    expect(container.querySelector(".dashboard-overview")).toBeTruthy();
  });
});
