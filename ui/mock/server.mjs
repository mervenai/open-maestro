#!/usr/bin/env node
// Mock Maestro console API for UI development, tests and screenshots.
//
// Implements the Slice B contract (runs, prompts, Inbox, interactions,
// catalogue, SSE) plus the Slice A reads the shell needs, over Node built-ins
// only. A scripted runtime replays the preview's design-001 run, writes an
// awaiting-input batch of 2, runs the rulings follow-up, supports Cancel and
// answers 409 while a run is active.
//
//   node mock/server.mjs                        # API on 127.0.0.1:7341 (npm run dev:mock)
//   node mock/server.mjs --static ../src/open_maestro/ui/static   # also serve the built SPA
//   node mock/server.mjs --port 7400 --speed 0.25                  # 4x faster scripts
//
// The Slice A fixtures are imported from src/test/fixtures.ts (Node >= 23.6
// strips the type annotations), so the mock and the Vitest suites agree.

import { createServer } from "node:http";
import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, extname, isAbsolute, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { fixtureMilestones, fixtureProject } from "../src/test/fixtures.ts";
import { PROMPT_TEXT, QUESTIONS, RESULTS, askScript, designScript, followScript } from "./scripts.mjs";

const UI_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..");

const { values: args } = parseArgs({
  options: {
    port: { type: "string", default: process.env.MAESTRO_UI_PORT ?? "7341" },
    static: { type: "string" },
    speed: { type: "string", default: process.env.MOCK_SPEED ?? "1" },
    quiet: { type: "boolean", default: false },
  },
});

const PORT = Number(args.port);
const SPEED = Number(args.speed) > 0 ? Number(args.speed) : 1;
const STATIC_DIR = args.static ? resolveStatic(args.static) : null;
const BUFFER = 2000;
const HEARTBEAT_MS = 15_000;

function resolveStatic(p) {
  if (isAbsolute(p)) return p;
  const fromCwd = resolve(process.cwd(), p);
  return existsSync(fromCwd) ? fromCwd : resolve(UI_DIR, p);
}

const log = (...a) => {
  if (!args.quiet) console.log("[mock]", ...a);
};

// ---------------------------------------------------------------- catalogue
const MODELS = [
  { id: "claude-opus-5-5", name: "Claude Opus 5.5", runtime: "claude-cli", tier: "premium", cost_level: "high", available: true, pin: 4.0, pout: 20.0 },
  { id: "claude-sonnet-5-5", name: "Claude Sonnet 5.5", runtime: "claude-cli", tier: "standard", cost_level: "medium", available: true, pin: null, pout: null },
  { id: "deepseek-flash", name: "DeepSeek V4.1 Flash", runtime: "openai-sdk", tier: "standard", cost_level: "low", available: true, pin: 0.3, pout: 1.2 },
];
const AGENTS = [
  { id: "research", name: "Research", role: "Investigates codebases and drafts specifications" },
  { id: "engineer", name: "Engineer", role: "Implements and refactors code" },
  { id: "documentation", name: "Documentation", role: "Writes docs, diagrams and stories" },
  { id: "product-owner", name: "Product owner", role: "Breaks epics down and prioritises" },
];
const modelById = (id) => MODELS.find((m) => m.id === id) ?? MODELS[0];
const costOf = (model, tin, tout) => {
  const m = modelById(model);
  return m.pin == null ? null : Math.round(((tin * m.pin) / 1e6 + (tout * m.pout) / 1e6) * 10000) / 10000;
};

const PROMPTS = [
  {
    id: "design-001",
    title: "Draft data and API contract",
    agent_hint: "research",
    read_only: false,
    after: null,
    tags: ["specify", "backend"],
    artifact_target: "docs/blueprint-claims-intake.md",
    text: PROMPT_TEXT,
    inputs: [
      { key: "epic_name", label: "Epic name", default: "" },
      { key: "target_repo", label: "Target repo", default: "" },
      { key: "contract_style", label: "Contract style (optional)", default: "" },
    ],
  },
  { id: "design-002", title: "Diagram the blueprint — journey, repos, open questions", agent_hint: "documentation", read_only: false, after: "design-001", tags: ["specify", "diagrams"], artifact_target: "docs/diagrams/blueprint-user-journey.md" },
  { id: "design-003", title: "Create UX/template spec", agent_hint: "research", read_only: false, after: null, tags: ["specify", "frontend"], artifact_target: "docs/template-spec.md" },
  { id: "design-004", title: "Generate Jira stories with BDD acceptance criteria", agent_hint: "documentation", read_only: false, after: null, tags: ["specify", "planning"], artifact_target: "docs/jira-stories.csv" },
  { id: "design-005", title: "Conduct design review and sign-off", agent_hint: "research", read_only: true, after: null, tags: ["decide", "verify"], artifact_target: "docs/design-signoff.md" },
];

// ---------------------------------------------------------------- state
const state = {
  seq: 0,
  buffer: [], // last BUFFER frames
  clients: new Set(),
  runs: new Map(), // id -> { record, events, result_text, timers, script, idx, kind, ... }
  active: null, // run id
  batch: null, // awaiting-input batch
  interactions: new Map(), // id -> { interaction, resolve }
  remembered: { epic_name: "Claims intake modernisation", target_repo: "acme-claims-api" },
};

// Crockford base32 ULID (time-ordered), like turns/context.py:new_run_id.
const CROCK = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
function ulid(ms = Date.now()) {
  let t = "";
  let n = ms;
  for (let i = 0; i < 10; i++) {
    t = CROCK[n % 32] + t;
    n = Math.floor(n / 32);
  }
  let r = "";
  for (let i = 0; i < 16; i++) r += CROCK[Math.floor(Math.random() * 32)];
  return t + r;
}

function baseRecord(over) {
  return {
    id: over.id,
    surface: "ui",
    status: "running",
    started: new Date().toISOString(),
    ended: null,
    prompt: "",
    prompt_id: null,
    epic_id: null,
    milestone_id: null,
    agent: null,
    runtime: null,
    model: null,
    session_id: null,
    tokens: null,
    cost: null,
    critic_verdict: null,
    permission_denials: [],
    artifact_warning: null,
    awaiting: 0,
    error: null,
    result_excerpt: null,
    dry_run: false,
    ...over,
  };
}

// Past runs from the preview, oldest first; started = N days/minutes ago.
const PAST = [
  ["intake-001", "Read and summarize the PRD/RFP", "research", "claude-opus-5-5", 38420, 5210, 221, "completed", 12 * 1440],
  ["intake-002", "Identify existing service/code reuse", "research", "deepseek-flash", 52110, 4880, 178, "completed", 12 * 1440 - 29],
  ["intake-003", "Create a risk register", "research", "claude-opus-5-5", 29870, 3940, 132, "completed", 11 * 1440],
  ["intake-004", "Create the epic breakdown", "product-owner", "claude-opus-5-5", 44300, 7120, 245, "completed", 11 * 1440 - 52],
  ["plan-001", "Verify architecture against real repos", "research", "claude-opus-5-5", 61050, 6300, 320, "completed", 9 * 1440],
  ["plan-002", "Define ratified design decisions", "research", "claude-opus-5-5", 33900, 4410, 167, "completed", 9 * 1440 - 145],
  [null, "List risks touching claim attachments", "engineer", "deepseek-flash", 12400, 1900, 48, "completed", 5 * 1440],
  ["design-003", "Create UX/template spec", "research", "claude-opus-5-5", 8200, 600, 51, "cancelled", 4 * 1440],
  ["design-003", "Create UX/template spec", "research", "claude-opus-5-5", 31600, 5020, 182, "completed", 2 * 1440],
  ["design-004", "Generate Jira stories with BDD acceptance criteria", "documentation", "claude-opus-5-5", 40750, 8960, 236, "completed", 200],
];
for (const [promptId, title, agent, model, tin, tout, dur, status, minutesAgo] of PAST) {
  const startMs = Date.now() - minutesAgo * 60_000;
  const id = ulid(startMs);
  const record = baseRecord({
    id,
    surface: promptId ? "repl" : "ui",
    status,
    started: new Date(startMs).toISOString(),
    ended: new Date(startMs + dur * 1000).toISOString(),
    prompt: title,
    prompt_id: promptId,
    epic_id: promptId ? "claims-intake" : null,
    agent,
    model,
    runtime: modelById(model).runtime,
    session_id: "9f2e" + id.slice(-4).toLowerCase(),
    tokens: { input: tin, output: tout },
    cost: costOf(model, tin, tout),
    critic_verdict: status === "completed" && promptId?.startsWith("design") ? "PASS" : null,
    result_excerpt: status === "cancelled" ? null : `${title}: completed.`,
    error: status === "cancelled" ? "Cancelled by the operator." : null,
  });
  state.runs.set(id, { record, events: [], result_text: record.result_excerpt, timers: [] });
}

function historyFor(promptId) {
  const runs = [...state.runs.values()].map((r) => r.record).filter((r) => r.prompt_id === promptId);
  if (runs.length === 0) return null;
  runs.sort((a, b) => (a.started < b.started ? 1 : -1));
  const last = runs[0];
  return { last_run_at: last.started, status: last.status, cost: last.cost, runs: runs.length };
}

function promptsPayload() {
  const design001Done = [...state.runs.values()].some((r) => r.record.prompt_id === "design-001" && ["completed", "awaiting_input"].includes(r.record.status));
  return {
    milestone: { id: "design-blueprint", name: "Design Blueprint" },
    prompts: PROMPTS.map((p) => ({
      ...p,
      after_satisfied: !p.after || (p.after === "design-001" && design001Done),
      inputs: (p.inputs ?? []).map((i) => ({ ...i, remembered: state.remembered[i.key] ?? null })),
      history: historyFor(p.id),
    })),
  };
}

// ---------------------------------------------------------------- events
function emit(event, runId, payload = {}) {
  const frame = { seq: ++state.seq, run_id: runId ?? null, ts: new Date().toISOString(), event, ...payload };
  state.buffer.push(frame);
  if (state.buffer.length > BUFFER) state.buffer.shift();
  if (runId && state.runs.has(runId)) state.runs.get(runId).events.push(frame);
  const chunk = sseChunk(frame);
  for (const res of state.clients) res.write(chunk);
  return frame;
}

const sseChunk = (frame) => `id: ${frame.seq}\nevent: ${frame.event}\ndata: ${JSON.stringify(frame)}\n\n`;

// ---------------------------------------------------------------- runs
function lockHolder() {
  if (!state.active) return null;
  const r = state.runs.get(state.active).record;
  return { pid: process.pid, surface: r.surface, started: r.started };
}

function conflict(res) {
  return json(res, 409, { error: "run_in_progress", run_id: state.active, holder: lockHolder() });
}

function startRun({ kind, promptId = null, prompt, agent, model, followUpOf = null, dryRun = false, escalate = false, batchId = null }) {
  const id = ulid();
  const runtime = modelById(model).runtime;
  const record = baseRecord({
    id,
    prompt,
    prompt_id: promptId,
    epic_id: promptId ? "claims-intake" : null,
    milestone_id: promptId ? "design-blueprint" : null,
    agent,
    model,
    runtime,
    session_id: kind === "ask" ? "7c2d1a09" : "3b1c9e4a",
    dry_run: dryRun,
  });
  const script = dryRun ? [] : kind === "design" ? designScript(model, runtime) : kind === "follow" ? followScript(model, runtime, batchId) : askScript(model, runtime, agent, escalate);
  const run = { record, events: [], result_text: null, timers: [], script, idx: 0, kind, tin: 0, tout: 0, followUpOf, startMs: Date.now(), paused: false };
  state.runs.set(id, run);
  if (dryRun) {
    emit("run.started", id, { prompt_id: null, surface: "ui", agent, runtime, model });
    emit("task.received", id, { msg: "free-form · surface=ui · dry_run=true" });
    emit("agent.selected", id, { msg: `${agent} (router) · dry run, no model call` });
    record.status = "completed";
    record.ended = new Date().toISOString();
    run.result_text = `Dry run: routes to ${agent} on ${model} via ${runtime}. Nothing was sent; no session was saved.`;
    record.result_excerpt = run.result_text.slice(0, 500);
    emit("run.completed", id, { status: "completed", tokens: null, cost: null, critic_verdict: null, awaiting: 0 });
    return id;
  }
  state.active = id;
  emit("run.started", id, { prompt_id: promptId, surface: "ui", agent, runtime, model, started: record.started });
  schedule(run);
  log("run started", id, kind, promptId ?? "free-form");
  return id;
}

function schedule(run) {
  const base = Date.now();
  const offset = run.idx < run.script.length ? run.script[run.idx].t : 0;
  run.timers = run.script.slice(run.idx).map((step, i) => {
    const idx = run.idx + i;
    return setTimeout(() => applyStep(run, idx), Math.max(0, (step.t - offset) * SPEED) + (base - Date.now()));
  });
  // Finish 600 ms (scaled) after the last step.
  const last = run.script.at(-1);
  run.timers.push(setTimeout(() => finishRun(run, "completed"), ((last ? last.t - offset : 0) + 600) * SPEED));
}

function applyStep(run, idx) {
  if (run.record.status !== "running" || run.paused || idx !== run.idx) return;
  const step = run.script[idx];
  run.idx += 1;
  if (step.pauseFor) {
    pauseForInteraction(run, step.pauseFor);
    return;
  }
  run.tin += step.usage?.in ?? 0;
  run.tout += step.usage?.out ?? 0;
  const usage = step.usage ? { tokens: { input: run.tin, output: run.tout }, cost: costOf(run.record.model, run.tin, run.tout) } : {};
  run.record.tokens = { input: run.tin, output: run.tout };
  run.record.cost = costOf(run.record.model, run.tin, run.tout);
  if (step.event === "chain.critic_gate") run.record.critic_verdict = step.payload.verdict;
  emit(step.event, run.record.id, { ...step.payload, ...usage });
}

function pauseForInteraction(run, spec) {
  run.paused = true;
  for (const t of run.timers) clearTimeout(t);
  run.timers = [];
  const id = `ia-${ulid().slice(-8).toLowerCase()}`;
  const interaction = { id, run_id: run.record.id, key: spec.key, kind: spec.kind, message: spec.prompt, choices: spec.choices ?? null, default: spec.default ?? null };
  state.interactions.set(id, {
    interaction,
    resolve: (value) => {
      emit("interaction.resolved", run.record.id, { id, key: spec.key, value });
      run.paused = false;
      if (run.record.status !== "running") return;
      if (spec.kind === "confirm" && value !== true) {
        emit("run.notice", run.record.id, { level: "warning", message: "Escalation cancelled." });
        finishRun(run, "cancelled", "Escalation cancelled.");
        return;
      }
      schedule(run);
    },
  });
  emit("interaction.requested", run.record.id, { id, key: spec.key, kind: spec.kind, prompt: spec.prompt, choices: spec.choices ?? null, default: spec.default ?? null });
}

function finishRun(run, status, error = null) {
  const r = run.record;
  if (r.status !== "running") return;
  for (const t of run.timers) clearTimeout(t);
  run.timers = [];
  for (const [iid, entry] of state.interactions) if (entry.interaction.run_id === r.id) state.interactions.delete(iid);
  r.ended = new Date().toISOString();
  r.error = error;
  if (status === "completed") {
    run.result_text = RESULTS[run.kind] ?? RESULTS.ask;
    if (run.kind === "design") {
      state.batch = { id: r.ended.slice(0, 19) + "Z", created: r.ended.slice(0, 19) + "Z", source_run_id: r.id, questions: QUESTIONS };
      r.awaiting = QUESTIONS.length;
      status = "awaiting_input";
    }
    if (run.kind === "follow") r.critic_verdict = "PASS";
  } else if (status === "cancelled") {
    run.result_text = error ?? "Cancelled by the operator. Nothing after the last tool result ran.";
  }
  r.status = status;
  r.result_excerpt = run.result_text ? run.result_text.slice(0, 500) : null;
  if (state.active === r.id) state.active = null;
  // Record first, then the event, so a refetch on run.completed sees the final record.
  emit("run.completed", r.id, {
    status,
    tokens: r.tokens,
    cost: r.cost,
    critic_verdict: r.critic_verdict,
    awaiting: r.awaiting,
    ...(status === "cancelled" ? { msg: `status=cancelled · ${error ?? "runtime process terminated"}` } : {}),
  });
  if (r.awaiting > 0) emit("awaiting.updated", null, { count: r.awaiting, source_run_id: r.id });
  log("run finished", r.id, status);
}

// ---------------------------------------------------------------- http
function json(res, status, body) {
  const data = body === undefined ? "" : JSON.stringify(body);
  res.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  res.end(data);
}

async function readBody(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  if (chunks.length === 0) return {};
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch {
    return null;
  }
}

function openEvents(req, res, url) {
  res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache", Connection: "keep-alive", "X-Accel-Buffering": "no" });
  res.write("retry: 1500\n\n");
  const header = req.headers["last-event-id"];
  const sinceRaw = header ?? url.searchParams.get("since");
  if (sinceRaw != null && /^\d+$/.test(String(sinceRaw))) {
    const since = Number(sinceRaw);
    const oldest = state.buffer[0]?.seq ?? state.seq + 1;
    if (since < oldest - 1) res.write(`event: reset\ndata: ${JSON.stringify({ event: "reset", oldest })}\n\n`);
    for (const f of state.buffer) if (f.seq > since) res.write(sseChunk(f));
  }
  state.clients.add(res);
  const hb = setInterval(() => res.write(": hb\n\n"), HEARTBEAT_MS);
  req.on("close", () => {
    clearInterval(hb);
    state.clients.delete(res);
  });
}

const MIME = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".json": "application/json", ".woff2": "font/woff2" };

function serveStatic(res, pathname) {
  if (!STATIC_DIR) return json(res, 404, { error: "not_found", detail: "Start the mock with --static <dir> to serve the SPA." });
  const safe = normalize(decodeURIComponent(pathname)).replace(/^(\.\.[/\\])+/, "");
  let file = join(STATIC_DIR, safe);
  if (!file.startsWith(STATIC_DIR) || !existsSync(file) || statSync(file).isDirectory()) file = join(STATIC_DIR, "index.html");
  if (!existsSync(file)) return json(res, 404, { error: "no_build", detail: `No index.html in ${STATIC_DIR}; run npm run build.` });
  res.writeHead(200, { "Content-Type": MIME[extname(file)] ?? "application/octet-stream" });
  res.end(readFileSync(file));
}

async function route(req, res) {
  const url = new URL(req.url, `http://${req.headers.host ?? "127.0.0.1"}`);
  const p = url.pathname;
  const m = req.method;
  if (!p.startsWith("/api/")) return serveStatic(res, p);

  if (m === "GET" && p === "/api/health") return json(res, 200, { status: "ok", version: "mock" });
  if (m === "POST" && p === "/api/auth") {
    // MAE-179: the real console also checks the secret on every call; the mock does not.
    res.writeHead(200, { "Content-Type": "application/json", "Set-Cookie": `om_session_${PORT}=mock; HttpOnly; SameSite=Strict; Path=/` });
    return res.end(JSON.stringify({ session_secret: "mock-session-secret" }));
  }
  if (m === "POST" && p === "/api/events/ticket") return json(res, 200, { ticket: "mock-ticket", expires_in: 30 });
  if (m === "GET" && p === "/api/project") {
    const holder = lockHolder();
    return json(res, 200, { ...fixtureProject, lock: holder ? { held: true, run_id: state.active, ...holder } : null, active_run_id: state.active });
  }
  if (m === "GET" && p === "/api/milestones") return json(res, 200, fixtureMilestones);
  if (m === "GET" && p === "/api/events") return openEvents(req, res, url);
  if (m === "GET" && p === "/api/prompts") return json(res, 200, promptsPayload());
  if (m === "GET" && p === "/api/models") return json(res, 200, { models: MODELS.map((x) => ({ id: x.id, name: x.name, runtime: x.runtime, tier: x.tier, cost_level: x.cost_level, available: x.available })) });
  if (m === "GET" && p === "/api/agents") return json(res, 200, { agents: AGENTS });

  if (m === "GET" && p === "/api/runs") {
    const limit = Number(url.searchParams.get("limit") ?? 50);
    const runs = [...state.runs.values()].map((r) => r.record).sort((a, b) => (a.started < b.started ? 1 : -1));
    return json(res, 200, { runs: runs.slice(0, limit) });
  }
  if (m === "POST" && p === "/api/runs") {
    const body = await readBody(req);
    if (!body || (!body.prompt_id && !body.text)) return json(res, 422, { error: "invalid_request", detail: "prompt_id or text is required" });
    if (state.active && !body.dry_run) return conflict(res);
    const model = body.model && MODELS.some((x) => x.id === body.model) ? body.model : MODELS[0].id;
    if (body.prompt_id) {
      const prompt = PROMPTS.find((x) => x.id === body.prompt_id);
      if (!prompt) return json(res, 404, { error: "unknown_prompt" });
      for (const [k, v] of Object.entries(body.input_answers ?? {})) if (typeof v === "string" && v !== "") state.remembered[k] = v;
      const kind = prompt.id === "design-001" ? "design" : "ask";
      const run_id = startRun({ kind, promptId: prompt.id, prompt: prompt.text ?? prompt.title, agent: body.agent_id ?? prompt.agent_hint, model });
      return json(res, 202, { run_id });
    }
    const agent = body.agent_id ?? "research";
    const run_id = startRun({ kind: "ask", prompt: body.text, agent, model, dryRun: body.dry_run === true, escalate: /escalat/i.test(body.text) });
    return json(res, 202, { run_id });
  }
  const runMatch = /^\/api\/runs\/([0-9A-Z]{26})(\/events|\/cancel)?$/.exec(p);
  if (runMatch) {
    const run = state.runs.get(runMatch[1]);
    if (!run) return json(res, 404, { error: "unknown_run" });
    if (m === "GET" && !runMatch[2]) return json(res, 200, { ...run.record, result_text: run.result_text });
    if (m === "GET" && runMatch[2] === "/events") return json(res, 200, { events: run.events });
    if (m === "POST" && runMatch[2] === "/cancel") {
      if (run.record.status !== "running") return json(res, 409, { error: "not_active" });
      setTimeout(() => finishRun(run, "cancelled"), 150 * SPEED);
      return json(res, 202, { status: "cancelling" });
    }
  }
  if (p.startsWith("/api/runs/")) return json(res, 404, { error: "unknown_run" });

  if (m === "GET" && p === "/api/awaiting-input") return json(res, 200, { batch: state.batch });
  if (m === "POST" && p === "/api/awaiting-input") {
    const body = await readBody(req);
    if (!state.batch || !body || body.batch_id !== state.batch.id) return json(res, 409, { error: "stale_batch" });
    if (state.active) return conflict(res);
    const answers = body.answers ?? {};
    const lines = state.batch.questions.map((q) => {
      const a = answers[q.id];
      return a === "DEFER" ? `${q.register_id}: DECLINED to rule; keep it open.` : `${q.register_id}: ${a ?? ""}`;
    });
    const source = state.batch.source_run_id;
    const batchId = state.batch.id;
    state.batch = null;
    emit("awaiting.cleared", null, { batch_id: batchId });
    const run_id = startRun({ kind: "follow", promptId: "design-001", prompt: `Rulings on the kickoff questions:\n${lines.join("\n")}`, agent: "research", model: MODELS[0].id, followUpOf: source, batchId });
    return json(res, 202, { run_id });
  }
  if (m === "GET" && p === "/api/interactions") return json(res, 200, { pending: [...state.interactions.values()].map((e) => e.interaction) });
  const ia = /^\/api\/interactions\/([\w-]+)$/.exec(p);
  if (ia && m === "POST") {
    const entry = state.interactions.get(ia[1]);
    if (!entry) return json(res, 404, { error: "unknown_interaction" });
    const body = await readBody(req);
    state.interactions.delete(ia[1]);
    entry.resolve(body?.value);
    res.writeHead(204);
    return res.end();
  }
  // e3 Admin sentinel sections (S0, MAE-288; plan §3.2): each slice adds its routes in its own section.
  // --- e3-S1 --- console default model (MAE-290); owner S1.
  if (p === "/api/console/settings") {
    state.consoleSettings ??= { default_model: null, derived_runtime: null, source: "none", file: ".open-maestro/console.yaml", etag: "mock-0", file_default: null, file_state: "missing", stale: false };
    const cs = state.consoleSettings;
    if (m === "GET") return json(res, 200, cs);
    if (m === "PATCH") {
      const tag = String(req.headers["if-match"] ?? "").replaceAll('"', "");
      if (!tag) return json(res, 428, { error: "precondition_required", detail: "Saving console.yaml needs If-Match." });
      if (tag !== cs.etag) return json(res, 409, { error: "drift", detail: "console.yaml changed since it was read; reload and try again." });
      const id = (await readBody(req))?.default_model ?? null;
      const model = id ? MODELS.find((x) => x.id === id) : null;
      if (id && !model) return json(res, 422, { error: "unknown_pin", detail: `Unknown model '${id}'.` });
      state.consoleSettings = { ...cs, default_model: id, derived_runtime: model?.runtime ?? null, source: id ? "file" : "none", etag: `mock-${Number(cs.etag.slice(5)) + 1}`, file_default: id, file_state: "ok", stale: false };
      return json(res, 200, state.consoleSettings);
    }
  }
  // --- end e3-S1 ---
  // --- e3-S2 --- Admin > Models (MAE-291/292); owner S2.
  if (p === "/api/admin/models" && m === "GET") {
    state.adminModels ??= JSON.parse(readFileSync(new URL("../../tests/fixtures/api/admin-models.json", import.meta.url), "utf8"));
    return json(res, 200, state.adminModels);
  }
  const capMatch = /^\/api\/admin\/capabilities\/([\w.-]+)$/.exec(p);
  if (capMatch && m === "PATCH") {
    state.adminModels ??= JSON.parse(readFileSync(new URL("../../tests/fixtures/api/admin-models.json", import.meta.url), "utf8"));
    const row = state.adminModels.rows.find((r) => r.id === capMatch[1]);
    if (!row) return json(res, 404, { error: "unknown_model", detail: "Unknown model." });
    if (!req.headers["if-match"]) return json(res, 428, { error: "precondition_required", detail: "Send If-Match." });
    const body = (await readBody(req)) ?? {};
    delete body.confirm_tracked;
    Object.assign(row, body);
    return json(res, 200, { row, project_file: state.adminModels.project_file, changed: true, comments_preserved: true });
  }
  if (p === "/api/admin/quota/clear" && m === "POST") {
    const cleared = (state.adminModels?.rows ?? []).filter((r) => r.quota.exhausted).map((r) => r.id);
    for (const r of state.adminModels?.rows ?? []) r.quota.exhausted = false;
    return json(res, 200, { cleared });
  }
  // --- end e3-S2 ---
  // --- e3-S3 --- agents, sources, skills, MCP (MAE-293/294); owner S3.
  // The shared contract examples; Sync now answers as the demo does (409 disabled_in_demo).
  const adminRead = /^\/api\/admin\/(agents|sources|skills|mcp)$/.exec(p);
  if (m === "GET" && adminRead) return json(res, 200, JSON.parse(readFileSync(join(UI_DIR, "..", "tests", "fixtures", "api", `admin-${adminRead[1]}.json`), "utf-8")));
  if (m === "POST" && /^\/api\/admin\/sources\/[^/]+\/[^/]+\/sync$/.test(p)) return json(res, 409, { error: "disabled_in_demo", detail: "Sync now is disabled in demo." });
  // --- end e3-S3 ---
  // --- e3-S4 --- usage rollups (MAE-295/296); owner S4.
  // The shared example (the demo fixture's rollup); the mock does not roll up its own runs.
  if (m === "GET" && p === "/api/usage") {
    return json(res, 200, JSON.parse(readFileSync(join(UI_DIR, "..", "tests", "fixtures", "api", "usage-milestone.json"), "utf8")));
  }
  // --- end e3-S4 ---
  return json(res, 404, { error: "not_found", path: p });
}

const server = createServer((req, res) => {
  route(req, res).catch((err) => {
    console.error("[mock]", err);
    if (!res.headersSent) json(res, 500, { error: "mock_error", detail: String(err) });
  });
});

server.listen(PORT, "127.0.0.1", () => {
  log(`console API on http://127.0.0.1:${PORT}${STATIC_DIR ? ` (serving ${STATIC_DIR})` : ""} · speed ${SPEED}`);
});

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    for (const res of state.clients) res.end();
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 500).unref();
  });
}
