import type { Artifact, Milestone, MilestonePlan, Project } from "../api/types";

/**
 * Fixture plan mirroring the preview's Acme Claims Portal: 8 lifecycle
 * milestones, two complete, Design Blueprint in progress at 40% with one
 * required artifact missing, and one open blocker on Build Planning.
 * Shared by the Vitest suites and by the screenshot mock server.
 */

const art = (path: string, required: boolean, detected: boolean): Artifact => ({
  path,
  required,
  detected,
});

const ms = (m: Partial<Milestone> & Pick<Milestone, "id" | "name" | "order" | "weight">): Milestone => ({
  status: "not_started",
  artifacts: [],
  exit_criteria: [],
  blockers: [],
  ...m,
});

export const fixtureMilestones: MilestonePlan = {
  project_id: "acme-claims-portal",
  project_name: "Acme Claims Portal",
  schema_version: "2.0",
  epics: [
    {
      id: "claims-intake",
      name: "Claims intake modernisation",
      order: 1,
      status: "in_progress",
      milestones: [
        ms({
          id: "intake-discovery",
          name: "Intake & Discovery",
          order: 1,
          weight: 10,
          status: "completed",
          progress: 100,
          exit_criteria: ["PRD/RFP read and summarized", "Scope IN/OUT documented", "Risk register created"],
          artifacts: [art("requirements/*", true, true), art("docs/intake/*", false, true)],
        }),
        ms({
          id: "execution-planning",
          name: "Execution Planning",
          order: 2,
          weight: 10,
          status: "completed",
          progress: 100,
          exit_criteria: ["Architecture verified against real repos", "Design decisions ratified"],
          artifacts: [art("docs/execution-plan*.md", true, true)],
        }),
        ms({
          id: "design-blueprint",
          name: "Design Blueprint",
          order: 3,
          weight: 15,
          status: "in_progress",
          progress: 40,
          exit_criteria: [
            "Data/API contracts frozen and signed off",
            "UX/template/spec artifacts approved",
            "Jira stories with BDD acceptance criteria created",
          ],
          artifacts: [
            art("docs/blueprint*.md", true, false),
            art("docs/*spec*.md", true, true),
            art("docs/*contract*.md", true, true),
            art("docs/jira*.csv", false, false),
          ],
        }),
        ms({
          id: "build-planning",
          name: "Build Planning",
          order: 4,
          weight: 10,
          exit_criteria: ["Phased implementation plan created", "Traceability matrix FR → file/test"],
          artifacts: [art("docs/build-plan*.md", true, false), art("tests/fixtures/", true, false)],
          blockers: [
            {
              id: "RR-2",
              description: "Client has not confirmed staging DB access",
              epic_id: "claims-intake",
              milestone_id: "build-planning",
              created_at: "2026-11-25T10:00:00",
            },
          ],
        }),
        ms({ id: "implementation", name: "Implementation", order: 5, weight: 30, exit_criteria: ["All P0 stories implemented"] }),
        ms({ id: "qa-integration", name: "QA & Integration", order: 6, weight: 15, exit_criteria: ["E2E tests pass"] }),
        ms({ id: "demo-delivery", name: "Demo & Delivery", order: 7, weight: 5, exit_criteria: ["Demo delivered"] }),
        ms({
          id: "retrospective-findings",
          name: "Retrospective & Findings",
          order: 8,
          weight: 5,
          exit_criteria: ["Lessons learned documented"],
        }),
      ],
    },
  ],
  summary: {
    overall_pct: 26,
    current_milestone: "claims-intake/design-blueprint",
    next_milestone: "claims-intake/build-planning",
    active_blockers: [
      {
        id: "RR-2",
        description: "Client has not confirmed staging DB access",
        epic_id: "claims-intake",
        milestone_id: "build-planning",
        created_at: "2026-11-25T10:00:00",
      },
    ],
    client_ready: false,
  },
};

export const fixtureProject: Project = {
  name: "Acme Claims Portal",
  path: "/Users/demo/clients/acme-claims-portal",
  initialized: true,
  version: "3.9.0",
  lock: null,
  data_handling: { runtime_kind: "local", providers: [], pinned: true },
};
