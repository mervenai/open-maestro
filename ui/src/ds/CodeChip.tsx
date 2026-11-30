import type { ReactNode } from "react";

/** Why/What: inline monospace chip for paths, ids and globs (`.code-chip`). Test: Milestones test finds id chips. */
export function CodeChip({ children }: { children: ReactNode }) {
  return <span className="code-chip">{children}</span>;
}
