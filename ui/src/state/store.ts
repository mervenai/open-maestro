import { create } from "zustand";
import { normalizeInteraction } from "../api/normalize";
import type { PendingInteraction, RunStatus } from "../api/runTypes";
import { toLogLine, USAGE_EVENTS, usageOf, type EventFrame, type LogLine, type UsageSnapshot } from "../lib/events";

/** The run the server reported via `run.started` (or the Runs list on load). */
export interface ActiveRun {
  runId: string;
  promptId: string | null;
  startedAt: string;
}

/** Live view of one run: its log buffer, last seq and cumulative usage. */
export interface RunLive {
  lines: LogLine[];
  usage: UsageSnapshot;
  /** run_seq of the frame `usage` came from; an older replayed frame never replaces it. */
  usageSeq: number | null;
  /** Final status from `run.completed`, before the record is refetched. */
  status: RunStatus | null;
}

/** What the Inbox shows after "Send as next turn". */
export interface SentRulings {
  batchId: string;
  runId: string | null;
  queuedBehind: string | null;
  payload: { batch_id: string; answers: Record<string, string> };
  deferred: { id: string; registerId: string | null; question: string }[];
}

export type StreamStatus = "idle" | "connecting" | "open" | "unavailable";

/** Per-run log buffers keep at most this many lines (oldest dropped), like the server's ring buffer. */
export const LOG_CAP = 2000;

export interface ConsoleState {
  sessionExpired: boolean;
  activeRun: ActiveRun | null;
  runs: Record<string, RunLive>;
  interactions: PendingInteraction[];
  /** Open awaiting-input questions (kickoff rulings). */
  inboxCount: number;
  streamStatus: StreamStatus;
  /** Highest SSE seq seen; the browser resumes after it via Last-Event-ID. */
  lastSeq: number | null;
  lastRulings: SentRulings | null;
  /** MAE-201: the Launch chain toggle per prompt id, for this browser session. */
  launchChain: Record<string, boolean>;
  setLaunchChain: (promptId: string, chain: boolean) => void;
  expireSession: () => void;
  setActiveRun: (run: ActiveRun | null) => void;
  ingest: (frame: EventFrame) => void;
  seedRunEvents: (runId: string, frames: EventFrame[]) => void;
  setInteractions: (list: PendingInteraction[]) => void;
  removeInteraction: (id: string) => void;
  setInboxCount: (count: number) => void;
  setStreamStatus: (status: StreamStatus) => void;
  setLastRulings: (sent: SentRulings | null) => void;
}

const EMPTY_USAGE: UsageSnapshot = { tokensIn: null, tokensOut: null, cost: null, partial: false };

const initial = {
  sessionExpired: false,
  activeRun: null,
  runs: {},
  interactions: [],
  inboxCount: 0,
  streamStatus: "idle" as StreamStatus,
  lastSeq: null,
  lastRulings: null,
  launchChain: {},
};

/** Run buffers kept in memory; older ones (never the active run) are evicted and refetched from `/events` if reopened. */
export const RUN_BUFFERS_KEPT = 20;

/** Why/What: identity of an event independent of `seq` (the persisted log may omit it). Test: store.test seq-less merge. */
const contentKey = (l: LogLine): string => `${l.ts}|${l.name}|${l.msg}`;

const tsOf = (l: LogLine): number => {
  const t = Date.parse(l.ts);
  return Number.isNaN(t) ? 0 : t;
};

/**
 * Why: SSE and the persisted `/events` log can deliver the same event; a
 * reconnect replays from Last-Event-ID; the persisted log may omit `seq`.
 * The buffer must hold each event once, in order, and never grow past LOG_CAP.
 * What: de-duplicates by line id (`s<seq>`) and by content (ts + name +
 * message, which catches a seq-less persisted copy of a live line); orders
 * by seq when every line has one, else by timestamp (stable); keeps the
 * newest LOG_CAP lines.
 * Test: store.test: duplicate seqs collapse; seq-less + live merge once;
 * 2,005 lines → 2,000, newest kept.
 */
export function mergeLines(existing: LogLine[], incoming: LogLine[]): LogLine[] {
  const ids = new Set<string>();
  const contents = new Set<string>();
  const merged: LogLine[] = [];
  for (const line of [...existing, ...incoming]) {
    const ck = contentKey(line);
    if (ids.has(line.id) || contents.has(ck)) continue;
    ids.add(line.id);
    contents.add(ck);
    merged.push(line);
  }
  if (merged.every((l) => l.seq !== null)) merged.sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0));
  else merged.sort((a, b) => tsOf(a) - tsOf(b));
  return merged.length > LOG_CAP ? merged.slice(merged.length - LOG_CAP) : merged;
}

/**
 * Why: every streamed frame appends one line; re-merging up to 2,000 lines
 * per `runtime.text` delta is wasted work.
 * What: appends in place (new array, no re-sort) when the line's seq is
 * newer than the buffer's last; otherwise falls back to `mergeLines`.
 * Test: store.test (in-order appends keep order; a replayed seq is dropped).
 */
export function appendLine(lines: LogLine[], line: LogLine): LogLine[] {
  const last = lines.at(-1);
  if (line.seq !== null && (last === undefined || (last.seq !== null && line.seq > last.seq))) {
    const next = lines.length >= LOG_CAP ? lines.slice(lines.length - LOG_CAP + 1) : lines.slice();
    next.push(line);
    return next;
  }
  return mergeLines(lines, [line]);
}

/**
 * Why/What: keeps at most RUN_BUFFERS_KEPT run buffers, evicting the least
 * recently touched (object insertion order) but never `keep`.
 * Test: store.test: 25 runs → 20 kept, the active one included.
 */
function pruneRuns(runs: Record<string, RunLive>, keep: string | null): Record<string, RunLive> {
  const ids = Object.keys(runs);
  if (ids.length <= RUN_BUFFERS_KEPT) return runs;
  const out: Record<string, RunLive> = {};
  const evictable = ids.filter((id) => id !== keep);
  const drop = new Set(evictable.slice(0, ids.length - RUN_BUFFERS_KEPT));
  for (const id of ids) if (!drop.has(id)) out[id] = runs[id] as RunLive;
  return out;
}

/**
 * Why: MAE-195: `run.usage` is the run's running total and replaces the
 * previous value (the per-call `max` hid a chain's sum); a persisted frame
 * replayed after a newer live one must not roll the strip back.
 * What: the usage after `f`: unchanged when `f` carries none (`usageOf`) or
 * is older (run_seq) than the frame the current value came from.
 * Test: store.test "run.usage replaces" and "an older replayed frame".
 */
function withUsage(live: RunLive, f: EventFrame): Pick<RunLive, "usage" | "usageSeq"> {
  const usage = usageOf(f);
  const seq = f.runSeq ?? null;
  if (!usage || (seq !== null && live.usageSeq !== null && seq < live.usageSeq)) return { usage: live.usage, usageSeq: live.usageSeq };
  return { usage, usageSeq: seq ?? live.usageSeq };
}

function liveOf(runs: Record<string, RunLive>, runId: string): RunLive {
  return runs[runId] ?? { lines: [], usage: EMPTY_USAGE, usageSeq: null, status: null };
}

const RUN_STATUS_SET = new Set<string>(["queued", "running", "awaiting_input", "completed", "failed", "cancelled"]);

/**
 * Why: the EventSource handler, the 401 handler and screen mutations live
 * outside React's tree or across screens and must update shared live state;
 * Zustand's `getState()` makes that a plain call (DN-5).
 * What: session flag, the active run, per-run log buffers with cumulative
 * usage, pending mid-turn interactions, the open kickoff-question count, the
 * stream status and last seq, and the last rulings sent from the Inbox.
 * `ingest` is the single reducer for SSE frames.
 * Test: `store.test.ts` (reducer), `events.test.tsx` (wired to EventSource);
 * `resetConsoleStore()` runs between tests.
 */
export const useConsoleStore = create<ConsoleState>()((set) => ({
  ...initial,
  expireSession: () => {
    set({ sessionExpired: true });
  },
  setActiveRun: (activeRun) => {
    set({ activeRun });
  },
  ingest: (frame) => {
    set((s) => {
      const next: Partial<ConsoleState> = {};
      if (frame.seq !== null) next.lastSeq = Math.max(s.lastSeq ?? frame.seq, frame.seq);
      const runId = frame.runId;
      const p = frame.payload;

      if (runId) {
        const live = liveOf(s.runs, runId);
        const status = frame.name === "run.completed" && typeof p.status === "string" && RUN_STATUS_SET.has(p.status) ? (p.status as RunStatus) : live.status;
        // Re-insert at the end so object order tracks recency for pruning.
        const others = Object.fromEntries(Object.entries(s.runs).filter(([id]) => id !== runId));
        next.runs = pruneRuns(
          {
            ...others,
            [runId]: {
              lines: USAGE_EVENTS.has(frame.name) ? live.lines : appendLine(live.lines, toLogLine(frame, live.lines.length)),
              ...withUsage(live, frame),
              status,
            },
          },
          s.activeRun?.runId ?? runId,
        );
      }

      switch (frame.name) {
        case "run.started":
          if (runId) {
            next.activeRun = {
              runId,
              promptId: typeof p.prompt_id === "string" ? p.prompt_id : null,
              startedAt: typeof p.started === "string" ? p.started : frame.ts,
            };
          }
          break;
        case "run.completed":
          if (!runId || s.activeRun?.runId === runId) next.activeRun = null;
          if (typeof p.awaiting === "number" && p.awaiting > 0) next.inboxCount = p.awaiting;
          break;
        case "interaction.requested": {
          const id = typeof p.id === "string" ? p.id : null;
          if (id && !s.interactions.some((i) => i.id === id)) {
            next.interactions = [...s.interactions, normalizeInteraction({ ...p, id, run_id: runId })];
          }
          break;
        }
        case "interaction.resolved": {
          const id = typeof p.id === "string" ? p.id : null;
          if (id) next.interactions = s.interactions.filter((i) => i.id !== id);
          break;
        }
        case "awaiting.updated":
        case "awaiting.written":
        case "awaiting.cleared": {
          const n = typeof p.count === "number" ? p.count : Array.isArray(p.questions) ? p.questions.length : null;
          if (frame.name === "awaiting.cleared") next.inboxCount = 0;
          else if (n !== null) next.inboxCount = n;
          break;
        }
        default:
          break;
      }
      return next;
    });
  },
  seedRunEvents: (runId, frames) => {
    set((s) => {
      const live = liveOf(s.runs, runId);
      // GET /api/runs/{id}/events numbers events within the run: that is the runSeq.
      const numbered = frames.map((f) => ({ ...f, runSeq: f.runSeq ?? f.seq }));
      const lines = numbered.filter((f) => !USAGE_EVENTS.has(f.name)).map((f, i) => toLogLine(f, i));
      const usage = numbered.reduce<RunLive>((l, f) => ({ ...l, ...withUsage(l, f) }), live);
      return { runs: { ...s.runs, [runId]: { ...usage, lines: mergeLines(lines, live.lines) } } };
    });
  },
  setInteractions: (interactions) => {
    // One card per id (MAE-212): a list that repeats an id never renders it twice.
    const seen = new Set<string>();
    set({ interactions: interactions.filter((i) => !seen.has(i.id) && Boolean(seen.add(i.id))) });
  },
  removeInteraction: (id) => {
    set((s) => ({ interactions: s.interactions.filter((i) => i.id !== id) }));
  },
  setInboxCount: (inboxCount) => {
    set({ inboxCount: Math.max(0, inboxCount) });
  },
  setStreamStatus: (streamStatus) => {
    set({ streamStatus });
  },
  setLastRulings: (lastRulings) => {
    set({ lastRulings });
  },
  setLaunchChain: (promptId, chain) => {
    set((s) => ({ launchChain: { ...s.launchChain, [promptId]: chain } }));
  },
}));

/** Why/What: the Inbox badge counts kickoff questions plus pending mid-turn interactions. Test: Shell badge in Inbox.test. */
export const selectInboxBadge = (s: ConsoleState): number => s.inboxCount + s.interactions.length;

/** Why/What: restores initial state for test isolation. Test: used in setup.ts. */
export function resetConsoleStore(): void {
  useConsoleStore.setState(initial);
}
