import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import DashboardLayout from "./pages/DashboardLayout";
import { resolveTheme, THEME_STORAGE_KEY } from "./theme";
// @ts-expect-error Node builtin is available in Vitest but Node types are not installed.
import { readFileSync } from "node:fs";

const cssText = readFileSync("src/index.css", "utf8");

const navItems = [
  { key: "dashboard", label: "Overview" },
  { key: "devices", label: "Devices" },
];

type DarkListener = (event: MediaQueryListEvent) => void;

const media = {
  dark: false,
  listeners: new Set<DarkListener>(),
};

const installMatchMedia = (prefersDark: boolean) => {
  media.dark = prefersDark;
  media.listeners.clear();

  const darkQuery = {
    get matches() {
      return media.dark;
    },
    media: "(prefers-color-scheme: dark)",
    onchange: null,
    addEventListener: vi.fn((type: string, listener: DarkListener) => {
      if (type === "change") media.listeners.add(listener);
    }),
    removeEventListener: vi.fn((type: string, listener: DarkListener) => {
      if (type === "change") media.listeners.delete(listener);
    }),
    dispatchEvent: vi.fn(),
  };

  const widthQuery = {
    matches: false,
    media: "(max-width: 768px)",
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  };

  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn((query: string) =>
      query.includes("prefers-color-scheme") ? darkQuery : widthQuery,
    ),
  });
};

const setSystemDark = (dark: boolean) => {
  media.dark = dark;
  act(() => {
    media.listeners.forEach((listener) => {
      listener({ matches: dark } as MediaQueryListEvent);
    });
  });
};

const renderLayout = () =>
  render(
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

const getThemeSelect = () =>
  screen.getByRole("combobox", { name: "Theme" }) as HTMLSelectElement;

const selectTheme = (value: "light" | "dark" | "system") => {
  fireEvent.change(getThemeSelect(), { target: { value } });
};

const expectResolvedTheme = (
  container: HTMLElement,
  resolved: "light" | "dark",
) => {
  expect(Boolean(container.querySelector(".dashboard-root.dark"))).toBe(
    resolved === "dark",
  );
  expect(document.documentElement.dataset.theme).toBe(resolved);
  expect(document.documentElement.style.colorScheme).toBe(resolved);
};

beforeEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.style.colorScheme = "";
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
  installMatchMedia(false);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("defaults to system, renders an accessible selector, and uses the OS light theme", () => {
  const { container } = renderLayout();

  expect(getThemeSelect().value).toBe("system");
  expect(
    Array.from(getThemeSelect().options).map((option) => option.value),
  ).toEqual(["light", "dark", "system"]);
  expectResolvedTheme(container, "light");
});

it("uses the OS dark theme when the preference is system", () => {
  installMatchMedia(true);
  const { container } = renderLayout();

  expect(getThemeSelect().value).toBe("system");
  expectResolvedTheme(container, "dark");
});

it("reacts to OS theme changes while the preference is system", () => {
  const { container } = renderLayout();
  expectResolvedTheme(container, "light");

  setSystemDark(true);
  expectResolvedTheme(container, "dark");

  setSystemDark(false);
  expectResolvedTheme(container, "light");
});

it("keeps an explicit light preference when the OS prefers dark", () => {
  installMatchMedia(true);
  const { container } = renderLayout();
  expectResolvedTheme(container, "dark");

  selectTheme("light");
  expectResolvedTheme(container, "light");
  expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");

  setSystemDark(false);
  expectResolvedTheme(container, "light");
  setSystemDark(true);
  expectResolvedTheme(container, "light");
});

it("keeps an explicit dark preference when the OS prefers light", () => {
  const { container } = renderLayout();
  expectResolvedTheme(container, "light");

  selectTheme("dark");
  expectResolvedTheme(container, "dark");
  expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

  setSystemDark(true);
  expectResolvedTheme(container, "dark");
  setSystemDark(false);
  expectResolvedTheme(container, "dark");
});

it("restores a stored explicit preference after remounting", () => {
  const first = renderLayout();
  selectTheme("dark");
  first.unmount();

  const second = renderLayout();
  expect(getThemeSelect().value).toBe("dark");
  expectResolvedTheme(second.container, "dark");
});

it("falls back to system for an invalid stored preference", () => {
  window.localStorage.setItem(THEME_STORAGE_KEY, "invalid");
  const { container } = renderLayout();

  expect(getThemeSelect().value).toBe("system");
  expectResolvedTheme(container, "light");
});

it("resumes following the OS after selecting System again", () => {
  const { container } = renderLayout();
  selectTheme("dark");
  expectResolvedTheme(container, "dark");

  selectTheme("system");
  expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
  expectResolvedTheme(container, "light");

  setSystemDark(true);
  expectResolvedTheme(container, "dark");
});

it("resolves every preference deterministically", () => {
  expect(resolveTheme("light", true)).toBe("light");
  expect(resolveTheme("dark", false)).toBe("dark");
  expect(resolveTheme("system", false)).toBe("light");
  expect(resolveTheme("system", true)).toBe("dark");
});

it("defines dedicated navigation contrast tokens and selectors for both themes", () => {
  expect(cssText).toContain("--nav-active-bg:");
  expect(cssText).toContain("--nav-active-text:");
  expect(cssText).toContain("--nav-active-hover-bg:");
  expect(cssText).toContain("--nav-inactive-text:");
  expect(cssText).toContain("--drawer-bg:");
  expect(cssText).toMatch(
    /\.dashboard-root\.dark\s*\{[^}]*--nav-active-bg:/s,
  );
  expect(cssText).toMatch(
    /\.dashboard-root \.mobile-nav-link\[aria-current="page"\]\s*\{[^}]*background:\s*var\(--nav-active-bg\)/s,
  );
  expect(cssText).toMatch(
    /\.dashboard-root\.dark \.mobile-nav-link\[aria-current="page"\]\s*\{[^}]*color:\s*var\(--nav-active-text\)/s,
  );
  expect(cssText).toMatch(/html\[data-theme="dark"\] body/);
  expect(cssText).toContain(".theme-selector");
});
