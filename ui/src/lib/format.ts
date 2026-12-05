/**
 * Display formatters shared by Launch, Run detail, Runs, Inbox and the
 * Dashboard. Number and time formats follow the preview (`fmtInt`, `fmtCost`,
 * `fmtClock`, `fmtDur`, `fmtTs`). Every time is shown in the browser's local
 * zone; never slice an ISO string (MAE-273).
 */

const pad = (n: number, w = 2): string => String(n).padStart(w, "0");

/** Why/What: 41210 → "41,210"; null → "—". Test: fmtInt(41210) === "41,210". */
export function fmtInt(n: number | null | undefined): string {
  return n == null ? "—" : Math.round(n).toLocaleString("en-US");
}

/** Why/What: USD, display only; null → "n/a" (no list price). Test: fmtCost(0.3) === "$0.30". */
export function fmtCost(c: number | null | undefined): string {
  return c == null ? "n/a" : `$${c.toFixed(2)}`;
}

/** Why/What: elapsed seconds as a ticking "mm:ss" clock. Test: fmtClock(75) === "01:15". */
export function fmtClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${pad(Math.floor(s / 60))}:${pad(s % 60)}`;
}

/** Why/What: finished duration "3m 41s". Test: fmtDur(221) === "3m 41s". */
export function fmtDur(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}m ${pad(s % 60)}s`;
}

/** Why/What: log timestamp "HH:MM:SS.mmm" in local time; unparsable → "". Test: format.test. */
export function fmtTs(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
}

/**
 * Why: Runs and Launch history show when, compactly, like the preview
 * ("Today 09:41", "Nov 28 15:12").
 * What: local "Today HH:MM" for today, else "Mon DD HH:MM"; unparsable → "—".
 * Test: a timestamp from today starts with "Today ".
 */
export function fmtWhen(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return `Today ${hm}`;
  return `${d.toLocaleString("en-US", { month: "short" })} ${d.getDate()} ${hm}`;
}

/**
 * Why: MAE-273: absolute times (Projects "Last opened", a blocker's day) were
 * cut out of the UTC string, so they read hours off outside UTC; the server
 * sends UTC `Z` (DN-e2.1-3) and only the browser shows local time.
 * What: local "YYYY-MM-DD HH:MM", or "YYYY-MM-DD" with `dateOnly`; unparsable → "—".
 * Test: under TZ=Pacific/Auckland, fmtStamp("2026-11-30T09:15:00Z") === "2026-11-30 22:15".
 */
export function fmtStamp(iso: string | null | undefined, dateOnly = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const day = `${String(d.getFullYear())}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return dateOnly ? day : `${day} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Why/What: 26-char ULIDs are long for tables; keep 12 + "…". Test: shortId("01JE1A9R6K2TX5HB8N3VD0QZ7K") === "01JE1A9R6K2T…". */
export function shortId(id: string): string {
  return id.length > 13 ? `${id.slice(0, 12)}…` : id;
}

/**
 * Why/What: seconds between two ISO times (end defaults to `nowMs`); 0 when
 * the start is unparsable. Test: elapsedSeconds("…:00Z", "…:30Z") === 30.
 */
export function elapsedSeconds(startIso: string | null | undefined, endIso?: string | null, nowMs: number = Date.now()): number {
  const start = startIso ? Date.parse(startIso) : Number.NaN;
  if (Number.isNaN(start)) return 0;
  const end = endIso ? Date.parse(endIso) : nowMs;
  return Math.max(0, ((Number.isNaN(end) ? nowMs : end) - start) / 1000);
}

/** Why/What: a record's title is the first line of its prompt, capped at 90 chars. Test: "a\nb" → "a". */
export function promptTitle(prompt: string | null | undefined): string {
  const first = (prompt ?? "").split("\n").find((l) => l.trim() !== "") ?? "";
  const t = first.trim();
  return t.length > 90 ? `${t.slice(0, 89)}…` : t;
}
