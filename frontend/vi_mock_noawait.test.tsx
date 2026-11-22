import { it, expect, vi } from "vitest";

vi.mock("../api/client", () => ({
  getDevices: vi.fn(),
}));

it("vi.mock without await", () => {
  // Test runs without dynamic import
  expect(1 + 1).toBe(2);
});
