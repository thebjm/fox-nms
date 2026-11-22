import { render } from "@testing-library/react";
import { it, expect } from "vitest";
import DashboardOverview from "./src/pages/DashboardOverview";

// Test that just checks rendering without mocking
it("renders DashboardOverview", () => {
  const { container } = render(<DashboardOverview alerts={[]} />);
  expect(container.querySelector(".dashboard-overview")).toBeTruthy();
});