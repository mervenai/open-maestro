import { fixtureMilestones, fixtureProject } from "./fixtures";
import {
  fixtureAgents,
  fixtureModels,
  fixturePrompts,
  fixtureRuns,
} from "./fixturesRuns";
import type { MockRoutes } from "./render";

/**
 * Why/What: the GET routes every Slice B screen test needs (shell, live sync,
 * catalogue) in a fresh, mutable table; tests add or override routes.
 * Test: helper.
 */
export function baseRoutes(): MockRoutes {
  return {
    "GET /api/project": { status: 200, body: fixtureProject },
    "GET /api/milestones": { status: 200, body: fixtureMilestones },
    "GET /api/runs": { status: 200, body: { runs: fixtureRuns } },
    "GET /api/awaiting-input": { status: 200, body: { batch: null } },
    "GET /api/interactions": { status: 200, body: { pending: [] } },
    "GET /api/prompts": { status: 200, body: fixturePrompts },
    "GET /api/models": { status: 200, body: fixtureModels },
    "GET /api/agents": { status: 200, body: fixtureAgents },
    // e3 Admin sentinel sections (S0, MAE-288; plan §3.2): each slice adds its base routes in its own section.
    // --- e3-S1 --- console default model (MAE-290); owner S1.
    "GET /api/console/settings": {
      status: 200,
      body: {
        default_model: null,
        derived_runtime: null,
        source: "none",
        file: ".open-maestro/console.yaml",
        etag: "etag-0",
        file_default: null,
        file_state: "missing",
        stale: false,
      },
    },
    // --- end e3-S1 ---
    // --- e3-S2 --- Admin > Models (MAE-291/292); owner S2.
    "GET /api/admin/models": {
      status: 200,
      body: structuredClone(
        import.meta.glob<unknown>("../../../tests/fixtures/api/admin-models.json", { eager: true, import: "default" })[
          "../../../tests/fixtures/api/admin-models.json"
        ],
      ),
    },
    // --- end e3-S2 ---
    // --- e3-S3 --- agents, sources, skills, MCP (MAE-293/294); owner S3.
    // --- end e3-S3 ---
    // --- e3-S4 --- usage rollups (MAE-295/296); owner S4.
    // The shared example (the demo's rollup), the bytes the backend contract test validates.
    "GET /api/usage": {
      status: 200,
      body: structuredClone(Object.values(import.meta.glob<unknown>("../../../tests/fixtures/api/usage-milestone.json", { eager: true, import: "default" }))[0]),
    },
    // --- end e3-S4 ---
  };
}
