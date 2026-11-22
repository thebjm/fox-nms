import React from "react";

interface SidebarNavProps {
  navItems: { key: string; label: string }[];
  currentPage: string;
  setCurrentPage: (page: string) => void;
}

const SidebarNav: React.FC<SidebarNavProps> = ({
  navItems,
  currentPage,
  setCurrentPage,
}) => {
  return (
    <nav className="sidebar" aria-label="Main navigation">
      <div className="sidebar-brand">
        <span>NMS Dashboard</span>
      </div>
      <ul className="sidebar-nav">
        {navItems.map((item) => (
          <li
            key={item.key}
            className={
              currentPage === item.key
                ? "sidebar-nav-item active"
                : "sidebar-nav-item"
            }
          >
            <button
              className="sidebar-nav-link"
              onClick={() => setCurrentPage(item.key)}
              aria-current={currentPage === item.key ? "page" : "false"}
            >
              {item.label}
            </button>
          </li>
        ))}
      </ul>
      <div className="sidebar-footer">
        <span className="env-label">Demo Environment</span>
      </div>
    </nav>
  );
};

export default SidebarNav;