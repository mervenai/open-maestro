/**
 * Unified diff → table rows for the Artifacts view (e2 B2.2, MAE-134).
 *
 * The diff text is model-written file content: it is only ever rendered as
 * React text nodes from these rows, never as HTML.
 */

export type DiffRowKind = "meta" | "hunk" | "add" | "del" | "ctx" | "note";

export interface DiffRow {
  kind: DiffRowKind;
  /** Line number in the base (deleted and context lines). */
  oldNo: number | null;
  /** Line number in the working tree (added and context lines). */
  newNo: number | null;
  text: string;
}

/**
 * Why: the Milestones board and Run detail link to one milestone's diff.
 * What: `/gates?view=artifacts&milestone=<epic>/<id>` plus `&base=run:<id>`
 * when a run baseline is given. Test: diff.test.
 */
export function artifactDiffHref(epicId: string, milestoneId: string, runId?: string): string {
  const q = new URLSearchParams({ view: "artifacts", milestone: `${epicId}/${milestoneId}` });
  if (runId) q.set("base", `run:${runId}`);
  return `/gates?${q.toString()}`;
}

const HUNK =/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

/**
 * Why: the API serves `git diff` text; the view shows it as the preview's
 * `.diff` table with line numbers, hunk rows and +/− colouring.
 * What: one row per line. Before the first hunk of each file (`diff --git`,
 * `index`, `---`, `+++`, mode lines) rows are `meta`; `@@ -a,b +c,d @@`
 * starts a `hunk` and resets the counters; then `+` → `add`, `-` → `del`,
 * ` ` (or an empty line) → `ctx`, `\ No newline at end of file` → `note`,
 * until the next `diff --git`. A trailing newline adds no row.
 * Test: diff.test.ts (hunk, add, delete, context, no-newline marker, two files).
 */
export function parseUnifiedDiff(text: string): DiffRow[] {
  const lines = text.split("\n");
  if (lines.at(-1) === "") lines.pop();
  const rows: DiffRow[] = [];
  let inHunk = false;
  let oldNo = 0;
  let newNo = 0;
  for (const line of lines) {
    const hunk = HUNK.exec(line);
    if (line.startsWith("diff --git ")) inHunk = false;
    if (hunk) {
      inHunk = true;
      oldNo = Number(hunk[1]);
      newNo = Number(hunk[2]);
      rows.push({ kind: "hunk", oldNo: null, newNo: null, text: line });
    } else if (!inHunk) {
      rows.push({ kind: "meta", oldNo: null, newNo: null, text: line });
    } else if (line.startsWith("+")) {
      rows.push({ kind: "add", oldNo: null, newNo: newNo++, text: line });
    } else if (line.startsWith("-")) {
      rows.push({ kind: "del", oldNo: oldNo++, newNo: null, text: line });
    } else if (line.startsWith("\\")) {
      rows.push({ kind: "note", oldNo: null, newNo: null, text: line });
    } else {
      rows.push({ kind: "ctx", oldNo: oldNo++, newNo: newNo++, text: line });
    }
  }
  return rows;
}
