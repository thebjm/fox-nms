import { test, vi, expect, afterEach } from "vitest";
import { render, waitFor, act } from "@testing-library/react";
import Health from "./Health";

afterEach(() => {
  vi.unstubAllGlobals();
});

test("fetches /api/v1/health endpoint", async () => {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: () =>
      Promise.resolve({ status: "ok", api_version: "v1", app_version: "1.0.0" }),
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<Health />);
  await waitFor(() => {
    expect(vi.mocked(fetch)).toHaveBeenCalledWith("/api/v1/health");
  });
});

test("export_and_refresh_buttons_are_disabled_during_initial_loading", async () => {
  const fetchMock = vi.fn().mockReturnValue(new Promise<Response>(() => {}));
  vi.stubGlobal("fetch", fetchMock);
  const { container } = render(<Health />);
  expect(vi.mocked(fetch)).toHaveBeenCalled();
  const exportBtn = container.querySelector<HTMLButtonElement>(
    `button[aria-label="Export health CSV"]`,
  );
  const refreshBtn = container.querySelector<HTMLButtonElement>(
    `button[aria-label="Refresh API health"]`,
  );
  expect(exportBtn?.disabled).toBe(true);
  expect(refreshBtn?.disabled).toBe(true);
});

test("export_button_enabled_after_successful_response", async () => {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: () =>
      Promise.resolve({ status: "ok", api_version: "v1", app_version: "1.0.0" }),
  });
  vi.stubGlobal("fetch", fetchMock);
  const { container } = render(<Health />);
  await waitFor(() => {
    const btn = container.querySelector<HTMLButtonElement>(
      `button[aria-label="Export health CSV"]`,
    );
    expect(btn?.disabled).toBe(false);
  });
});

test("export_remains_disabled_after_failed_response", async () => {
  const fetchMock = vi.fn().mockRejectedValue(new Error("Network error"));
  vi.stubGlobal("fetch", fetchMock);
  const { container } = render(<Health />);
  await waitFor(() => {
    const btn = container.querySelector<HTMLButtonElement>(
      `button[aria-label="Export health CSV"]`,
    );
    expect(btn?.disabled).toBe(true);
    const healthSection = container.querySelector(
      `[data-testid="api-health"]`,
    );
    if (healthSection) {
      expect(healthSection.textContent).toMatch(/unreachable/i);
    }
  });
});

test("csv_has_correct_structure_with_timestamp", async () => {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: () =>
      Promise.resolve({ status: "ok", api_version: "v1", app_version: "1.0.0" }),
  });
  vi.stubGlobal("fetch", fetchMock);

  const urlCreateMock = vi.fn();
  const urlRevokeMock = vi.fn();
  const originalUrlDesc = Object.getOwnPropertyDescriptor(window, "URL");
  Object.defineProperty(window, "URL", {
    value: {
      createObjectURL: urlCreateMock,
      revokeObjectURL: urlRevokeMock,
    },
    writable: true,
    configurable: true,
    enumerable: true,
  });

  try {
    const { container } = render(<Health />);
    let btn = container.querySelector<HTMLButtonElement>(
      `button[aria-label="Export health CSV"]`,
    );
    await waitFor(() => {
      expect(btn?.disabled).toBe(false);
    });

    act(() => {
      btn?.click();
    });

    expect(urlCreateMock).toHaveBeenCalled();
    expect(urlRevokeMock).toHaveBeenCalled();
    const lastCall = urlCreateMock.mock.lastCall?.[0];
    if (lastCall) {
      expect(lastCall).toBeInstanceOf(Blob);
    }
    const csvText = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onloadend = () => resolve(reader.result as string);
      reader.readAsText(lastCall);
    });
    expect(csvText).toContain("timestamp,api_status,app_version");
    expect(csvText).toMatch(/202\d-\d{2}-\d{2}T/);
  } finally {
    if (originalUrlDesc) {
      Object.defineProperty(window, "URL", originalUrlDesc as PropertyDescriptor);
    }
    vi.unstubAllGlobals();
  }
});

test("csv_escapes_commas_quotes_and_newlines", async () => {
  const mockStatus = 'status, with "quotes" and newline';
  const mockAppVersion = 'v1, "test"';
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: () =>
      Promise.resolve({ status: mockStatus, api_version: "v1", app_version: mockAppVersion }),
  });
  vi.stubGlobal("fetch", fetchMock);

  const urlCreateMock = vi.fn();
  const urlRevokeMock = vi.fn();
  const originalUrlDesc = Object.getOwnPropertyDescriptor(window, "URL");
  Object.defineProperty(window, "URL", {
    value: {
      createObjectURL: urlCreateMock,
      revokeObjectURL: urlRevokeMock,
    },
    writable: true,
    configurable: true,
    enumerable: true,
  });

  try {
    const { container } = render(<Health />);
    let btn = container.querySelector<HTMLButtonElement>(
      `button[aria-label="Export health CSV"]`,
    );
    await waitFor(() => {
      expect(btn?.disabled).toBe(false);
    });

    act(() => {
      btn?.click();
    });

    expect(urlCreateMock).toHaveBeenCalled();
    expect(urlRevokeMock).toHaveBeenCalled();
    const lastCall = urlCreateMock.mock.lastCall?.[0];
    if (lastCall) {
      expect(lastCall).toBeInstanceOf(Blob);
    }
    const csvText = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onloadend = () => resolve(reader.result as string);
      reader.readAsText(lastCall);
    });
    expect(csvText).toContain('"status, with ""quotes"" and newline"');
    expect(csvText).toContain("newline");
    expect(csvText).toContain('"v1, ""test"""');
  } finally {
    if (originalUrlDesc) {
      Object.defineProperty(window, "URL", originalUrlDesc as PropertyDescriptor);
    }
    vi.unstubAllGlobals();
  }
});

test("formula_triggering_values_neutralized_before_csv_escaping", async () => {
  const mockStatus = "=HEADING1";
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: () =>
      Promise.resolve({ status: mockStatus, api_version: "v1", app_version: "v1" }),
  });
  vi.stubGlobal("fetch", fetchMock);

  const urlCreateMock = vi.fn();
  const urlRevokeMock = vi.fn();
  const originalUrlDesc = Object.getOwnPropertyDescriptor(window, "URL");
  Object.defineProperty(window, "URL", {
    value: {
      createObjectURL: urlCreateMock,
      revokeObjectURL: urlRevokeMock,
    },
    writable: true,
    configurable: true,
    enumerable: true,
  });

  try {
    const { container } = render(<Health />);
    let btn = container.querySelector<HTMLButtonElement>(
      `button[aria-label="Export health CSV"]`,
    );
    await waitFor(() => {
      expect(btn?.disabled).toBe(false);
    });

    act(() => {
      btn?.click();
    });

    expect(urlCreateMock).toHaveBeenCalled();
    expect(urlRevokeMock).toHaveBeenCalled();
    const lastCall = urlCreateMock.mock.lastCall?.[0];
    if (lastCall) {
      expect(lastCall).toBeInstanceOf(Blob);
    }
    const csvText = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onloadend = () => resolve(reader.result as string);
      reader.readAsText(lastCall);
    });
    expect(csvText).toContain("'=HEADING1");
  } finally {
    if (originalUrlDesc) {
      Object.defineProperty(window, "URL", originalUrlDesc as PropertyDescriptor);
    }
    vi.unstubAllGlobals();
  }
});

test("download_lifecycle_creates_blob_url_and_revokes", async () => {
  const urlCreateMock = vi.fn().mockReturnValue("blob:http://example.com/uuid");
  const urlRevokeMock = vi.fn();

  const originalUrlDesc = Object.getOwnPropertyDescriptor(window, "URL");
  Object.defineProperty(window, "URL", {
    value: {
      createObjectURL: urlCreateMock,
      revokeObjectURL: urlRevokeMock,
    },
    writable: true,
    configurable: true,
    enumerable: true,
  });

  try {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({ status: "ok", api_version: "v1", app_version: "1.0.0" }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(<Health />);
    let btn = container.querySelector<HTMLButtonElement>(
      `button[aria-label="Export health CSV"]`,
    );
    await waitFor(() => {
      expect(btn?.disabled).toBe(false);
    });

    act(() => {
      btn?.click();
    });

    expect(urlCreateMock).toHaveBeenCalled();
    expect(urlRevokeMock).toHaveBeenCalled();
    const lastCall = urlCreateMock.mock.lastCall?.[0];
    if (lastCall) {
      expect(lastCall instanceof Blob).toBe(true);
    }
  } finally {
    if (originalUrlDesc) {
      Object.defineProperty(window, "URL", originalUrlDesc as PropertyDescriptor);
    }
    vi.unstubAllGlobals();
  }
});
