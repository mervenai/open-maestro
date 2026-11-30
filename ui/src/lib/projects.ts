import type { OpenResult } from "../api/types";

export const PROJECT_STRINGS = {
  PATH_NOT_FOUND: "Path not found",
  NOT_INITIALISED: "Not initialised",
  INIT_HINT: "Open this project's console, then initialize",
  OPENED_EXISTING: "Opened existing console (you may need its original launch link)",
  EMPTY: "No projects yet. Run maestro in a project directory, or start a console there, and it appears here.",
} as const;

/** Why/What: toast text for a successful open. Test: Projects.test open cases. */
export function openedMessage(r: OpenResult): string {
  return r.mode === "spawned" ? `Console started on port ${r.port}` : PROJECT_STRINGS.OPENED_EXISTING;
}

/** Why/What: "2026-11-30T09:15:00Z" → "2026-11-30 09:15" (UTC, stable). Test: that string. */
export function formatLastOpened(iso: string): string {
  return iso.replace("T", " ").slice(0, 16);
}
