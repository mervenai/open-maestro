// Scripted runtime for the mock console API: the preview's designScript,
// followScript and askScript (docs/prototypes/operator-console-preview.html)
// as bus events with Appendix A payloads. `t` is the offset in ms from the
// run start; `usage` adds tokens/cost to the run's cumulative totals, which
// the mock reports on the event as `tokens` / `cost` (see README: contract
// question on live usage).

export const PROMPT_TEXT = [
  "Draft the data and API contract for the Claims intake modernisation epic.",
  "Label the document as draft (e.g. v1.0-draft); this step drafts —",
  "the contract is frozen by design-005 sign-off, never by this step.",
  "Include:",
  "- Request/response DTOs with field types and validation rules",
  "- Idempotency, auth, and error-handling rules",
  "- Endpoint URLs and methods",
  "- Integration events and their payloads",
  "Cite existing code patterns from the codebase.",
].join("\n");

export const FINDINGS = [
  {
    loc: "docs/blueprint-claims-intake.md:13",
    text: "POST /api/claims/intake is anchored [existing] to IntakeController.cs:112, but that controller handles idempotency in an action filter, not the middleware this contract assumes. Flag the mechanism mismatch.",
  },
  {
    loc: "docs/blueprint-claims-intake.md:21",
    text: "lossType values come from the PRD; the ratified prototype also shows travel. Take UI-facing enums from the highest-authority source and note the discrepancy.",
  },
];

export const QUESTIONS = [
  {
    id: "1",
    register_id: "OQ-3",
    prompt: "Should the claims intake API be REST with OpenAPI 3.1, or is the GraphQL gateway in scope for v1?",
    recommendation: "REST with OpenAPI 3.1. Every acme-claims-api controller is REST today and the gateway has no claims schema yet.",
    blocks: "Freezing endpoint URLs in the contract, and design-005 sign-off.",
  },
  {
    id: "2",
    register_id: "OQ-4",
    prompt: "Where should uploaded claim documents sit until virus scanning completes: the existing S3 quarantine bucket or a new Azure Blob container?",
    recommendation: "Reuse the S3 quarantine bucket (acme-docs-quarantine); it already emits the scan-complete event.",
    blocks: "The upload DTO and the claims.document.quarantined event in section 5 of the contract.",
  },
];

const tool = (t, name, input, usage) => ({ t, event: "tool.call", payload: { tool_name: name, input_summary: input, source: "cli-stream" }, usage });
const result = (t, name, summary, usage) => ({ t, event: "tool.result", payload: { tool_name: name, is_error: false, summary, source: "cli-stream" }, usage });
const text = (t, delta, usage) => ({ t, event: "runtime.text", payload: { delta, source: "cli-stream" }, usage });
const msg = (t, event, message, usage) => ({ t, event, payload: { msg: message }, usage });

/** design-001: 24 events, ends with a WARN critic gate and 2 kickoff questions. */
export function designScript(model, runtime) {
  return [
    msg(0, "task.received", "prompt_id=design-blueprint/design-001 surface=ui"),
    msg(600, "memory.recalled", '4 notes · "claims intake contract" (D-4, D-6, OQ-2, RR-2)'),
    msg(1200, "agent.selected", "research (agent_hint) · chain=true · critic=artifact-critic"),
    msg(1800, "runtime.started", `${runtime} · ${model} · permission_mode=auto · session 3b1c9e4a`, { in: 8420 }),
    tool(2600, "Read", '{"file_path": "docs/execution-plan-claims-intake.md"}'),
    result(3200, "Read", "412 lines", { in: 6180 }),
    tool(3900, "Grep", '{"pattern": "ClaimSubmission|IntakeController", "path": "acme-claims-api/src"}'),
    result(4600, "Grep", "9 matches in 4 files", { in: 1240 }),
    text(5400, "Existing intake posts ClaimSubmissionDto to IntakeController; reusing that shape for the v1 contract…", { out: 412 }),
    tool(6400, "Read", '{"file_path": "acme-claims-api/src/Claims/IntakeController.cs"}'),
    result(7000, "Read", "188 lines", { in: 7960 }),
    text(8000, "Status lookup already exists in ClaimStatusController; document upload is net-new.", { out: 655 }),
    tool(9000, "Grep", '{"pattern": "Idempotency-Key", "path": "acme-claims-api/src"}'),
    result(9600, "Grep", "2 matches in 1 file", { in: 980 }),
    text(10600, "Drafting DTOs, idempotency rules and the open design tasks table (OQ-3, OQ-4)…", { out: 538 }),
    tool(11800, "Write", '{"file_path": "docs/blueprint-claims-intake.md", "content": "# Claims Intake Blueprint…"}', { out: 3904 }),
    result(12600, "Write", "44 lines", { in: 310 }),
    tool(13400, "Edit", '{"file_path": ".open-maestro/milestones.yaml"} · mirror OQ-3, OQ-4 as design-blueprint blockers', { out: 486 }),
    result(14000, "Edit", "applied", { in: 220 }),
    text(15000, "Contract drafted as v1.0-draft; two blocking questions need a ruling before design-005.", { out: 520 }),
    {
      t: 16200,
      event: "chain.critic_gate",
      payload: { critic: "artifact-critic", verdict: "WARN", mode: "advisory", findings: FINDINGS },
      usage: { in: 15900, out: 378 },
    },
    msg(17400, "runtime.completed", "exit 0 · tokens 41,210 in / 6,893 out"),
    msg(18200, "session.saved", "session 3b1c9e4a · .open-maestro/sessions/3b1c9e4a.yaml"),
  ];
}

/** Rulings follow-up in the same session. */
export function followScript(model, runtime, batchId) {
  return [
    msg(0, "task.received", `follow-up · rulings for batch ${batchId} · same session`),
    msg(700, "runtime.started", `${runtime} · ${model} · resume session 3b1c9e4a`, { in: 6200 }),
    tool(1600, "Read", '{"file_path": "docs/blueprint-claims-intake.md"}'),
    result(2300, "Read", "44 lines", { in: 3100 }),
    text(3200, "Recording the ruling on OQ-3 as D-7; OQ-4 stays open and deferred.", { out: 380 }),
    tool(4300, "Edit", '{"file_path": "docs/blueprint-claims-intake.md"} · close OQ-3, append D-7 to design-decisions.md', { out: 840 }),
    result(5200, "Edit", "applied", { in: 540 }),
    text(6200, "Endpoints are now REST + OpenAPI 3.1; OQ-4 remains a design-blueprint blocker.", { out: 200 }),
    msg(7000, "runtime.completed", "exit 0 · tokens 9,840 in / 1,420 out"),
    msg(7600, "session.saved", "session 3b1c9e4a"),
  ];
}

/**
 * Free-form Ask. Long enough (~14 s) to cancel from the browser. When the
 * request mentions "escalat", the turn stops at an escalation confirm
 * (`pauseFor`) until the operator answers it in the Inbox or Run detail.
 */
export function askScript(model, runtime, agent, escalate) {
  const steps = [
    msg(0, "task.received", "free-form · surface=ui"),
    msg(600, "agent.selected", `${agent} (router) · chain=true`),
    msg(1200, "runtime.started", `${runtime} · ${model} · permission_mode=auto`, { in: 5400 }),
    tool(2200, "Grep", '{"pattern": "claim", "path": "docs"}'),
    result(2900, "Grep", "31 matches in 9 files", { in: 1120 }),
  ];
  if (escalate) {
    steps.push({
      t: 3600,
      event: "interaction.requested",
      pauseFor: { key: "escalation", kind: "confirm", prompt: "This request needs a frontier model. Escalate to claude-opus-5-5 (premium, cost_level high)?", default: false },
    });
  }
  steps.push(
    tool(4400, "Read", '{"file_path": "docs/intake-api-contract-v0.md"}'),
    result(5200, "Read", "96 lines", { in: 2400 }),
    text(6400, "Three endpoints touch attachments: POST /api/claims/{id}/documents, GET …/documents, and the quarantine webhook.", { out: 610 }),
    tool(7600, "Grep", '{"pattern": "Attachment|Document", "path": "acme-claims-api/src"}'),
    result(8400, "Grep", "14 matches in 5 files", { in: 1900 }),
    text(10000, "Answer drafted from 9 project docs.", { out: 380 }),
    msg(12600, "runtime.completed", "exit 0", { out: 240 }),
    msg(13400, "session.saved", "session 7c2d1a09"),
  );
  return steps;
}

export const RESULTS = {
  design:
    "Wrote docs/blueprint-claims-intake.md (44 lines, v1.0-draft): 3 endpoints (2 [existing], 1 [net-new]), ClaimSubmissionDto with validation rules, Idempotency-Key and RFC 7807 error handling, 2 integration events, and an open design tasks table. OQ-3 and OQ-4 are mirrored into milestones.yaml as design-blueprint blockers. Two kickoff questions are waiting in the Inbox.",
  follow:
    "Recorded the OQ-3 ruling as D-7 (REST + OpenAPI 3.1) in docs/design-decisions.md and updated section 2 of the blueprint. OQ-4 is deferred and still blocks design-005.",
  ask: "Answer drafted from 9 project documents: three endpoints touch claim attachments (POST /api/claims/{id}/documents [net-new], GET /api/claims/{id}/documents, and the scan-complete webhook).",
};
