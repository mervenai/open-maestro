import { within } from "@testing-library/react";
import type { MockRoutes } from "./render";
import { baseRoutes } from "./routesRuns";

// The backend's contract test validates these same bytes (DN-e2-10); Vite resolves the glob relative to this file.
const EXAMPLES = import.meta.glob<unknown>("../../../tests/fixtures/api/admin-*.json", { eager: true, import: "default" });

/** Why/What: a fresh copy of a shared `tests/fixtures/api/admin-<name>.json` example, so tests may mutate it. Test: helper. */
export function adminExample(name: "agents" | "sources" | "skills" | "mcp"): unknown {
  const body = EXAMPLES[`../../../tests/fixtures/api/admin-${name}.json`];
  if (body === undefined) throw new Error(`tests/fixtures/api/admin-${name}.json not found`);
  return structuredClone(body);
}

/** Why/What: the shell's base routes plus the four Admin registry GETs (e3 S3). Test: helper. */
export function adminRegistryRoutes(): MockRoutes {
  return {
    ...baseRoutes(),
    "GET /api/admin/agents": { status: 200, body: adminExample("agents") },
    "GET /api/admin/sources": { status: 200, body: adminExample("sources") },
    "GET /api/admin/skills": { status: 200, body: adminExample("skills") },
    "GET /api/admin/mcp": { status: 200, body: adminExample("mcp") },
  };
}

/** Why/What: `within` the table's body row `index` (0-based, header skipped); throws when absent. Test: helper. */
export function bodyRow(table: HTMLElement, index: number) {
  const row = within(table).getAllByRole("row")[index + 1];
  if (!row) throw new Error(`no body row ${String(index)}`);
  return within(row);
}
