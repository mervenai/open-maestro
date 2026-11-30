import type { ReactNode } from "react";

/** Why/What: tabular monospace text for numbers and commands (`.mono-text`). Test: Dashboard strip renders weights. */
export function MonoText({ children, muted = false }: { children: ReactNode; muted?: boolean }) {
  return <span className={muted ? "mono-text muted" : "mono-text"}>{children}</span>;
}
