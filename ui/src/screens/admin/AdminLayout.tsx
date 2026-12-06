import { useId, type ReactNode } from "react";
import { NavLink, Outlet } from "react-router";
import { PageHeader } from "../../ds/PageHeader";

/**
 * The Admin tabs, in sidebar order (e3 build plan §S0, MAE-288). Each tab is
 * a route `/admin/<path>` and a screen file owned by one slice (plan §3.2):
 * Models → S1 (DefaultModelCard) + S2 (ModelsTable), Agents / Sources & skills /
 * MCP → S3, Usage → S4.
 */
const ADMIN_TABS = [
  { path: "models", label: "Models" },
  { path: "agents", label: "Agents" },
  { path: "sources", label: "Sources & skills" },
  { path: "mcp", label: "MCP" },
  { path: "usage", label: "Usage" },
] as const;

/**
 * Why: Admin is one sidebar entry with one tab per admin area, so the e3
 * slices land their screens in parallel and each is reachable by URL.
 * What: the "Admin" page header, a tab row of real links (`aria-current` on
 * the open tab; middle-click and reload work) and the routed tab below.
 * Owner: S0 (never edited by S1-S4).
 * Test: `AdminLayout.test.tsx`; e2e `layout.spec.ts`.
 */
export function AdminLayout() {
  return (
    <>
      <PageHeader title="Admin" sub="Models, agents, sources and usage for this console." />
      <nav className="tabs" aria-label="Admin sections">
        {ADMIN_TABS.map((tab) => (
          <NavLink key={tab.path} to={`/admin/${tab.path}`}>
            {tab.label}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </>
  );
}

/**
 * Why/What: one Admin tab's frame: an `h2` title naming the tab and its body.
 * Test: each tab's heading is asserted in `AdminLayout.test.tsx`.
 */
export function AdminTab({ title, children }: { title: string; children: ReactNode }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId}>
      <h2 id={headingId}>{title}</h2>
      {children}
    </section>
  );
}

/** Why/What: the titled empty state a tab shows until its slice lands. Test: AdminLayout.test.tsx. */
export function AdminEmpty({ children }: { children: ReactNode }) {
  return (
    <p className="empty" role="status">
      {children}
    </p>
  );
}
