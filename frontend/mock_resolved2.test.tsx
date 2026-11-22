import { it, expect, vi } from "vitest";
import { render } from "@testing-library/react";

vi.mock("./src/api/client", () => ({
  getDevices: vi.fn(),
}));

it("mock resolved value once", async () => {
  // Access the mocked function
  const mockModule = await import("./src/api/client");
  const mockGetDevices = mockModule.getDevices;
  mockGetDevices.mockResolvedValueOnce({
    data: [{ id: "1" }],
    total: 1,
    page: 1,
    page_size: 50,
  });
  const { container } = render(<></>);
  expect(container).toBeTruthy();
});
