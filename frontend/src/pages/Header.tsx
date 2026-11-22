import React, { useState, useEffect, useId, useRef } from "react";
import type { ResolvedTheme, ThemePreference } from "../theme";

interface HeaderProps {
  currentPage: string;
  navItems: { key: string; label: string }[];
  themePreference?: ThemePreference;
  onThemePreferenceChange?: (preference: ThemePreference) => void;
  resolvedTheme?: ResolvedTheme;
  setCurrentPage?: (page: string) => void;
  isMobileMenuOpen?: boolean;
  onMobileMenuToggle?: () => void;
  isMobile?: boolean;
}

const Header: React.FC<HeaderProps> = ({
  currentPage,
  navItems,
  themePreference = "system",
  onThemePreferenceChange,
  resolvedTheme = "light",
  setCurrentPage: propSetCurrentPage,
  isMobileMenuOpen,
  onMobileMenuToggle,
  isMobile = false,
}) => {
  const pageLabel =
    navItems.find((item) => item.key === currentPage)?.label ?? "NMS";

  const isOpen = isMobileMenuOpen !== undefined ? isMobileMenuOpen : false;
  const isHandset = isMobile !== false;
  const mobileNavId = useId();

  const [apiStatus, setApiStatus] = useState<string | null>(null);
  const [appVersion, setAppVersion] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const intervalRef = useRef<number | null>(null);
  const isFetchingRef = useRef(false);
  const requestGenRef = useRef(0);

  const fetchHealth = async () => {
    if (isFetchingRef.current) return;
    isFetchingRef.current = true;
    const gen = ++requestGenRef.current;
    setIsRefreshing(true);
    setIsLoading(true);
    try {
      const res = await fetch("/api/v1/health");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (requestGenRef.current === gen) {
        setApiStatus(data.status);
        setAppVersion(data.app_version);
        setApiError(null);
      }
    } catch (e) {
      if (requestGenRef.current === gen) {
        setApiStatus("unreachable");
        setAppVersion(null);
        setApiError(
          e instanceof Error
            ? e.message
            : typeof e === "string"
              ? e
              : "Unknown API health error",
        );
      }
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
      isFetchingRef.current = false;
    }
  };

  useEffect(() => {
    fetchHealth();
    intervalRef.current = setInterval(fetchHealth, 30_000);
    return () => clearInterval(intervalRef.current!);
  }, []);

  const handleRefresh = async () => {
    await fetchHealth();
  };

  const setCurrentPageFn = propSetCurrentPage || ((_page: string) => {});

  const hamburgerRef = useRef<HTMLButtonElement | null>(null);
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const restoreFocusRef = useRef(false);
  const onMobileMenuToggleRef = useRef(onMobileMenuToggle);

  const closeMobileMenu = () => {
    restoreFocusRef.current = true;
    onMobileMenuToggle?.();
  };

  useEffect(() => {
    onMobileMenuToggleRef.current = onMobileMenuToggle;
  }, [onMobileMenuToggle]);

  useEffect(() => {
    if (!isOpen) return;
    const drawer = drawerRef.current;
    if (!drawer) return;

    const focusableSelector =
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
    const focusableElements = Array.from(
      drawer.querySelectorAll<HTMLElement>(focusableSelector),
    ).filter(
      (el) => !el.hasAttribute("disabled") && el.getAttribute("aria-hidden") !== "true",
    );

    const firstFocusable = focusableElements[0] ?? null;
    const lastFocusable = focusableElements[focusableElements.length - 1] ?? null;

    if (firstFocusable) {
      firstFocusable.focus();
    } else {
      drawer.focus();
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        restoreFocusRef.current = true;
        onMobileMenuToggleRef.current?.();
        return;
      }

      if (event.key !== "Tab" || !firstFocusable || !lastFocusable) return;

      const activeElement = document.activeElement;
      if (!drawer.contains(activeElement)) {
        event.preventDefault();
        (event.shiftKey ? lastFocusable : firstFocusable).focus();
        return;
      }

      if (event.shiftKey) {
        if (document.activeElement === firstFocusable) {
          event.preventDefault();
          lastFocusable.focus();
        }
      } else if (document.activeElement === lastFocusable) {
        event.preventDefault();
        firstFocusable.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, isHandset]);

  useEffect(() => {
    if (isOpen || !restoreFocusRef.current) return;
    restoreFocusRef.current = false;
    if (isHandset) {
      hamburgerRef.current?.focus();
    }
  }, [isOpen, isHandset]);

  return (
    <header className="dashboard-header" aria-label="Dashboard header">
      <div className="header-container">
        <h2 className="page-title">
          {pageLabel}
        </h2>

        <nav className="breadcrumb" aria-label="Page breadcrumb">
          <span className="breadcrumb-item">NMS</span>
          <span className="breadcrumb-item active">{pageLabel}</span>
        </nav>

        <div className="header-actions">
          <div className="api-indicator" aria-label="API health status">
            {isLoading ? (
              "API health…"
            ) : apiStatus === "ok" ? (
              <>
                <span title="API OK" aria-hidden="true">✓</span> API
              </>
            ) : (
              <>
                <span title="API unreachable" aria-hidden="true">✗</span> API
              </>
            )}
            {appVersion && (
              <span title={resolvedTheme} className="api-version">
                {appVersion || ""}
              </span>
            )}
            {apiError && (
              <span className="api-error" role="status">
                {apiError}
              </span>
            )}
          </div>

          <select
            className="theme-selector"
            aria-label="Theme"
            value={themePreference}
            onChange={(event) => {
              onThemePreferenceChange?.(event.target.value as ThemePreference);
            }}
          >
            <option value="light">Light</option>
            <option value="dark">Dark</option>
            <option value="system">System</option>
          </select>

          {/* Mobile navigation controlling button — persistent while handset */}
          {isHandset && (
            <button
              ref={hamburgerRef}
              className="btn-mobile-menu header-mobile-menu-button"
              onClick={() => onMobileMenuToggle?.()}
              aria-label="Navigation menu"
              aria-expanded={isOpen}
              aria-controls={mobileNavId}
            >
              ☰
            </button>
          )}
        </div>

        {isHandset && isOpen && (
          <button
            type="button"
            className="mobile-nav-backdrop"
            aria-label="Dismiss navigation menu"
            tabIndex={-1}
            onClick={closeMobileMenu}
            style={{
              position: "fixed",
              top: 0,
              right: 0,
              bottom: 0,
              left: 0,
              width: "100%",
              height: "100%",
              minHeight: 0,
              margin: 0,
              padding: 0,
              border: 0,
              borderRadius: 0,
              background: "rgba(0, 0, 0, 0.5)",
              cursor: "default",
              zIndex: 90,
            }}
          />
        )}

        {/* Mobile navigation drawer — appears over content when mobile menu is open */}
        {isHandset && isOpen && (
          <div
            ref={drawerRef}
            id={mobileNavId}
            className="mobile-nav-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Mobile navigation"
            tabIndex={-1}
            style={{
              position: "fixed",
              top: 0,
              right: 0,
              bottom: 0,
              width: 280,
              maxWidth: "90vw",
              zIndex: 100,
            }}
          >
            <button
              className="mobile-nav-close-button"
              onClick={closeMobileMenu}
              aria-label="Close navigation menu"
            >
              ✕
            </button>
            <ul className="mobile-nav-list">
              {navItems.map((item) => (
                <li key={item.key} className="mobile-nav-item">
                  <button
                    className="mobile-nav-link"
                    onClick={() => {
                      closeMobileMenu();
                      setCurrentPageFn?.(item.key);
                    }}
                    aria-current={currentPage === item.key ? "page" : undefined}
                  >
                    {item.label}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        <button
          className="btn-refresh"
          onClick={handleRefresh}
          aria-label="Refresh API health"
          disabled={isLoading || isRefreshing}
        >
          ✻ Refresh
        </button>
      </div>
    </header>
  );
};

export default Header;