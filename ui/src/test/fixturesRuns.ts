import type { RunDetailRecord, RunRecord, WireAwaiting, WirePromptList } from "../api/runTypes";

/**
 * Slice B fixtures in the contract's wire shapes (the brief's spelling), used
 * by the screen tests. Run ids are 26-char ULIDs as `turns/context.py` makes them.
 */

export const RUN_DONE = "01JE1A9R6K2TX5HB8N3VD0QZ7K";
export const RUN_OLD = "01JD6Q8T2V4K9XRM3C7HNB5WZA";
export const RUN_LIVE = "01JE1C4M7P2QX8RT5VW9YZ3B6D";
export const RUN_FOLLOW = "01JE1D8F2K5MN7PQ3RS6TV9WXY";

export function record(over: Partial<RunRecord> & Pick<RunRecord, "id">): RunRecord {
  return {
    surface: "ui",
    dry_run: false,
    status: "completed",
    started: "2026-11-30T09:41:00Z",
    ended: "2026-11-30T09:44:56Z",
    prompt: "Generate Jira stories with BDD acceptance criteria",
    prompt_id: "design-004",
    agent: "documentation",
    runtime: "claude-cli",
    model: "claude-opus-5-5",
    session_id: "9f2e1a77",
    tokens: { input: 40750, output: 8960 },
    cost: 0.34,
    critic_verdict: "PASS",
    permission_denials: [],
    artifact_warning: null,
    awaiting: 0,
    error: null,
    result_excerpt: "Wrote docs/jira-stories.csv.",
    epic_id: "claims-intake",
    milestone_id: "design-blueprint",
    steps: [],
    chained: false,
    runtime_mismatch: false,
    mixed_runtimes: false,
    model_swapped: false,
    usage_partial: false,
    notices: [],
    models_seen: [],
    subagent_models: null,
    critic_gates: [],
    git_head: null,
    review_doc: null,
    review_sha: null,
    ...over,
  };
}

export const fixtureRuns: RunRecord[] = [
  // Deliberately not newest-first: the screen must sort.
  record({ id: RUN_OLD, started: "2026-11-18T10:02:00Z", ended: "2026-11-18T10:05:41Z", prompt_id: "intake-001", prompt: "Read and summarize the PRD/RFP", agent: "research", surface: "repl" }),
  record({ id: RUN_DONE }),
  record({
    id: "01JDQ2H6T1R4NZ8VC5M0XKB3WG",
    started: "2026-11-25T16:22:00Z",
    ended: "2026-11-25T16:22:48Z",
    prompt_id: null,
    prompt: "List risks touching claim attachments",
    agent: "engineer",
    model: "deepseek-flash",
    runtime: "openai-sdk",
    tokens: { input: 12400, output: 1900 },
    cost: 0.01,
    critic_verdict: null,
  }),
];

export const fixtureLiveRecord: RunDetailRecord = {
  ...record({
    id: RUN_LIVE,
    status: "running",
    started: new Date(Date.now() - 65_000).toISOString(),
    ended: null,
    prompt_id: "design-001",
    prompt: "Draft the data and API contract for the Claims intake modernisation epic.",
    agent: "research",
    tokens: { input: 8420, output: 0 },
    cost: 0.03,
    critic_verdict: null,
    result_excerpt: null,
  }),
  result_text: null,
};

export const fixturePrompts: WirePromptList = {
  milestone: { id: "design-blueprint", name: "Design Blueprint" },
  prompts: [
    {
      id: "design-001",
      title: "Draft data and API contract",
      agent_hint: "research",
      read_only: false,
      after: null,
      after_satisfied: true,
      tags: ["specify", "backend"],
      artifact_target: "docs/blueprint-claims-intake.md",
      inputs: [
        { key: "epic_name", label: "Epic name", default: "", remembered: "Claims intake modernisation" },
        { key: "target_repo", label: "Target repo", default: "", remembered: "acme-claims-api" },
        { key: "contract_style", label: "Contract style (optional)", default: "REST + OpenAPI 3.1", remembered: null },
      ],
      history: null,
    },
    {
      id: "design-002",
      title: "Diagram the blueprint — journey, repos, open questions",
      agent_hint: "documentation",
      read_only: false,
      after: "design-001",
      after_satisfied: false,
      tags: ["specify", "diagrams"],
      artifact_target: "docs/diagrams/blueprint-user-journey.md",
      inputs: [],
      history: null,
    },
    {
      id: "design-004",
      title: "Generate Jira stories with BDD acceptance criteria",
      agent_hint: "documentation",
      read_only: false,
      after: null,
      after_satisfied: true,
      tags: ["specify", "planning"],
      artifact_target: "docs/jira-stories.csv",
      inputs: [],
      history: { last_run_at: "2026-11-28T15:12:00Z", status: "completed", cost: 0.34 },
    },
  ],
};

export const fixtureModels = {
  models: [
    { id: "claude-opus-5-5", name: "Claude Opus 5.5", runtime: "claude-cli", tier: "premium", cost_level: "high", available: true },
    { id: "deepseek-flash", name: "DeepSeek V4.1 Flash", runtime: "openai-sdk", tier: "standard", cost_level: "low", available: true },
  ],
};

export const fixtureAgents = {
  agents: [
    { id: "research", name: "Research", role: "Investigates" },
    { id: "engineer", name: "Engineer", role: "Implements" },
  ],
};

export const fixtureAwaiting: WireAwaiting = {
  batch: {
    id: "2026-11-30T10:02:11Z",
    created: "2026-11-30T10:02:11Z",
    source_run_id: RUN_DONE,
    questions: [
      {
        id: "1",
        register_id: "OQ-3",
        prompt: "Should the claims intake API be REST with OpenAPI 3.1, or is the GraphQL gateway in scope for v1?",
        recommendation: "REST with OpenAPI 3.1.",
        blocks: "Freezing endpoint URLs in the contract.",
      },
      {
        id: "2",
        register_id: "OQ-4",
        prompt: "Where should uploaded claim documents sit until virus scanning completes?",
        recommendation: "Reuse the S3 quarantine bucket.",
        blocks: "The upload DTO.",
      },
    ],
  },
};
