import { fixtureMilestones, fixtureProject } from "./fixtures";
import { fixtureAgents, fixtureModels, fixturePrompts, fixtureRuns } from "./fixturesRuns";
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
  };
}
