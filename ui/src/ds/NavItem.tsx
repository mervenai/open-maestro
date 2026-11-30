import type { ReactNode } from "react";
import { NavLink } from "react-router";
import { Icon, type IconName } from "./Icon";

/**
 * Why: sidebar entries are real links so they work with middle-click,
 * keyboard and history; react-router's NavLink sets `aria-current="page"`,
 * which the preview's CSS already styles.
 * What: `.nav-item` link with icon, label and optional trailing node.
 * Test: render at "/milestones" → the Milestones link has aria-current="page".
 */
export function NavItem({ to, icon, label, trailing, end = false }: { to: string; icon: IconName; label: string; trailing?: ReactNode; end?: boolean }) {
  return (
    <NavLink to={to} end={end} className="nav-item">
      <Icon name={icon} />
      <span>{label}</span>
      {trailing}
    </NavLink>
  );
}

/**
 * Why: Phase 2/3 screens are visible so the roadmap is legible, but not
 * navigable yet.
 * What: a non-interactive `.nav-item--planned` row with its phase tag.
 * Test: rendered element has aria-disabled="true" and no href.
 */
export function PlannedNavItem({ icon, label, phase }: { icon: IconName; label: string; phase: string }) {
  return (
    <div className="nav-item nav-item--planned" aria-disabled="true" title={`Planned for ${phase}`}>
      <Icon name={icon} />
      <span>{label}</span>
      <span className="nav-phase">{phase}</span>
    </div>
  );
}
