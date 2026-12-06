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
