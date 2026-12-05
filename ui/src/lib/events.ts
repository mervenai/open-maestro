/**
 * Pure event-frame handling for the live log: parse an SSE / NDJSON frame,
 * turn it into a LogStream line, and read cumulative token usage from it.
 */

export type Json = Record<string, unknown>;

export const isObject = (v: unknown): v is Json => typeof v === "object" && v !== null && !Array.isArray(v);

export interface EventFrame {
  /** Console-wide feed counter (SSE `id:`); used for `?since=` resume. */
  seq: number | null;
  /**
   * The event's 1-based position within its run: SSE `run_seq`, or the `seq`
   * of `GET /api/runs/{id}/events`. Keys run log lines so a persisted copy
   * and a live copy of one event collapse. Null when unknown.
   */
  runSeq?: number | null;
  runId: string | null;
  ts: string;
  name: string;
  payload: Json;
}

const ENVELOPE = new Set(["seq", "run_seq", "run_id", "ts", "event", "type", "payload"]);

/**
 * Why: the backend brief sends `{seq, run_id, ts, event, ...payload}` (flat,
 * name under `event`) while design Appendix A wraps `{seq, run_id, ts, type,
 * payload}`; `/api/runs/{id}/events` may omit `seq`. One parser serves SSE and
 * the persisted log.
 * What: name = `event` ?? `type` ?? the SSE event name; payload = `payload`
 * when it is an object, else every non-envelope key; run id from the frame or
 * the payload; seq from the frame, else `fallbackSeq` (the SSE `id:`).
 * Returns null for non-objects or frames without a name.
 * Test: flat and wrapped frames parse to the same EventFrame.
 */
export function parseFrame(raw: unknown, fallbackName?: string, fallbackSeq?: number | null): EventFrame | null {
  if (!isObject(raw)) return null;
  const name = typeof raw.event === "string" ? raw.event : typeof raw.type === "string" ? raw.type : fallbackName;
  if (!name) return null;
  let payload: Json;
  if (isObject(raw.payload)) {
    payload = raw.payload;
  } else {
    payload = {};
    for (const [k, v] of Object.entries(raw)) if (!ENVELOPE.has(k)) payload[k] = v;
  }
  const runId = typeof raw.run_id === "string" ? raw.run_id : typeof payload.run_id === "string" ? payload.run_id : null;
  const seq = typeof raw.seq === "number" ? raw.seq : fallbackSeq ?? null;
  const runSeq = typeof raw.run_seq === "number" ? raw.run_seq : null;
  const ts = typeof raw.ts === "string" ? raw.ts : new Date().toISOString();
  return { seq, runSeq, runId, ts, name, payload };
}

/**
 * Why/What: parses an SSE `data:` string; malformed JSON → null.
 * Test: parseSseData('{"event":"x"}', "x", 3)?.seq === 3; parseSseData("nope") === null.
 */
export function parseSseData(data: unknown, name?: string, lastEventId?: string): EventFrame | null {
  if (typeof data !== "string") return null;
  const idSeq = lastEventId && /^\d+$/.test(lastEventId) ? Number(lastEventId) : null;
  try {
    return parseFrame(JSON.parse(data) as unknown, name, idSeq);
  } catch {
    return null;
  }
}

export type LogKind = "" | "tool" | "text" | "warn" | "done" | "crit";

export interface Finding {
  loc: string;
  text: string;
}

export interface LogLine {
  /** Stable React key and de-duplication key. */
  id: string;
  seq: number | null;
  ts: string;
  name: string;
  kind: LogKind;
  msg: string;
  findings: Finding[];
}

const str = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : typeof v === "number" || typeof v === "boolean" ? String(v) : JSON.stringify(v));

function joinDot(...parts: unknown[]): string {
  return parts.map(str).filter((p) => p !== "").join(" · ");
}

function compactPayload(p: Json): string {
  return Object.entries(p)
    .filter(([k, v]) => k !== "run_id" && k !== "source" && v != null && v !== "")
    .map(([k, v]) => `${k}=${str(v)}`)
    .join(" ");
}

function findingsOf(p: Json): Finding[] {
  const raw = p.findings;
  if (!Array.isArray(raw)) return [];
  return raw.filter(isObject).map((f) => ({ loc: str(f.loc ?? f.location ?? f.file), text: str(f.text ?? f.message ?? f.summary) }));
}

function verdictKind(v: string): LogKind {
  const u = v.toUpperCase();
  if (u === "BLOCK" || u === "FAIL") return "crit";
  if (u === "WARN") return "warn";
  return "done";
}

/**
 * Why: the log shows one readable line per event with the preview's kinds
 * (tool / text / warn / done / crit), whatever emitter produced it.
 * What: an explicit `msg`/`message` wins; otherwise known events are
 * formatted from their Appendix A payloads (`tool.call` → "Read · {input}",
 * `chain.critic_gate` → "WARN · artifact-critic · 2 findings · advisory",
 * `critic.decision` → "acknowledged · gate 1 · operator · note" (e2 B1.3),
 * `chain.step_started` → "step 2/3 · code-critic · kimi-cli/kimi-for-coding" (MAE-200),
 * `run.completed` → "status=… · critic_verdict=… · awaiting=N"); unknown
 * events render their payload as `key=value` pairs.
 * Test: logs.test.ts covers each kind and the unknown fallback.
 */
export function formatEvent(f: EventFrame): { kind: LogKind; msg: string; findings: Finding[] } {
  const p = f.payload;
  const explicit = str(p.msg ?? p.message);
  let kind: LogKind = "";
  let msg = "";
  let findings: Finding[] = [];
  switch (f.name) {
    case "tool.call":
      kind = "tool";
      msg = joinDot(p.tool_name ?? p.name, p.input_summary ?? p.tool_input);
      break;
    case "tool.result":
      kind = p.is_error === true ? "warn" : "tool";
      msg = joinDot(p.tool_name ?? p.name, p.is_error === true ? "error" : "ok", p.summary);
      break;
    case "runtime.text":
      kind = "text";
      msg = str(p.delta ?? p.text);
      break;
    case "runtime.permission_denied":
      kind = "warn";
      msg = joinDot("denied", p.tool_name, p.input_summary, p.reason);
      break;
    case "chain.critic_gate": {
      const verdict = str(p.verdict ?? p.critic_verdict ?? "PASS");
      findings = findingsOf(p);
      const n = typeof p.finding_count === "number" ? p.finding_count : findings.length;
      kind = verdictKind(verdict);
      msg = joinDot(verdict, p.critic, `${n} finding${n === 1 ? "" : "s"}`, p.mode);
      break;
    }
    case "critic.decision":
      // e2 B1.3 (spec §5.2): "overridden · gate 1 · operator · accepted risk".
      kind = p.decision === "overridden" || p.decision === "rejected" ? "warn" : "done";
      msg = joinDot(p.decision, `gate ${str(p.n)}`, p.decided_by, p.note);
      break;
    case "chain.step_started":
    case "chain.step_completed": {
      const done = f.name === "chain.step_completed";
      const where = [p.runtime, p.model].map(str).filter(Boolean).join("/");
      kind = done ? (p.is_error === true ? "crit" : p.verdict ? verdictKind(str(p.verdict)) : "done") : "";
      msg = joinDot(
        `step ${str(p.step)}/${str(p.total)}`,
        p.agent_id,
        where,
        done ? (p.is_error === true ? "error" : "done") : "",
        done && p.verdict ? str(p.verdict) : "",
      );
      break;
    }
    case "runtime.completed":
      kind = "done";
      break;
    case "run.completed": {
      const status = str(p.status);
      kind = status === "failed" || status === "cancelled" || status === "refused" ? "crit" : "done";
      msg = joinDot(
        `status=${status}`,
        p.critic_verdict ? `critic_verdict=${str(p.critic_verdict)}` : "",
        typeof p.awaiting === "number" && p.awaiting > 0 ? `awaiting=${p.awaiting}` : "",
        p.error,
      );
      break;
    }
    case "run.started":
      msg = joinDot(p.prompt_id ? `prompt_id=${str(p.prompt_id)}` : "free-form", p.agent, p.runtime, p.model);
      break;
    case "notice": {
      const level = str(p.level);
      kind = level === "error" ? "crit" : level === "warning" || level === "warn" ? "warn" : "";
      break;
    }
    case "interaction.requested":
      kind = "warn";
      msg = joinDot(p.kind, p.prompt ?? p.message);
      break;
    default:
      break;
  }
  if (explicit) msg = explicit;
  if (!msg) msg = compactPayload(p);
  if (findings.length === 0) findings = findingsOf(p);
  return { kind, msg, findings };
}

/**
 * Why: a run's log merges its persisted events with live SSE frames; only the
 * per-run number is shared by both copies of an event (the feed seq is
 * console-wide, the timestamps differ by a few ms).
 * What: EventFrame → LogLine keyed and ordered by `runSeq` (`r<n>`), else by
 * the feed seq (`s<seq>`, frames from an older server), else ts+name+index.
 * Test: store.test "ingest + seedRunEvents"; logs.test.
 */
export function toLogLine(f: EventFrame, index = 0): LogLine {
  const { kind, msg, findings } = formatEvent(f);
  const runSeq = f.runSeq ?? null;
  const id = runSeq != null ? `r${runSeq}` : f.seq != null ? `s${f.seq}` : `t${f.ts}|${f.name}|${index}`;
  return { id, seq: runSeq ?? f.seq, ts: f.ts, name: f.name, kind, msg, findings };
}

/** Usage ticks (e2.1 S2): they update the metric strip and are not log lines. */
export const USAGE_EVENTS: ReadonlySet<string> = new Set(["run.usage", "runtime.usage"]);

export interface UsageSnapshot {
  tokensIn: number | null;
  tokensOut: number | null;
  cost: number | null;
  /** True while a call's output and cost are lower bounds (`run.usage` `cost_partial`), or the run's usage is partial. */
  partial: boolean;
}

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * Why: MAE-195 (e2.1 S2): a run's live total comes from `run.usage` (the
 * per-run meter: completed calls summed plus the call in progress) and its
 * final one from `run.completed`; per-call events must not feed the strip
 * (taking their max hid a chain's running total).
 * What: `run.usage` → `{tokens_in, tokens_out, cost, partial: cost_partial}`;
 * `run.completed` carrying `tokens`/`cost` → those (`partial`: `usage_partial`);
 * any other frame → null (it does not change the snapshot).
 * Test: events.test usageOf; store.test "run.usage replaces".
 */
export function usageOf(f: Pick<EventFrame, "name" | "payload">): UsageSnapshot | null {
  const p = f.payload;
  if (f.name === "run.usage") return { tokensIn: num(p.tokens_in), tokensOut: num(p.tokens_out), cost: num(p.cost), partial: p.cost_partial === true };
  if (f.name !== "run.completed" || (!isObject(p.tokens) && num(p.cost) === null)) return null;
  const t = isObject(p.tokens) ? p.tokens : {};
  return { tokensIn: num(t.input), tokensOut: num(t.output), cost: num(p.cost), partial: p.usage_partial === true };
}
