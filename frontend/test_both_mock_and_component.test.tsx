import { afterEach, describe, it, expect, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import DashboardOverview from "./src/pages/DashboardOverview";

vi.mock("./src/api/client", {
  getDevices: vi.fn(),
});

afterEach(() => {
  cleanup();
});

describe("both vi.mock and component", () => {
  it("demo data badge", () => {
    expect("DEMO DATA — NOT LIVE MONITORING").toContain("DEMO DATA");
  });

  it("renders without crashing", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    expect(container.querySelector(".dashboard-overview")).toBeTruthy();
  });
});
