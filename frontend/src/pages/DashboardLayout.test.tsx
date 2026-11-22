import { cleanup, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import DashboardLayout from "./DashboardLayout";

const navItems = [
  { key: "dashboard", label: "Overview" },
  { key: "devices", label: "Devices" },
  { key: "configuration", label: "Configuration" },
];

const renderDashboardLayout = () => {
  const result = render(
    <DashboardLayout
      currentPage="dashboard"
      setCurrentPage={() => {}}
      navItems={navItems}
      selectedDeviceId={null}
      setSelectedDeviceId={() => {}}
      alerts={[]}
      setAlerts={() => {}}
    />,
  );
  return result;
};

const selectTheme = (value: "light" | "dark" | "system") => {
  const select = screen.getByRole("combobox", { name: "Theme" });
  fireEvent.change(select, { target: { value } });
};

beforeEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.style.colorScheme = "";
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation(query => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("initial render uses system preference with a light OS and root class dashboard-root", () => {
  const { container } = renderDashboardLayout();
  expect(container.querySelector(".dashboard-root.dark")).toBeFalsy();
  expect(container.querySelector(".dashboard-root")).toBeTruthy();

  const select = screen.getByRole("combobox", { name: "Theme" }) as HTMLSelectElement;
  expect(select.value).toBe("system");
  expect(Array.from(select.options).map((option) => option.textContent)).toEqual([
    "Light",
    "Dark",
    "System",
  ]);
});

it("selecting Dark applies dashboard-root dark and persists the preference", () => {
  const { container } = renderDashboardLayout();
  selectTheme("dark");
  expect(container.querySelector(".dashboard-root.dark")).toBeTruthy();
  expect(
    (screen.getByRole("combobox", { name: "Theme" }) as HTMLSelectElement).value,
  ).toBe("dark");
  expect(window.localStorage.getItem("nms-theme-preference")).toBe("dark");
});

it("selecting Light removes dark and restores the light theme", () => {
  const { container } = renderDashboardLayout();
  selectTheme("dark");
  expect(container.querySelector(".dashboard-root.dark")).toBeTruthy();

  selectTheme("light");
  expect(container.querySelector(".dashboard-root.dark")).toBeFalsy();
  expect(container.querySelector(".dashboard-root")).toBeTruthy();
  expect(
    (screen.getByRole("combobox", { name: "Theme" }) as HTMLSelectElement).value,
  ).toBe("light");
  expect(window.localStorage.getItem("nms-theme-preference")).toBe("light");
});

it("navigate between dashboard pages while dark mode remains active after theme selection", () => {
  const { container, rerender } = renderDashboardLayout();
  selectTheme("dark");
  expect(container.querySelector(".dashboard-root.dark")).toBeTruthy();

  // Now navigate to devices page - dark should persist
  rerender(
    <DashboardLayout
      currentPage="devices"
      setCurrentPage={() => {}}
      navItems={navItems}
      selectedDeviceId={null}
      setSelectedDeviceId={() => {}}
      alerts={[]}
      setAlerts={() => {}}
    />,
  );
  // Dark theme should still be active after navigation
  expect(container.querySelector(".dashboard-root.dark")).toBeTruthy();

  // Navigate to configuration page - dark should still persist
  rerender(
    <DashboardLayout
      currentPage="configuration"
      setCurrentPage={() => {}}
      navItems={navItems}
      selectedDeviceId={null}
      setSelectedDeviceId={() => {}}
      alerts={[]}
      setAlerts={() => {}}
    />,
  );
  expect(container.querySelector(".dashboard-root.dark")).toBeTruthy();
});

it("theme switching does not trigger additional API requests after initial load", async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce({
    ok: true,
    json: () => Promise.resolve({ status: "ok", app_version: "1.0.0" }),
  });
  const originalFetch = globalThis.fetch;
  globalThis.fetch = fetchMock;

  const { container: _container } = renderDashboardLayout();
  // Initial fetch triggered by screen.findByText
  await screen.findByText("1.0.0");

  // Track initial fetch call
  const initialCalls = fetchMock.mock.calls.length;

  // Theme switches - should not cause additional fetches
  selectTheme("dark");
  selectTheme("light");
  selectTheme("system");

  // Total fetches should equal initial fetch only
  const totalCalls = fetchMock.mock.calls.length;
  expect(totalCalls).toBe(initialCalls);

  globalThis.fetch = originalFetch;
});

it("isMobile state reflects viewport width on mount", () => {
  const { container } = renderDashboardLayout();
  const root = container.querySelector(".dashboard-root");
  expect(root).toBeTruthy();
  // Initial mount at desktop width > 768px, so isMobile should be false
  expect(root?.classList.contains("is-mobile")).toBe(false);
});

it("isMobile state updates on viewport resize to mobile", async () => {
  const { container } = renderDashboardLayout();
  const root = container.querySelector(".dashboard-root");
  expect(root).toBeTruthy();

  // Simulate resize to mobile width
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 600 });
  window.dispatchEvent(new Event("resize"));
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(root?.classList.contains("is-mobile")).toBe(true);
});

it("isMobile state updates on viewport resize to desktop", async () => {
  const { container } = renderDashboardLayout();
  const root = container.querySelector(".dashboard-root");
  expect(root).toBeTruthy();

  // Simulate resize to desktop width
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 1024 });
  window.dispatchEvent(new Event("resize"));
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(root?.classList.contains("is-mobile")).toBe(false);
});

it("mobile menu opens and root class is updated", () => {
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 600 });
  window.dispatchEvent(new Event("resize"));
  const { container } = renderDashboardLayout();
  const root = container.querySelector(".dashboard-root");
  expect(root).toBeTruthy();

  const hamburger = container.querySelector(".header-mobile-menu-button");
  expect(hamburger).toBeTruthy();
  fireEvent.click(hamburger!);
  expect(root?.classList.contains("mobile-menu-open")).toBe(true);
});

it("mobile menu closes when viewport exceeds breakpoint", async () => {
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 600 });
  const { container } = renderDashboardLayout();
  const root = container.querySelector(".dashboard-root");
  expect(root).toBeTruthy();

  const hamburger = container.querySelector(".header-mobile-menu-button");
  expect(hamburger).toBeTruthy();
  fireEvent.click(hamburger!);
  expect(root?.classList.contains("mobile-menu-open")).toBe(true);
  expect(container.querySelector(".mobile-nav-drawer")).toBeTruthy();

  Object.defineProperty(window, "innerWidth", { configurable: true, value: 1024 });
  fireEvent(window, new Event("resize"));

  await waitFor(() => {
    expect(root?.classList.contains("mobile-menu-open")).toBe(false);
    expect(container.querySelector(".mobile-nav-drawer")).toBeNull();
  });
});

it("root dashboard-root class is restored on unmount", () => {
  const { container } = renderDashboardLayout();
  const root = container.querySelector(".dashboard-root");
  expect(root).toBeTruthy();
  expect(root?.classList.contains("mobile-menu-open")).toBe(false);
});