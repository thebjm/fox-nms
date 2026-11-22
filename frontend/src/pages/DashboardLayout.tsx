import React, { useState as useReactState, useEffect } from "react";
import SidebarNav from "./SidebarNav";
import Header from "./Header";
import { DemoDataBadge } from "./Badge";
import DashboardOverview from "./DashboardOverview";
import DeviceInventory from "./DeviceInventory";
import MonitoringConfiguration from "./MonitoringConfiguration";
import DeviceDetails from "./DeviceDetails";
import AlertInventory from "./AlertInventory";
import AlertDetail from "./AlertDetail";
import { useThemePreference } from "../theme";

interface DashboardLayoutProps {
  currentPage: string;
  setCurrentPage: (page: string) => void;
  navItems: { key: string; label: string }[];
  selectedDeviceId: string | null;
  setSelectedDeviceId: (id: string | null) => void;
  alerts: any[];
  setAlerts: (alerts: any[]) => void;
}

const DashboardLayout: React.FC<DashboardLayoutProps> = ({
  currentPage,
  setCurrentPage,
  navItems,
  selectedDeviceId,
  setSelectedDeviceId,
  alerts,
  setAlerts,
}) => {
  const [showBadge] = useReactState(true);
  const {
    preference: themePreference,
    resolvedTheme,
    setPreference: setThemePreference,
  } = useThemePreference();
  const [mobileMenuOpen, setMobileMenuOpen] = useReactState(false);
  const [isMobile, setIsMobile] = useReactState(false);

  const toggleMobileMenu = () => {
    setMobileMenuOpen((prev) => !prev);
  };

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 768px)");
    setIsMobile(mq.matches);

    const handleChange = (event: MediaQueryListEvent) => {
      setIsMobile(event.matches);
    };

    mq.addEventListener?.("change", handleChange);
    return () => mq.removeEventListener?.("change", handleChange);
  }, []);

  // Close mobile menu when viewport width exceeds the mobile breakpoint,
  // ensuring desktop sidebar and mobile drawer are never simultaneously visible.
  useEffect(() => {
    const handleResize = () => {
      setIsMobile(window.innerWidth <= 768);
      if (window.innerWidth > 768) {
        setMobileMenuOpen(false);
      }
    };
    window.addEventListener("resize", handleResize);
    handleResize();
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  return (
    <div
      className={[
        "dashboard-root",
        resolvedTheme === "dark" ? "dark" : "",
        mobileMenuOpen ? "mobile-menu-open" : "",
        isMobile ? "is-mobile" : "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <SidebarNav
        navItems={navItems}
        currentPage={currentPage}
        setCurrentPage={setCurrentPage}
      />
<Header
  currentPage={currentPage}
  navItems={navItems}
  themePreference={themePreference}
  onThemePreferenceChange={setThemePreference}
  resolvedTheme={resolvedTheme}
  setCurrentPage={setCurrentPage}
  isMobileMenuOpen={mobileMenuOpen}
  onMobileMenuToggle={toggleMobileMenu}
  isMobile={isMobile}
/>
      <div className="dashboard-content">
        {/* DemoDataBadge — visible on every navigable page */}
        {showBadge && <DemoDataBadge />}

        {/* Device Details section — shown when a device is selected */}
        {selectedDeviceId && (
          <DeviceDetails
            selectedDeviceId={selectedDeviceId}
            setSelectedDeviceId={setSelectedDeviceId}
          />
        )}

        {/* Main page content */}
        {currentPage === "dashboard" && (
          <DashboardOverview
            alerts={alerts}
            setAlerts={setAlerts}
          />
        )}
        {currentPage === "devices" && (
          <DeviceInventory
            selectedDeviceId={selectedDeviceId}
            setSelectedDeviceId={setSelectedDeviceId}
          />
        )}
        {currentPage === "interfaces" && (
          <div className="section">
            <h2>Interface Monitoring</h2>
            <p>
              Interface monitoring visualizations are coming in Phase D5. Currently
              viewing device inventory for interface data.
            </p>
          </div>
        )}
        {currentPage === "alerts" && (
          <AlertInventory
            alerts={alerts}
            setAlerts={setAlerts}
          />
        )}
        {currentPage === "detail" && (
          <AlertDetail
            alertId={selectedDeviceId || "alc-001"}
            alerts={alerts}
          />
        )}
        {currentPage === "monitoring" && (
          <div className="section">
            <h2>Monitoring</h2>
            <p>Monitoring visualizations coming in a future phase</p>
          </div>
        )}
        {currentPage === "configuration" && (
          <MonitoringConfiguration />
        )}
        {currentPage === "settings" && (
          <div className="section">
            <h2>Settings</h2>
            <p>Coming in a future phase</p>
          </div>
        )}
      </div>
    </div>
  );
};

export default DashboardLayout;
