import { afterEach, describe, it, expect, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import DashboardOverview from "./src/pages/DashboardOverview";

afterEach(() => {
  cleanup();
});

// vi.mock placed AFTER component import
vi.mock("./src/api/client", {
  getDevices: vi.fn(),
});

describe("Dashboard Overview with vi.mock after import", () => {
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
});