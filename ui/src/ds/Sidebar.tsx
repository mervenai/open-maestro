import type { ReactNode } from "react";

/**
 * Why/What: the 200 px forest sidebar (`.sidebar`) with the Maestro brand;
 * children are NavItems. Collapses to a top scrolling bar at <= 720 px (CSS).
 * Test: App test finds navigation "Console".
 */
export function Sidebar({ children }: { children: ReactNode }) {
  return (
    <nav className="sidebar" aria-label="Console">
      <div className="brand">
        <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
          <rect x="1" y="1" width="22" height="22" rx="6" fill="#1fb5a5" />
          <path d="M6 17V8l6 5 6-5v9" stroke="#06251f" strokeWidth="2.2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <span>
          Maestro<small>Operator console</small>
        </span>
      </div>
      {children}
    </nav>
  );
}

/** Why/What: sidebar section divider and label (`.nav-divider`, `.nav-label`). Test: visual only. */
export function NavSection({ label }: { label: string }) {
  return (
    <>
      <hr className="nav-divider" />
      <div className="nav-label">{label}</div>
    </>
  );
}
