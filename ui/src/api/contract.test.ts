/**
 * The committed console API contract, SPA side (DN-e2-10, e2 slice B1.0).
 *
 * Why: the backend's `tests/test_api_contract_e2.py` validates the shared
 * examples in `tests/fixtures/api/*.json` against the pydantic models; this
 * suite loads the same bytes, validates them against `docs/api/openapi.json`
 * (the document `schema.d.ts` is generated from) and feeds them through
 * `normalize.ts`. A field renamed on either side fails one of the two suites.
 * What: a small JSON-Schema checker for the OpenAPI subset FastAPI emits
 * ($ref, type, anyOf, enum, const, properties, required, additionalProperties,
 * items), one case per example, a negative case, and the normalizers.
 * Test: this file (`npm test`).
 */
import { describe, expect, it } from "vitest";
import { formatEvent, parseFrame, type EventFrame } from "../lib/events";
import { normalizeSummary } from "../lib/milestones";
import { agentsOf, catalogOf, eventsOf, interactionsOf, normalizeAwaiting, normalizePromptList, runsOf, sortRunsNewestFirst } from "./normalize";
import type { WirePromptList } from "./runTypes";
import type { components } from "./schema";

type Schemas = components["schemas"];
type JsonSchema = Record<string, unknown>;

// Vite resolves these relative to this file, wherever the runner starts.
const EXAMPLES = import.meta.glob<unknown>("../../../tests/fixtures/api/*.json", { eager: true, import: "default" });
const OPENAPI = import.meta.glob<{ components: { schemas: Record<string, JsonSchema> } }>("../../../docs/api/openapi.json", {
  eager: true,
  import: "default",
});

const openapi = Object.values(OPENAPI)[0];
if (!openapi) throw new Error("docs/api/openapi.json not found");
const schemas = openapi.components.schemas;
const exampleNames = Object.keys(EXAMPLES).map((file) => file.slice(file.lastIndexOf("/") + 1, -".json".length));

/* e3 Admin sentinel sections (S0, MAE-288; plan §3.2): each slice maps its examples here, mirroring `_E3_S<n>_EXAMPLES` in contract.py. */
// --- e3-S1 --- console default model (MAE-290); owner S1.
const E3_S1_EXAMPLE_SCHEMAS: Record<string, keyof Schemas> = { "console-settings": "ConsoleSettings" };
// --- end e3-S1 ---
// --- e3-S2 --- Admin > Models (MAE-291/292); owner S2.
const E3_S2_EXAMPLE_SCHEMAS: Record<string, keyof Schemas> = {
  "models-config-error": "ModelCatalog",
  "admin-models": "AdminModels",
  "admin-capability-result": "AdminCapabilityResult",
  "admin-quota-cleared": "QuotaCleared",
};
// --- end e3-S2 ---
// --- e3-S3 --- agents, sources, skills, MCP (MAE-293/294); owner S3.
const E3_S3_EXAMPLE_SCHEMAS: Record<string, keyof Schemas> = {
  "admin-agents": "AdminAgents",
  "admin-sources": "AdminSources",
  "admin-skills": "AdminSkills",
  "admin-mcp": "AdminMcp",
  "admin-sync-accepted": "SyncAccepted",
  "event-admin-sources-synced": "AdminSourcesSyncedEvent",
};
// --- end e3-S3 ---
// --- e3-S4 --- usage rollups (MAE-295/296); owner S4.
const E3_S4_EXAMPLE_SCHEMAS: Record<string, keyof Schemas> = { "usage-milestone": "UsageRollup" };
// --- end e3-S4 ---
// --- e3-S7 --- per-session secret, SSE tickets (MAE-179); owner S7.
const E3_S7_EXAMPLE_SCHEMAS: Record<string, keyof Schemas> = { "auth-session": "AuthSession", "event-ticket": "EventTicket" };
// --- end e3-S7 ---

/** Example file stem -> the component schema it must satisfy (mirrors `contract.response_examples()`). */
const EXAMPLE_SCHEMAS: Record<string, keyof Schemas | "ApiError"> = {
  health: "Health",
  project: "ProjectInfo",
  "project-init": "ProjectInitResult",
  milestones: "MilestonePlanView",
  "milestone-status-change": "StatusChangeResult",
  "blocker-added": "BlockerAdded",
  "blocker-resolved": "BlockerResolved",
  projects: "ProjectList",
  "project-open": "OpenResult",
  prompts: "PromptList",
  "run-accepted": "RunAccepted",
  runs: "RunList",
  "run-detail": "RunDetail",
  "run-events": "RunEventList",
  "run-cancel": "CancelAccepted",
  "awaiting-input": "AwaitingInput",
  interactions: "InteractionList",
  models: "ModelCatalog",
  agents: "AgentList",
  "session-reset": "SessionReset",
  // Todos & Notes (e2 B3).
  todos: "TodoList",
  todo: "TodoResult",
  "memory-status": "MemoryStatus",
  "memory-search": "MemorySearchResults",
  "memory-note": "MemoryNote",
  "event-todo-updated": "TodoUpdatedEvent",
  error: "ApiError",
  "invalid-request": "InvalidRequest",
  // Event payloads (e2 B1.2): `event-<name, dots as dashes>`.
  "event-chain-critic-gate": "CriticGateEvent",
  // e2 B1.3: the decision endpoint, the gates view and the decision event.
  "critic-decision": "CriticDecisionResult",
  gates: "GateStatus",
  "event-critic-decision": "CriticDecisionEvent",
  // e2 B2: the Gates & Review doc picker and one persona report.
  "gate-docs": "GateDocList",
  "gate-report": "PersonaReport",
  // e2 B1.5: the persona-review listing and one stored report.
  reviews: "ReviewList",
  "review-report": "ReviewReport",
  // e2 B1.6: the milestone artifact list and diff (git and non-git).
  artifacts: "ArtifactList",
  "artifact-diff": "ArtifactDiff",
  "artifact-diff-not-git": "ArtifactDiff",
  // e2.1 S2: live usage events.
  "event-runtime-usage": "RuntimeUsageEvent",
  "event-run-usage": "RunUsageEvent",
  // e2.1 S1: the Launch sheet's rule-based preview.
  "run-preview": "TurnPreview",
  // e2.1 S3: the Run detail follow-up.
  "follow-up-accepted": "FollowUpAccepted",
  // e2.1 S5: tick or untick one exit criterion.
  "milestone-criterion": "CriterionChangeResult",
  // e3 Admin (sections above).
  ...E3_S1_EXAMPLE_SCHEMAS,
  ...E3_S2_EXAMPLE_SCHEMAS,
  ...E3_S3_EXAMPLE_SCHEMAS,
  ...E3_S4_EXAMPLE_SCHEMAS,
  ...E3_S7_EXAMPLE_SCHEMAS,
};

/** `ApiError` is open and not referenced by any route, so it is not in the document. */
const API_ERROR: JsonSchema = {
  type: "object",
  required: ["error", "detail"],
  properties: { error: { type: "string" }, detail: { type: "string" } },
  additionalProperties: true,
};

/** A deep copy of the shared example `name` (tests may modify it). */
function load(name: string): unknown {
  const key = Object.keys(EXAMPLES).find((file) => file.endsWith(`/${name}.json`));
  if (!key) throw new Error(`no example ${name}`);
  return structuredClone(EXAMPLES[key]);
}

function typeOk(type: string, value: unknown): boolean {
  switch (type) {
    case "null":
      return value === null;
    case "array":
      return Array.isArray(value);
    case "object":
      return typeof value === "object" && value !== null && !Array.isArray(value);
    case "integer":
      return Number.isInteger(value);
    default:
      return typeof value === type;
  }
}

/**
 * Why: the SPA needs a dependency-free check that a JSON value fits the
 * contract's schema. What: the violations of `schema` by `value`, as
 * `path: reason` strings ([] when it fits). Test: the cases below.
 */
function validate(schema: JsonSchema, value: unknown, path = "$"): string[] {
  const ref = schema.$ref;
  if (typeof ref === "string") {
    const target = schemas[ref.replace("#/components/schemas/", "")];
    return target ? validate(target, value, path) : [`${path}: unresolved ${ref}`];
  }
  const anyOf = schema.anyOf as JsonSchema[] | undefined;
  if (anyOf) {
    return anyOf.some((option) => validate(option, value, path).length === 0) ? [] : [`${path}: matches no anyOf branch`];
  }
  if ("const" in schema && schema.const !== value) return [`${path}: expected ${JSON.stringify(schema.const)}`];
  const allowed = schema.enum as unknown[] | undefined;
  if (allowed && !allowed.includes(value)) return [`${path}: ${JSON.stringify(value)} not in enum`];
  const type = schema.type as string | undefined;
  if (type && !typeOk(type, value)) return [`${path}: expected ${type}`];
  const errors: string[] = [];
  if (type === "array" && Array.isArray(value) && schema.items) {
    value.forEach((item, i) => errors.push(...validate(schema.items as JsonSchema, item, `${path}[${String(i)}]`)));
  }
  if (type === "object" && typeOk("object", value)) {
    const obj = value as Record<string, unknown>;
    const props = (schema.properties ?? {}) as Record<string, JsonSchema>;
    for (const key of (schema.required ?? []) as string[]) {
      if (!(key in obj)) errors.push(`${path}.${key}: required`);
    }
    for (const [key, item] of Object.entries(obj)) {
      const prop = props[key];
      if (prop) errors.push(...validate(prop, item, `${path}.${key}`));
      else if (schema.additionalProperties === false) errors.push(`${path}.${key}: not in the contract`);
      else if (typeof schema.additionalProperties === "object") {
        errors.push(...validate(schema.additionalProperties as JsonSchema, item, `${path}.${key}`));
      }
    }
  }
  return errors;
}

function schemaFor(name: string): JsonSchema {
  const component = EXAMPLE_SCHEMAS[name];
  if (component === "ApiError") return API_ERROR;
  const schema = component ? schemas[component] : undefined;
  if (!schema) throw new Error(`no schema for example ${name}`);
  return schema;
}

describe("shared API examples", () => {
  it("are exactly the examples the backend validates", () => {
    expect([...exampleNames].sort()).toEqual(Object.keys(EXAMPLE_SCHEMAS).sort());
  });

  it.each(Object.keys(EXAMPLE_SCHEMAS))("%s fits its schema in openapi.json", (name) => {
    expect(validate(schemaFor(name), load(name))).toEqual([]);
  });

  it("rejects a key the contract does not declare", () => {
    const project = { ...(load("project") as Record<string, unknown>), root: "/x" };
    expect(validate(schemaFor("project"), project)).toEqual(["$.root: not in the contract"]);
    const run = load("run-accepted") as Record<string, unknown>;
    expect(validate(schemaFor("run-accepted"), { ...run, run_id: 7 })).toEqual(["$.run_id: expected string"]);
  });
});

describe("shared API examples through normalize.ts", () => {
  it("runs: unwraps and sorts the list", () => {
    const body = load("runs") as Schemas["RunList"];
    const runs = sortRunsNewestFirst(runsOf(body));
    expect(runs).toHaveLength(2);
    expect(Date.parse(runs[0]?.started ?? "")).toBeGreaterThanOrEqual(Date.parse(runs[1]?.started ?? ""));
  });

  it("chain.critic_gate: the log line and findings come from the contract payload (B1.2)", () => {
    const payload = load("event-chain-critic-gate") as Schemas["CriticGateEvent"];
    const frame = parseFrame({ seq: 7, run_id: "R", ts: "t", event: "chain.critic_gate", ...payload });
    expect(frame).not.toBeNull();
    const line = formatEvent(frame as EventFrame);
    expect(line.msg).toBe("WARN · artifact-critic · 2 findings · advisory");
    expect(line.kind).toBe("warn");
    expect(line.findings.map((f) => f.loc)).toEqual(["docs/contract.md:12", ""]);
  });

  it("run detail: critic gates carry findings and files (B1.2)", () => {
    const detail = load("run-detail") as Schemas["RunDetail"];
    const [gate] = detail.critic_gates;
    expect(gate).toMatchObject({ n: 1, verdict: "WARN", files: ["docs/contract.md"] });
    expect(gate?.findings).toHaveLength(2);
  });

  it("critic.decision: the decision endpoint, the record row and the event agree (B1.3)", () => {
    const result = load("critic-decision") as Schemas["CriticDecisionResult"];
    const [decision] = result.gate.decisions;
    expect(decision).toMatchObject({ decision: "acknowledged", decided_by: "operator", surface: "ui" });
    const detail = load("run-detail") as Schemas["RunDetail"];
    expect(detail.critic_gates[0]?.decisions).toEqual(result.gate.decisions);
    const payload = load("event-critic-decision") as Schemas["CriticDecisionEvent"];
    expect(payload).toMatchObject({ run_id: detail.id, n: result.gate.n, decision: decision?.decision, note: decision?.note });
    const frame = parseFrame({ seq: 9, ts: "t", event: "critic.decision", ...payload });
    expect(formatEvent(frame as EventFrame).msg).toBe("acknowledged · gate 1 · operator · Known gap; tracked as OQ-7.");
  });

  it("gates: carried personas read carried, critic rows carry sha and current (B1.3)", () => {
    const status = load("gates") as Schemas["GateStatus"];
    expect(status.rows.find((r) => r.gate === "persona:fidelity")).toMatchObject({ result: "carried", carried_from: "8655c7e4fac0c8da" });
    expect(status.rows.filter((r) => r.kind === "critic").every((r) => r.sha === status.sha && typeof r.current === "boolean")).toBe(true);
  });

  it("reviews: current and stale exclude each other; a doc-less review is neither (B1.5)", () => {
    const { reviews } = load("reviews") as Schemas["ReviewList"];
    expect(reviews.every((r) => !(r.current && r.stale) && (r.doc !== null || (!r.current && !r.stale)))).toBe(true);
    expect(reviews.every((r) => r.id === `${r.id.slice(0, -17)}-${r.sha}`)).toBe(true);
    const report = load("review-report") as Schemas["ReviewReport"];
    expect(reviews.some((r) => r.id === report.review_id && r.stale)).toBe(true);
  });

  it("run events: every frame names its event and is numbered from 1", () => {
    const events = eventsOf(load("run-events") as Schemas["RunEventList"]);
    expect(events.length).toBeGreaterThan(0);
    expect(events[0]?.seq).toBe(1);
    expect(events.every((e) => typeof e.event === "string")).toBe(true);
  });

  it("prompts: inputs and history in the Launch shape", () => {
    // `default` is any YAML scalar on the wire; the example's are strings.
    const list = normalizePromptList(load("prompts") as WirePromptList);
    expect(list.milestone).toMatchObject({ id: "design-blueprint" });
    const design = list.prompts.find((p) => p.id === "design-001");
    expect(design?.inputs.map((i) => i.key)).toEqual(["focus", "style"]);
    expect(design?.inputs[1]).toMatchObject({ initial: "REST", remembered: false });
    expect(list.prompts.find((p) => p.id === "design-002")).toMatchObject({ after: ["design-001"], readOnly: true });
  });

  it("awaiting input: one batch with numbered questions", () => {
    const batch = normalizeAwaiting(load("awaiting-input") as Schemas["AwaitingInput"]);
    expect(batch?.questions.map((q) => [q.id, q.registerId])).toEqual([
      ["1", "OQ-1"],
      ["2", "OQ-2"],
    ]);
    expect(batch?.sourceRunId).toMatch(/^[0-9A-Z]{26}$/);
  });

  it("interactions: a confirm without choices and a select with them", () => {
    const [confirm, select] = interactionsOf(load("interactions") as Schemas["InteractionList"]);
    expect(confirm).toMatchObject({ kind: "confirm", choices: [], default: false });
    expect(select?.choices[0]).toEqual({ value: "acme-claims-api", label: "acme-claims-api (local clone)" });
  });

  it("models and agents: the catalogue and the console default", () => {
    const catalog = catalogOf(load("models") as Schemas["ModelCatalog"]);
    expect(catalog.models).toHaveLength(3);
    expect(catalog.consoleDefault).toMatchObject({ runtime: "scripted", model: null, chain: false, chain_supported: false, swarm_supported: false });
    expect(catalog.consoleDefault.cost_tier).toEqual({ tier: "scripted", cost_level: "none" });
    expect(catalog.consoleDefault.chain_forced_reason).toBe("This console replays a recorded script, which cannot plan a chain.");
    expect(agentsOf(load("agents") as Schemas["AgentList"]).map((a) => a.id)).toEqual(["analyst", "engineer"]);
  });

  it("milestones: the summary normalises", () => {
    const plan = load("milestones") as Schemas["MilestonePlanView"];
    const summary = normalizeSummary(plan.summary);
    expect(summary.overallPct).toBe(plan.summary.overall_completion);
    expect(summary.currentRef).toBe(plan.summary.current_milestone_ids[0] ?? null);
  });
});

/* e3 Admin sentinel sections (S0, MAE-288): each slice adds its normalize/contract cases in its own section. */
// --- e3-S1 --- console default model (MAE-290); owner S1.
// --- end e3-S1 ---
// --- e3-S2 --- Admin > Models (MAE-291/292); owner S2.
describe("e3 S2: models config_error survives catalogOf", () => {
  it("carries the invalid file through, and null when absent", () => {
    const broken = catalogOf(load("models-config-error") as Schemas["ModelCatalog"]);
    expect(broken.configError).toMatchObject({ file: "/home/dev/project/.open-maestro/capabilities.yaml", line: 3 });
    expect(broken.models.length).toBeGreaterThan(0);
    expect(catalogOf(load("models") as Schemas["ModelCatalog"]).configError).toBeNull();
    expect(catalogOf({ models: [] }).configError).toBeNull();
  });
});
// --- end e3-S2 ---
// --- e3-S3 --- agents, sources, skills, MCP (MAE-293/294); owner S3.
describe("e3 S3 admin registry examples (MAE-293)", () => {
  it("the MCP example names env keys and headers but holds no demo secret", () => {
    const mcp = load("admin-mcp") as Schemas["AdminMcp"];
    expect(JSON.stringify(mcp)).not.toContain("demo-secret-not-real");
    expect(mcp.servers.map((s) => s.name)).toEqual(["demo-http", "demo-tracker"]);
    expect(mcp.servers[1]?.env_keys).toEqual(["TRACKER_TOKEN"]);
  });
});
// --- end e3-S3 ---
// --- e3-S4 --- usage rollups (MAE-295/296); owner S4.
describe("e3 S4 usage rollup (MAE-296)", () => {
  it("usage-milestone: the demo's groups, Unattributed last, coverage stated", () => {
    const body = load("usage-milestone") as Schemas["UsageRollup"];
    expect(body.groups.map((g) => g.label)).toEqual(["default/intake-discovery", "default/design-blueprint", "default/execution-planning", "Unattributed"]);
    expect(body.groups.map((g) => g.key)).toContain("ms:default/design-blueprint");
    expect(body.coverage).toMatchObject({ runs: 11, keep: 200, truncated: false, unattributed_runs: 1 });
    expect(body.totals.by_basis.scripted).toBeCloseTo(body.totals.cost ?? 0);
  });

  it("runs: records written before S4 still validate (cost_basis optional)", () => {
    const record = (load("runs") as Schemas["RunList"]).runs[0];
    expect(record?.cost_basis).toBeUndefined();
  });
});
// --- end e3-S4 ---
// --- e3-S7 --- per-session secret, SSE tickets (MAE-179); owner S7.
describe("e3 S7: the auth and ticket bodies the SPA reads", () => {
  it("POST /api/auth answers 200 with session_secret; POST /api/events/ticket with ticket and expires_in", () => {
    const paths = (openapi as unknown as { paths: Record<string, Record<string, { responses: Record<string, unknown> }>> }).paths;
    expect(Object.keys(paths["/api/auth"]?.post?.responses ?? {})).toContain("200");
    expect(Object.keys(paths["/api/auth"]?.post?.responses ?? {})).not.toContain("204");
    expect(Object.keys(paths["/api/events/ticket"]?.post?.responses ?? {})).toContain("200");
    const auth = load("auth-session") as Schemas["AuthSession"];
    const ticket = load("event-ticket") as Schemas["EventTicket"];
    expect(Object.keys(auth)).toEqual(["session_secret"]);
    expect(ticket.expires_in).toBeGreaterThan(0);
  });
});
// --- end e3-S7 ---
