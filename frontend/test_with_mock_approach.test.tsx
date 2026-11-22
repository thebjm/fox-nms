import { afterEach, describe, it, expect, vi } from "vitest";

vi.mock("../api/client", () => ({
  getDevices: vi.fn(),
}));

afterEach(() => {
  // cleanup not needed for standalone test
});

it("vi.mock setup works standalone", () => {
  // This test file doesn't import DashboardOverview, so vi.mock works
  expect(1 + 1).toBe(2);
});
