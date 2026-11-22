import {
  render,
  waitFor,
  screen,
  cleanup,
  fireEvent,
  within,
  act,
} from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import DeviceDetails from "./DeviceDetails";
import { getDeviceDetail } from "../api/client";

 // Vitest APIs (explicitly imported to resolve global-name TypeScript diagnostics)
import { vi, describe, test, expect, beforeEach, afterEach } from "vitest";

 // Backend DeviceDetailResponse schema (matches api/client.ts)
type DeviceDetailResponse = {
  data: {
    id: string;
    hostname: string;
    mgmt_ip: string;
    device_type: string;
    status: "active" | "unreachable" | "pending" | "retired";
    last_seen_at: string | null;
    created_at: string;
    updated_at: string;
  };
};

type DeviceDetailApiResponse = { data: DeviceDetailResponse["data"] };

function createDeferred<T>() {
  let resolveFn: ((value: T) => void) | undefined;
  const promise = new Promise<T>((resolve) => {
    resolveFn = resolve;
  });
  return {
    promise,
    resolve: (value: T) => {
      resolveFn?.(value);
    },
  };
}

const mockDeviceDetailResponse = (overrides: Partial<DeviceDetailResponse["data"]> = {}): DeviceDetailResponse["data"] => ({
  id: "dev-001",
  hostname: "nms-core-01",
  mgmt_ip: "10.0.1.1",
  device_type: "switch" as const,
  status: "active" as const,
  last_seen_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  ...overrides,
});

const mockDeviceDetailResponsePending = (): DeviceDetailResponse["data"] => ({
  id: "dev-002",
  hostname: "nms-core-02",
  mgmt_ip: "10.0.1.2",
  device_type: "router" as const,
  status: "pending" as const,
  last_seen_at: null,
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
});

const mockDeviceDetailResponseRetired = (): DeviceDetailResponse["data"] => ({
  id: "dev-003",
  hostname: "nms-core-03",
  mgmt_ip: "10.0.1.3",
  device_type: "firewall" as const,
  status: "retired" as const,
  last_seen_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
});

const mockDeviceDetailResponseUnreachable = (): DeviceDetailResponse["data"] => ({
  id: "dev-004",
  hostname: "nms-core-04",
  mgmt_ip: "10.0.1.4",
  device_type: "server" as const,
  status: "unreachable" as const,
  last_seen_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
});

// Mock getDeviceDetail - replace with real API call in production
vi.mock("../api/client", () => ({
  getDeviceDetail: vi.fn(),
  // keep other exports if needed
}));

describe("DeviceDetails component", () => {
  beforeEach(() => {
    vi.mocked(getDeviceDetail).mockReset();
  });

  afterEach(() => {
    cleanup();
  });

  test("API request on initial render with selectedDeviceId", async () => {
    const onChange = vi.fn();
    vi.mocked(getDeviceDetail).mockResolvedValueOnce({
      data: mockDeviceDetailResponse(),
    });

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={onChange}
      />
    );

    await waitFor(() => {
      expect(getDeviceDetail).toHaveBeenCalledWith(
        "dev-001",
        expect.any(AbortSignal),
      );
    });
  });

  test("successful response and correct field mapping", async () => {
    const timestamps = {
      last_seen_at: "2026-01-01T00:00:00.000Z",
      created_at: "2026-01-01T00:00:00.000Z",
      updated_at: "2026-01-02T00:00:00.000Z",
    };
    vi.mocked(getDeviceDetail).mockResolvedValueOnce({
      data: mockDeviceDetailResponse(timestamps),
    });

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    await waitFor(() =>
      expect(getDeviceDetail).toHaveBeenCalledWith(
        "dev-001",
        expect.any(AbortSignal),
      ),
    );

    expect(
      await screen.findByText("Device Detail — nms-core-01"),
    ).toBeInTheDocument();
    expect(screen.getByText("10.0.1.1")).toBeInTheDocument();
    expect(screen.getByText("switch")).toBeInTheDocument();
    expect(screen.getByLabelText("Status: Active")).toBeInTheDocument();
    expect(
      screen.getByText(`Created: ${timestamps.created_at}`),
    ).toBeInTheDocument();
    expect(
      screen.getByText(`Last updated: ${timestamps.updated_at}`),
    ).toBeInTheDocument();
    expect(screen.getByText(timestamps.last_seen_at)).toBeInTheDocument();
  });

  test("all four backend status values", async () => {
    const cases: {
      label: string;
      response: DeviceDetailResponse["data"];
    }[] = [
      {
        label: "Active",
        response: mockDeviceDetailResponse({ status: "active" }),
      },
      {
        label: "Unreachable",
        response: mockDeviceDetailResponseUnreachable(),
      },
      { label: "Pending", response: mockDeviceDetailResponsePending() },
      { label: "Retired", response: mockDeviceDetailResponseRetired() },
    ];

    for (const { label, response } of cases) {
      vi.mocked(getDeviceDetail).mockResolvedValueOnce({ data: response });

      const { unmount } = render(
        <DeviceDetails
          selectedDeviceId="dev-001"
          setSelectedDeviceId={vi.fn()}
        />
      );

      expect(
        await screen.findByLabelText(`Status: ${label}`),
      ).toBeInTheDocument();
      unmount();
    }
  });

  test("loading state", () => {
    const pending = new Promise<DeviceDetailApiResponse>(() => {});
    vi.mocked(getDeviceDetail).mockReturnValueOnce(pending);

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    expect(screen.getByLabelText("Device detail loading")).toBeInTheDocument();
    expect(screen.getByText("Loading device data…")).toBeInTheDocument();
  });

  test("HTTP 404 state", async () => {
    vi.mocked(getDeviceDetail).mockRejectedValueOnce({
      name: "NotFoundError",
      message: "Device not found",
    });

    render(
      <DeviceDetails
        selectedDeviceId="dev-nonexistent"
        setSelectedDeviceId={vi.fn()}
      />
    );

    expect(await screen.findByLabelText("Device not found")).toBeInTheDocument();
    expect(screen.getByText("Device not found.")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Back to Inventory" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry" }),
    ).not.toBeInTheDocument();
  });

  test("network/server error", async () => {
    vi.mocked(getDeviceDetail).mockRejectedValueOnce(new Error("Network error"));

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    expect(
      await screen.findByLabelText("Device detail error"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Error: Network error/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Back to Inventory" }),
    ).toBeInTheDocument();
  });

  test("retry after failure", async () => {
    vi.mocked(getDeviceDetail)
      .mockRejectedValueOnce(new Error("Network error"))
      .mockResolvedValueOnce({ data: mockDeviceDetailResponse() });

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    const retryButton = await screen.findByRole("button", { name: "Retry" });
    expect(screen.getByText(/Error: Network error/)).toBeInTheDocument();

    fireEvent.click(retryButton);

    expect(
      await screen.findByText("Device Detail — nms-core-01"),
    ).toBeInTheDocument();
    expect(getDeviceDetail).toHaveBeenCalledTimes(2);
    expect(vi.mocked(getDeviceDetail).mock.calls[1][0]).toBe("dev-001");
    expect(vi.mocked(getDeviceDetail).mock.calls[1][1]).toBeInstanceOf(
      AbortSignal,
    );
  });

  test("request cancellation on unmount", () => {
    const pending = new Promise<DeviceDetailApiResponse>(() => {});
    vi.mocked(getDeviceDetail).mockReturnValueOnce(pending);

    const { unmount } = render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    const signal = vi.mocked(getDeviceDetail).mock.calls[0][1];
    expect(signal).toBeInstanceOf(AbortSignal);
    expect(signal?.aborted).toBe(false);

    unmount();

    expect(signal?.aborted).toBe(true);
  });

  test("request cancellation on selectedDeviceId change", () => {
    vi.mocked(getDeviceDetail)
      .mockReturnValueOnce(new Promise<DeviceDetailApiResponse>(() => {}))
      .mockReturnValueOnce(new Promise<DeviceDetailApiResponse>(() => {}));

    const { rerender } = render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    const firstSignal = vi.mocked(getDeviceDetail).mock.calls[0][1];
    expect(firstSignal).toBeInstanceOf(AbortSignal);
    expect(firstSignal?.aborted).toBe(false);

    rerender(
      <DeviceDetails selectedDeviceId="dev-002" setSelectedDeviceId={vi.fn()} />,
    );

    expect(getDeviceDetail).toHaveBeenCalledTimes(2);
    expect(vi.mocked(getDeviceDetail).mock.calls[1][0]).toBe("dev-002");
    expect(firstSignal?.aborted).toBe(true);

    const secondSignal = vi.mocked(getDeviceDetail).mock.calls[1][1];
    expect(secondSignal).toBeInstanceOf(AbortSignal);
    expect(secondSignal?.aborted).toBe(false);
  });

  test("AbortError is ignored without rendering a network error", async () => {
    let rejectRequest: ((reason: unknown) => void) | undefined;
    const request = new Promise<DeviceDetailApiResponse>((_resolve, reject) => {
      rejectRequest = reject;
    });
    vi.mocked(getDeviceDetail).mockReturnValueOnce(request);

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    await waitFor(() => expect(getDeviceDetail).toHaveBeenCalledTimes(1));

    await act(async () => {
      rejectRequest?.({ name: "AbortError" });
      await request.catch(() => undefined);
    });

    expect(screen.getByLabelText("Device detail loading")).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Device detail error"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/Error:/)).not.toBeInTheDocument();
  });

  test("loading state replaces previous device data when selectedDeviceId changes", async () => {
    const first = createDeferred<DeviceDetailApiResponse>();
    const second = createDeferred<DeviceDetailApiResponse>();

    vi.mocked(getDeviceDetail)
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);

    const { rerender } = render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    first.resolve({ data: mockDeviceDetailResponse() });
    expect(
      await screen.findByText("Device Detail — nms-core-01"),
    ).toBeInTheDocument();
    expect(screen.getByText("10.0.1.1")).toBeInTheDocument();

    rerender(
      <DeviceDetails selectedDeviceId="dev-002" setSelectedDeviceId={vi.fn()} />,
    );

    expect(getDeviceDetail).toHaveBeenCalledTimes(2);
    expect(screen.getByLabelText("Device detail loading")).toBeInTheDocument();
    expect(
      screen.queryByText("Device Detail — nms-core-01"),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("10.0.1.1")).not.toBeInTheDocument();

    const secondSignal = vi.mocked(getDeviceDetail).mock.calls[1][1];
    expect(secondSignal).toBeInstanceOf(AbortSignal);
    expect(secondSignal?.aborted).toBe(false);
  });

  test("stale response cannot overwrite newer device data", async () => {
    const first = createDeferred<DeviceDetailApiResponse>();
    const second = createDeferred<DeviceDetailApiResponse>();

    vi.mocked(getDeviceDetail)
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);

    const { rerender } = render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    expect(getDeviceDetail).toHaveBeenCalledTimes(1);
    rerender(
      <DeviceDetails selectedDeviceId="dev-002" setSelectedDeviceId={vi.fn()} />,
    );
    expect(getDeviceDetail).toHaveBeenCalledTimes(2);

    second.resolve({
      data: mockDeviceDetailResponse({ id: "dev-002", hostname: "nms-core-02" }),
    });
    expect(
      await screen.findByText("Device Detail — nms-core-02"),
    ).toBeInTheDocument();

    first.resolve({
      data: mockDeviceDetailResponse({ id: "dev-001", hostname: "nms-core-01" }),
    });
    await waitFor(() =>
      expect(
        screen.queryByText("Device Detail — nms-core-01"),
      ).not.toBeInTheDocument(),
    );
    expect(
      screen.getByText("Device Detail — nms-core-02"),
    ).toBeInTheDocument();
  });

  test("back button invokes existing callback", async () => {
    const onChange = vi.fn();
    vi.mocked(getDeviceDetail).mockResolvedValueOnce({
      data: mockDeviceDetailResponse(),
    });

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={onChange}
      />
    );

    expect(
      await screen.findByText("Device Detail — nms-core-01"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to Inventory" }));
    expect(onChange).toHaveBeenCalledWith(null);
  });

  test("missing last_seen_at is handled correctly", async () => {
    vi.mocked(getDeviceDetail).mockResolvedValueOnce({
      data: mockDeviceDetailResponse({ last_seen_at: null }),
    });

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    const heading = await screen.findByRole("heading", {
      name: "Last Successful Poll",
    });
    const section = heading.parentElement;
    expect(section).toBeInstanceOf(HTMLElement);
    if (section instanceof HTMLElement) {
      expect(
        within(section).getByText("Not available from current backend API."),
      ).toBeInTheDocument();
    }
  });

  test("no fabricated vendor/model/site/CPU/memory/availability/alerts/interfaces are rendered", async () => {
    vi.mocked(getDeviceDetail).mockResolvedValueOnce({
      data: mockDeviceDetailResponse(),
    });

    render(
      <DeviceDetails
        selectedDeviceId="dev-001"
        setSelectedDeviceId={vi.fn()}
      />
    );

    expect(
      await screen.findByText("Device Detail — nms-core-01"),
    ).toBeInTheDocument();

    expect(screen.queryByText("Cisco")).not.toBeInTheDocument();
    expect(screen.queryByText("Vendor")).not.toBeInTheDocument();
    expect(screen.queryByText("Model")).not.toBeInTheDocument();
    expect(screen.queryByText("Location")).not.toBeInTheDocument();
    expect(screen.queryByText("CPU")).not.toBeInTheDocument();
    expect(screen.queryByText("Memory")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Historical availability"),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/severity/i)).not.toBeInTheDocument();
    expect(
      screen.getAllByText("Not available from current backend API.").length,
    ).toBeGreaterThan(0);
  });
});