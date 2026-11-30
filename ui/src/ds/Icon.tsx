/** Stroke icon paths copied from the preview's ICONS table (24x24, currentColor). */
const PATHS = {
  dashboard: <path d="M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z" />,
  projects: <path d="M3 6h7l2 2h9v11H3z" />,
  milestones: <path d="M4 20V4M4 5h11l-2 3 2 3H4" />,
  launch: <path d="M5 19l4-1 9-9a2.8 2.8 0 0 0-4-4l-9 9-1 4zM13 6l4 4" />,
  ask: <path d="M4 5h16v11H9l-5 4z" />,
  runs: <path d="M4 6h16M4 12h16M4 18h10" />,
  inbox: <path d="M3 13l3-8h12l3 8v6H3zM3 13h5l1 2h6l1-2h5" />,
  gates: <path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z" />,
  todos: <path d="M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2" />,
  admin: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2" />
    </>
  ),
  play: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M10 9l5 3-5 3z" />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="11" width="14" height="10" rx="2" />
      <path d="M8 11V8a4 4 0 0 1 8 0v3" />
    </>
  ),
} as const;

export type IconName = keyof typeof PATHS;

/**
 * Why: one icon set shared by nav, empty states and the trust note.
 * What: renders a decorative (aria-hidden) stroke SVG.
 * Test: render <Icon name="inbox" /> and assert an aria-hidden svg exists.
 */
export function Icon({ name, size = 16, strokeWidth = 1.8 }: { name: IconName; size?: number; strokeWidth?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}
