import { describe, expect, it } from "vitest";
import { artifactDiffHref, parseUnifiedDiff, type DiffRow } from "./diff";

describe("artifactDiffHref", () => {
  it("links the Artifacts view of a milestone, optionally from a run's baseline", () => {
    expect(artifactDiffHref("default", "design-blueprint")).toBe("/gates?view=artifacts&milestone=default%2Fdesign-blueprint");
    expect(artifactDiffHref("e", "m", "01RUN")).toBe("/gates?view=artifacts&milestone=e%2Fm&base=run%3A01RUN");
  });
});

const row = (kind: DiffRow["kind"], text: string, oldNo: number | null = null, newNo: number | null = null): DiffRow => ({ kind, oldNo, newNo, text });

describe("parseUnifiedDiff", () => {
  it("reads headers, a hunk, context, deletions, additions and the no-newline marker", () => {
    const text = [
      "diff --git a/docs/a.md b/docs/a.md",
      "index 1a2b3c4..5d6e7f8 100644",
      "--- a/docs/a.md",
      "+++ b/docs/a.md",
      "@@ -3,3 +3,3 @@ ## Section",
      " keep",
      "-old",
      "--- a deleted line that looks like a header",
      "+new",
      "\\ No newline at end of file",
      "",
    ].join("\n");

    expect(parseUnifiedDiff(text)).toEqual([
      row("meta", "diff --git a/docs/a.md b/docs/a.md"),
      row("meta", "index 1a2b3c4..5d6e7f8 100644"),
      row("meta", "--- a/docs/a.md"),
      row("meta", "+++ b/docs/a.md"),
      row("hunk", "@@ -3,3 +3,3 @@ ## Section"),
      row("ctx", " keep", 3, 3),
      row("del", "-old", 4),
      row("del", "--- a deleted line that looks like a header", 5),
      row("add", "+new", null, 4),
      row("note", "\\ No newline at end of file"),
    ]);
  });

  it("numbers a new file from 1 and restarts at the next file's headers", () => {
    const text = "diff --git a/x b/x\nnew file mode 100644\n--- /dev/null\n+++ b/x\n@@ -0,0 +1,2 @@\n+a\n+\ndiff --git a/y b/y\n@@ -1 +1 @@\n-p\n+q\n";

    const rows = parseUnifiedDiff(text);

    expect(rows.filter((r) => r.kind === "add").map((r) => [r.newNo, r.text])).toEqual([
      [1, "+a"],
      [2, "+"],
      [1, "+q"],
    ]);
    expect(rows.filter((r) => r.kind === "meta").map((r) => r.text)).toEqual(["diff --git a/x b/x", "new file mode 100644", "--- /dev/null", "+++ b/x", "diff --git a/y b/y"]);
  });

  it("treats an empty line inside a hunk as context and returns nothing for empty text", () => {
    expect(parseUnifiedDiff("@@ -1,2 +1,2 @@\n\n x\n").map((r) => r.kind)).toEqual(["hunk", "ctx", "ctx"]);
    expect(parseUnifiedDiff("")).toEqual([]);
  });
});
