import "@testing-library/jest-dom/vitest";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import Health from "./Health";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Health", () => {
  it("renders API ok with version from the relative /api/v1/health request", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: () =>
          Promise.resolve({ status: "ok", api_version: "v1", app_version: "0.1.0-phase1" }),
      }),
    );
    render(<Health />);
    await waitFor(() =>
      expect(screen.getByTestId("api-health")).toHaveTextContent("API: ok (0.1.0-phase1)"),
    );
    expect(vi.mocked(fetch)).toHaveBeenCalledWith("/api/v1/health");
  });

  it("renders an error state when the request fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new Error("boom")),
    );
    render(<Health />);
    await waitFor(() =>
      expect(screen.getByTestId("api-health")).toHaveTextContent(/unreachable/i),
    );
  });
});
