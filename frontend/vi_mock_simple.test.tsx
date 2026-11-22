import { it, expect, vi } from "vitest";

vi.mock("./src/api/client", () => ({
  getDevices: vi.fn(),
}));

it("vi.mock with simple factory", async () => {
  const { getDevices } = await import("./src/api/client");
  expect(typeof getDevices).toBe("function");
});
