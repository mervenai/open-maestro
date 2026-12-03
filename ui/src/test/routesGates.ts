import type { GateDocList, GateRow, GateStatus, PersonaReport } from "../api/gateQueries";
import type { MockRoutes } from "./render";
import { baseRoutes } from "./routesRuns";

// The backend's contract test validates these same bytes (DN-e2-10); Vite resolves the glob relative to this file.
const EXAMPLES = import.meta.glob<unknown>("../../../tests/fixtures/api/gate*.json", { eager: true, import: "default" });

/** Why/What: a fresh copy of a shared example (`tests/fixtures/api/<stem>.json`), so tests may mutate it. Test: helper. */
function example(stem: "gate-docs" | "gate-report" | "gates"): unknown {
  const body = EXAMPLES[`../../../tests/fixtures/api/${stem}.json`];
  if (body === undefined) throw new Error(`tests/fixtures/api/${stem}.json not found`);
  return structuredClone(body);
}

export const exampleGateDocs = (): GateDocList => example("gate-docs") as GateDocList;
export const exampleGateStatus = (): GateStatus => example("gates") as GateStatus;
export const exampleGateReport = (): PersonaReport => example("gate-report") as PersonaReport;

/** Why/What: the example's first row of a kind, the template the row builders below override. Test: helper. */
function templateRow(kind: GateRow["kind"]): GateRow {
  const row = exampleGateStatus().rows.find((r) => r.kind === kind);
  if (!row) throw new Error(`tests/fixtures/api/gates.json has no ${kind} row`);
  return row;
}

/** Why/What: a ledger persona row shaped like the example's (`persona:<name>`, `review` mode). Test: helper. */
export function personaRow(name: string, result: string, carried_from: string | null = null): GateRow {
  return { ...templateRow("persona"), gate: `persona:${name}`, result, carried_from };
}

/** Why/What: a retained run's critic row shaped like the example's. Test: helper. */
export function criticRow(run_id: string, n: number, result: string, current: boolean, sha: string, decision: GateRow["decision"] = null): GateRow {
  return { ...templateRow("critic"), gate: "code-critic", run_id, n, result, current, sha, decision };
}

/**
 * Why: the Gates & Review mocks must read the same bytes as the backend's
 * contract test (build plan §5.1, B2.1), so a renamed field fails both sides.
 * What: `baseRoutes()` plus `GET /api/gates/docs`, `GET /api/gates` and
 * `GET /api/gates/report` answered with the shared examples; tests override
 * bodies or add `GET /api/runs/{id}` routes.
 * Test: GatesReview.test.
 */
export function gateRoutes(): MockRoutes {
  return {
    ...baseRoutes(),
    "GET /api/gates/docs": { status: 200, body: exampleGateDocs() },
    "GET /api/gates": { status: 200, body: exampleGateStatus() },
    "GET /api/gates/report": { status: 200, body: exampleGateReport() },
  };
}
