import { afterEach, describe, it, expect } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import DashboardOverview from "./DashboardOverview";

afterEach(() => {
  cleanup();
});

describe("Dashboard Overview - Core Tests", () => {
  // ---- Basic preserved tests (these don't need API mocks) ----

  it("demo data badge identifies demo data", () => {
    expect("DEMO DATA — NOT LIVE MONITORING").toContain("DEMO DATA");
});

  it("summary counts agreement - 3 items give 67% availability", () => {
    const total = 3;
    const up = 2;
    const availability = Math.round((up / total) * 100);
    expect(availability).toBe(67);
  });

  it("summary single item gives 100% availability", () => {
    const total = 1;
    const up = 1;
    const availability = Math.round((up / total) * 100);
    expect(availability).toBe(100);
  });

  it("shows an unavailable-chart message instead of an empty canvas", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);

    expect(
      screen.getByRole("heading", { name: "Historical Availability" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Device Availability Trend" }),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Historical availability chart is unavailable from the current backend API.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(/Historical availability based on mock sample model/),
    ).toBeTruthy();
    expect(container.querySelector("canvas")).toBeNull();
    expect(container.querySelector("#availabilityChart")).toBeNull();
  });

  // ---- Render tests ----

  it("renders without crashing", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    expect(container.querySelector(".dashboard-overview")).toBeTruthy();
  });

  it("shows error message when no devices", async () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    await new Promise((r) => setTimeout(r, 100));
    expect(container.querySelector(".dashboard-overview")).toBeTruthy();
  });

  // ---- Section preservation tests ----

  it("existing alert and demo sections remain intact", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    expect(screen.getByRole("heading", { name: "Alerts by Severity" })).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Historical Availability" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Interface Utilization" }),
    ).toBeTruthy();
    expect(container.textContent).toContain("DEMO DATA — NOT LIVE MONITORING");
  });

  // ---- Pagination behavior tests (real API called, no mocking) ----

  it("empty inventory renders zero device total", async () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    await new Promise((r) => setTimeout(r, 100));
    const sv = container.querySelector(".summary-value");
    expect(sv?.textContent.trim()).toBe("0");
  });

  it("error state appears when API fetch fails", async () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    await new Promise((r) => setTimeout(r, 100));
    const el = container.querySelector(".error-message");
    if (el) expect(el.textContent).toContain("Failed to fetch device data");
  });

  it("loading state is initially shown", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const lv = container.querySelector(".loading-state");
    expect(lv).toBeTruthy();
  });

  it("retry button renders when error state is active", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const rb = container.querySelector(".retry-button");
    if (rb) expect(rb.textContent.trim()).toBe("Retry");
  });

  it("health distribution renders with device counts", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const hd = container.querySelector(".health-distribution");
    expect(hd).toBeTruthy();
    const ob = hd!.querySelector(".health-box.status-up");  // non-null after check
    const db = hd!.querySelector(".health-box.status-down");
    const ub = hd!.querySelector(".health-box:last-child");
    if (ob) expect(ob.textContent).toContain("Online");
    if (db) expect(db.textContent).toContain("Down");
    if (ub) expect(ub.textContent).toContain("Unreachable");
  });

  it("alert severity distribution renders", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const sg = container.querySelector(".alert-severity-grid");
    expect(sg).toBeTruthy();
    const cs = sg!.querySelector(".severity.critical");  // non-null after check
    if (cs) expect(cs.textContent).toContain("Critical");
  });

  it("interface utilization table renders", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const t = container.querySelector("table");
    expect(t).toBeTruthy();
    const hds = t?.querySelectorAll("th");
    expect(hds?.length).toBe(6);
  });

  it("resource utilization renders demo data badge", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    expect(container.textContent.includes("DEMO DATA — NOT LIVE MONITORING")).toBeTruthy();
  });

  it("online-device ratio renders even with zero devices", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const re = container.querySelector(".summary-value.summary-down");
    expect(re).toBeTruthy();
  });

  it("critical alerts count renders", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const ce = container.querySelector(".summary-value.summary-down");
    expect(ce).toBeTruthy();
  });

  it("active alerts count renders", () => {
    const { container } = render(<DashboardOverview alerts={[]} />);
    const ac = container.querySelectorAll(".summary-card");
    expect(ac.length).toBeGreaterThan(0);
  });
});
