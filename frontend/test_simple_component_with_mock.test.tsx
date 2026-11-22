import { it, expect, vi } from "vitest";

vi.mock("./src/api/client", {
  getDevices: vi.fn(),
});

it("component with vi.mock", async () => {
  const { getDevices } = await import("./src/api/client");
  expect(typeof getDevices).toBe("function");
});