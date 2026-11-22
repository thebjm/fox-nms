import { describe, it, expect, vi } from "vitest";

vi.mock("./src/api/client", {
  getDevices: vi.fn(),
});

describe("mock approval", () => {
  it("simple mock works", async () => {
    const { getDevices } = await import("./src/api/client");
    getDevices.mockResolvedValueOnce({
      data: [{ id: "1" }],
      total: 1,
      page: 1,
      page_size: 50,
    });
    expect(getDevices).toBeDefined();
  });
});