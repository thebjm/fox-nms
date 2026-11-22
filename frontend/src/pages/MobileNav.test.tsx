import { cleanup, fireEvent, render, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import DashboardLayout from "./DashboardLayout";

const navItems = [
  { key: "dashboard", label: "Overview" },
  { key: "devices", label: "Devices" },
  { key: "interfaces", label: "Interfaces" },
  { key: "alerts", label: "Alerts" },
  { key: "monitoring", label: "Monitoring" },
  { key: "configuration", label: "Configuration" },
  { key: "settings", label: "Settings" },
];

const setViewport = (width: number) => {
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    writable: true,
    value: width,
  });
};

const installMatchMedia = () => {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("prefers-color-scheme")
        ? false
        : window.innerWidth <= 768,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
};

const renderLayout = (options: { width?: number; currentPage?: string } = {}) => {
  setViewport(options.width ?? 1024);
  installMatchMedia();
  const setCurrentPage = vi.fn();
  const result = render(
    <DashboardLayout
      currentPage={options.currentPage ?? "settings"}
      setCurrentPage={setCurrentPage}
      navItems={navItems}
      selectedDeviceId={null}
      setSelectedDeviceId={() => {}}
      alerts={[]}
      setAlerts={() => {}}
    />,
  );
  return { ...result, setCurrentPage };
};

const getHamburger = (container: HTMLElement) => {
  const hamburger = container.querySelector<HTMLButtonElement>(
    ".header-mobile-menu-button",
  );
  expect(hamburger).toBeTruthy();
  return hamburger!;
};

const getDrawer = (container: HTMLElement) =>
  container.querySelector<HTMLElement>(".mobile-nav-drawer");

const getBackdrop = (container: HTMLElement) =>
  container.querySelector<HTMLButtonElement>(".mobile-nav-backdrop");

const openDrawer = (container: HTMLElement) => {
  const hamburger = getHamburger(container);
  fireEvent.click(hamburger);
  const drawer = getDrawer(container);
  expect(drawer).toBeTruthy();
  const closeButton = within(drawer!).getByRole("button", {
    name: "Close navigation menu",
  });
  return { hamburger, drawer: drawer!, closeButton };
};

beforeEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.style.colorScheme = "";
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setViewport(1024);
});

it("renders one persistent hamburger with closed aria state on mobile", () => {
  const { container } = renderLayout({ width: 600 });
  const hamburger = getHamburger(container);

  expect(hamburger.className).toContain("header-mobile-menu-button");
  expect(hamburger.getAttribute("aria-expanded")).toBe("false");
  expect(hamburger.getAttribute("aria-controls")).toBeTruthy();
  expect(getDrawer(container)).toBeNull();
  expect(container.querySelector(".mobile-nav-close-button")).toBeNull();

  const root = container.querySelector(".dashboard-root")!;
  expect(root.classList.contains("is-mobile")).toBe(true);
  expect(root.classList.contains("mobile-menu-open")).toBe(false);
});

it("opens the real drawer, focuses the close control, and exposes expanded state", () => {
  const { container } = renderLayout({ width: 600 });
  const { hamburger, drawer, closeButton } = openDrawer(container);

  expect(drawer.getAttribute("role")).toBe("dialog");
  expect(drawer.getAttribute("aria-modal")).toBe("true");
  expect(drawer.getAttribute("aria-label")).toBe("Mobile navigation");
  expect(document.activeElement).toBe(closeButton);
  expect(hamburger.getAttribute("aria-expanded")).toBe("true");

  const closeControls = container.querySelectorAll(".mobile-nav-close-button");
  expect(closeControls).toHaveLength(1);
  expect(closeControls[0]).toBe(closeButton);

  const root = container.querySelector(".dashboard-root")!;
  expect(root.classList.contains("mobile-menu-open")).toBe(true);
});

it("lists all seven destinations inside the drawer", () => {
  const { container } = renderLayout({ width: 600 });
  const { drawer } = openDrawer(container);

  const links = Array.from(
    drawer.querySelectorAll<HTMLButtonElement>(".mobile-nav-link"),
  );
  expect(links).toHaveLength(7);
  expect(links.map((link) => link.textContent?.trim())).toEqual([
    "Overview",
    "Devices",
    "Interfaces",
    "Alerts",
    "Monitoring",
    "Configuration",
    "Settings",
  ]);
  expect(
    within(drawer).getByRole("button", { name: "Settings" }).getAttribute("aria-current"),
  ).toBe("page");
});

it("wraps Tab from the last focusable back to the first", () => {
  const { container } = renderLayout({ width: 600 });
  const { drawer, closeButton } = openDrawer(container);
  const links = Array.from(
    drawer.querySelectorAll<HTMLButtonElement>(".mobile-nav-link"),
  );
  const lastLink = links[links.length - 1];

  lastLink.focus();
  expect(document.activeElement).toBe(lastLink);

  fireEvent.keyDown(lastLink, { key: "Tab" });
  expect(document.activeElement).toBe(closeButton);
});

it("wraps Shift+Tab from the first focusable back to the last", () => {
  const { container } = renderLayout({ width: 600 });
  const { drawer, closeButton } = openDrawer(container);
  const links = Array.from(
    drawer.querySelectorAll<HTMLButtonElement>(".mobile-nav-link"),
  );
  const lastLink = links[links.length - 1];

  expect(document.activeElement).toBe(closeButton);

  fireEvent.keyDown(closeButton, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(lastLink);
});

it("pulls focus back into the drawer when Tab is pressed from outside", () => {
  const { container } = renderLayout({ width: 600 });
  const { drawer, closeButton } = openDrawer(container);
  const links = Array.from(
    drawer.querySelectorAll<HTMLButtonElement>(".mobile-nav-link"),
  );
  const lastLink = links[links.length - 1];
  const themeSelector = container.querySelector<HTMLSelectElement>(".theme-selector")!;

  themeSelector.focus();
  expect(document.activeElement).toBe(themeSelector);
  fireEvent.keyDown(themeSelector, { key: "Tab" });
  expect(document.activeElement).toBe(closeButton);

  themeSelector.focus();
  fireEvent.keyDown(themeSelector, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(lastLink);
});

it("closes via the single close control, restores focus, and clears the root class", () => {
  const { container } = renderLayout({ width: 600 });
  const { hamburger, closeButton } = openDrawer(container);

  fireEvent.click(closeButton);

  expect(getDrawer(container)).toBeNull();
  expect(document.activeElement).toBe(hamburger);
  expect(hamburger.getAttribute("aria-expanded")).toBe("false");
  expect(
    container.querySelector(".dashboard-root")!.classList.contains("mobile-menu-open"),
  ).toBe(false);
});

it("closes on Escape and restores focus to the hamburger", () => {
  const { container } = renderLayout({ width: 600 });
  const { hamburger } = openDrawer(container);

  fireEvent.keyDown(document, { key: "Escape" });

  expect(getDrawer(container)).toBeNull();
  expect(document.activeElement).toBe(hamburger);
  expect(hamburger.getAttribute("aria-expanded")).toBe("false");
});

it("invokes navigation, closes, and restores focus on destination selection", () => {
  const { container, setCurrentPage } = renderLayout({ width: 600 });
  const { hamburger, drawer } = openDrawer(container);

  fireEvent.click(within(drawer).getByRole("button", { name: "Devices" }));

  expect(setCurrentPage).toHaveBeenCalledWith("devices");
  expect(getDrawer(container)).toBeNull();
  expect(document.activeElement).toBe(hamburger);
  expect(hamburger.getAttribute("aria-expanded")).toBe("false");
  expect(
    container.querySelector(".dashboard-root")!.classList.contains("mobile-menu-open"),
  ).toBe(false);
});

it("re-initializes focus when the drawer is reopened", () => {
  const { container } = renderLayout({ width: 600 });
  const { closeButton } = openDrawer(container);

  fireEvent.click(closeButton);
  const hamburger = getHamburger(container);
  expect(document.activeElement).toBe(hamburger);

  fireEvent.click(hamburger);
  const drawer = getDrawer(container);
  expect(drawer).toBeTruthy();
  expect(document.activeElement).toBe(
    within(drawer!).getByRole("button", { name: "Close navigation menu" }),
  );
});

it("closes an open drawer when the viewport resizes above 768px", async () => {
  const { container } = renderLayout({ width: 600 });
  const { hamburger } = openDrawer(container);
  const root = container.querySelector(".dashboard-root")!;
  expect(root.classList.contains("mobile-menu-open")).toBe(true);

  setViewport(1024);
  fireEvent(window, new Event("resize"));

  await waitFor(() => {
    expect(getDrawer(container)).toBeNull();
    expect(root.classList.contains("mobile-menu-open")).toBe(false);
  });
  expect(container.querySelector(".header-mobile-menu-button")).toBeNull();
  expect(document.activeElement).not.toBe(hamburger);
});

it("does not move focus when unmounted while the drawer is open", () => {
  const { container, unmount } = renderLayout({ width: 600 });
  const { hamburger } = openDrawer(container);

  unmount();

  expect(document.activeElement).not.toBe(hamburger);
});

it("removes the exact document keydown listener when unmounted", () => {
  const addSpy = vi.spyOn(document, "addEventListener");
  const removeSpy = vi.spyOn(document, "removeEventListener");
  const { container, unmount } = renderLayout({ width: 600 });
  openDrawer(container);

  const keydownAdds = addSpy.mock.calls.filter(([type]) => type === "keydown");
  expect(keydownAdds.length).toBeGreaterThan(0);
  const registeredHandler = keydownAdds[keydownAdds.length - 1][1];

  unmount();

  expect(
    removeSpy.mock.calls.some(
      ([type, handler]) => type === "keydown" && handler === registeredHandler,
    ),
  ).toBe(true);
});

it("renders a full-viewport backdrop behind the drawer and removes it when closed", () => {
  const { container } = renderLayout({ width: 600 });
  const { closeButton } = openDrawer(container);

  const backdrop = getBackdrop(container);
  expect(backdrop).toBeTruthy();
  expect(backdrop!.tagName).toBe("BUTTON");
  expect(backdrop!.getAttribute("aria-label")).toBe("Dismiss navigation menu");
  expect(backdrop!.getAttribute("tabindex")).toBe("-1");

  const backdropStyle = window.getComputedStyle(backdrop!);
  const drawerStyle = window.getComputedStyle(getDrawer(container)!);
  expect(backdropStyle.position).toBe("fixed");
  expect(backdropStyle.top).toBe("0px");
  expect(backdropStyle.right).toBe("0px");
  expect(backdropStyle.bottom).toBe("0px");
  expect(backdropStyle.left).toBe("0px");
  expect(backdropStyle.width).toBe("100%");
  expect(backdropStyle.height).toBe("100%");
  expect(Number(backdropStyle.zIndex)).toBeLessThan(Number(drawerStyle.zIndex));

  fireEvent.click(closeButton);
  expect(getBackdrop(container)).toBeNull();
});

it("closes when the backdrop is clicked and restores focus to the hamburger", () => {
  const { container } = renderLayout({ width: 600 });
  const { hamburger } = openDrawer(container);

  fireEvent.click(getBackdrop(container)!);

  expect(getDrawer(container)).toBeNull();
  expect(getBackdrop(container)).toBeNull();
  expect(document.activeElement).toBe(hamburger);
  expect(hamburger.getAttribute("aria-expanded")).toBe("false");
});

it("does not close when non-control drawer chrome is clicked", () => {
  const { container } = renderLayout({ width: 600 });
  const { drawer } = openDrawer(container);

  fireEvent.click(drawer);

  expect(getDrawer(container)).toBe(drawer);
  expect(document.activeElement).toBe(
    within(drawer).getByRole("button", { name: "Close navigation menu" }),
  );
});

it("renders the drawer as a fixed right-side panel", () => {
  const { container } = renderLayout({ width: 600 });
  const { drawer } = openDrawer(container);

  const style = window.getComputedStyle(drawer);
  expect(style.position).toBe("fixed");
  expect(style.right).toBe("0px");
  expect(style.width).toBe("280px");
});

it("preserves desktop navigation and hides mobile controls above 768px", () => {
  const { container } = renderLayout({ width: 1024 });

  expect(container.querySelector(".header-mobile-menu-button")).toBeNull();
  expect(getDrawer(container)).toBeNull();
  expect(getBackdrop(container)).toBeNull();
  expect(container.querySelector(".page-title")?.textContent).toBe("Settings");
  expect(container.querySelector(".breadcrumb .breadcrumb-item.active")?.textContent).toBe(
    "Settings",
  );
});
