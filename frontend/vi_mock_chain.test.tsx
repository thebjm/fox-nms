import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("./src/api/client", {
  getDevices: vi.fn(),
});

describe("mock chain", () => {
  it("single mockResolvedValueOnce", async () => {
    const { getDevices } = await import("./src/api/client");
    getDevices.mockResolvedValueOnce({
      data: [{ id: "1" }],
      total: 1,
      page: 1,
      page_size: 50,
    });
    const { container } = render(<></>);
    expect(container).toBeTruthy();
  });

  it("two mockResolvedValueOnce chained", async () => {
    const { getDevices } = await import("./src/api/client");
    getDevices
      .mockResolvedValueOnce({
        data: [{ id: "1" }],
        total: 1,
        page: 1,
        page_size: 50,
      })
      .mockResolvedValueOnce({
        data: [{ id: "2" }],
        total: 2,
        page: 2,
        page_size: 50,
      });
    expect(true).toBe(true);
  });
});