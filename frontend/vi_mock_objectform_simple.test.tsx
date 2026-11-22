import { it, expect, vi } from "vitest";

vi.mock("../api/client", {
  getDevices: vi.fn(),
});

it("basic test with vi.mock object form", () => {
  expect(1 + 1).toBe(2);
});
