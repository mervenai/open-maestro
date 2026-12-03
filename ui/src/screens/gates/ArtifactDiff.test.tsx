import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { ArtifactList } from "../../api/gateQueries";
import { fixtureMilestones } from "../../test/fixtures";
import { mockFetch, renderApp } from "../../test/render";
import { artifactRoutes, CURRENT_MILESTONE, exampleArtifactDiff, exampleArtifacts, exampleNotGit, fileDiffKey } from "../../test/routesArtifacts";

/**
 * Artifacts view of Gates & Review (e2 B1.6 / B2.2, MAE-134). Mocks come from
 * `test/routesArtifacts.ts`, which reads the shared examples
 * `tests/fixtures/api/artifacts.json`, `artifact-diff.json` and
 * `artifact-diff-not-git.json`; scenarios override values, never shapes.
 */

const BLUEPRINT = "docs/blueprint-claims-intake.md";
const CONTRACT = "docs/intake-api-contract.md";
const SPEC = "docs/claims-spec.md";
const DELETED = "docs/jira-export.csv";
const URL_ARTIFACTS = `/gates?view=artifacts`;

/** Why/What: the request URLs the spy saw for `path` (`/api/artifacts...`). Test: helper. */
function urls(spy: ReturnType<typeof mockFetch>, prefix: string): string[] {
  return spy.mock.calls.map(([input]) => (typeof input === "string" ? input : input instanceof URL ? input.href : input.url)).filter((u) => u.startsWith(prefix));
}

const file = (path: string) => screen.getByRole("listitem", { name: `Artifact ${path}` });
/** The Artifacts card (the shell has its own status regions). */
const card = () => screen.getByRole("region", { name: "Artifact diff" });

describe("Artifacts view", () => {
  it("lists a milestone's changed artifacts with counts and opens the first diff (MAE-134/AC1)", async () => {
    const spy = mockFetch(artifactRoutes());
    renderApp(URL_ARTIFACTS);

    const region = await screen.findByRole("region", { name: `Unified diff of ${BLUEPRINT}` });
    // Default milestone: the plan's current one.
    expect(urls(spy, "/api/artifacts?")).toEqual([`/api/artifacts?milestone=${encodeURIComponent(CURRENT_MILESTONE)}`]);
    expect(screen.getByRole("combobox", { name: "Milestone" })).toHaveValue(CURRENT_MILESTONE);
    expect(screen.getByTestId("artifact-base")).toHaveTextContent("Changes since run 01M8TS40G1CE… (");
    expect(screen.getByTestId("artifact-base")).toHaveTextContent("· 8f14e45");
    expect(screen.getByText("4 changed · 1 unchanged")).toBeInTheDocument();

    const changed = screen.getByRole("list", { name: "Changed artifacts" });
    expect(within(changed).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual([`Artifact ${BLUEPRINT}`, `Artifact ${SPEC}`, `Artifact ${CONTRACT}`, `Artifact ${DELETED}`]);
    expect(within(file(BLUEPRINT)).getByText("new")).toBeInTheDocument();
    expect(within(file(BLUEPRINT)).getByLabelText("5 added, 0 removed")).toHaveTextContent("+5 −0");
    expect(within(file(CONTRACT)).getByText("modified")).toBeInTheDocument();
    expect(within(file(DELETED)).getByText("deleted")).toBeInTheDocument();
    expect(within(file(DELETED)).getByText("binary")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Unchanged artifacts" })).getByText("docs/template-spec.md")).toBeInTheDocument();

    // The new file: meta rows, hunk row, numbered additions; focusable for keyboard scroll.
    expect(region).toHaveAttribute("tabindex", "0");
    const rows = within(region).getAllByRole("row");
    expect(rows[0]).toHaveClass("meta-line");
    expect(rows.find((r) => r.textContent.includes("@@ -0,0 +1,5 @@"))).toHaveClass("hunk");
    const first = rows.find((r) => r.textContent.endsWith("+# Claims intake blueprint"));
    expect(first).toHaveClass("add");
    expect(first?.textContent).toBe("1+# Claims intake blueprint");
    // Only the opened file's diff was fetched.
    expect(urls(spy, "/api/artifacts/diff")).toEqual([fileDiffKey(CURRENT_MILESTONE, BLUEPRINT).slice(4)]);
  });

  it("expands a collapsed file: deletions, additions, the no-newline marker and the truncated tag", async () => {
    const spy = mockFetch(artifactRoutes());
    const user = userEvent.setup();
    renderApp(URL_ARTIFACTS);
    await screen.findByRole("region", { name: `Unified diff of ${BLUEPRINT}` });

    await user.click(within(file(CONTRACT)).getByText(CONTRACT));
    const region = await screen.findByRole("region", { name: `Unified diff of ${CONTRACT}` });
    const rows = within(region).getAllByRole("row");
    expect(rows.find((r) => r.textContent.endsWith("-POST /claims returns 200"))).toHaveClass("del");
    expect(rows.find((r) => r.textContent.endsWith("+POST /claims returns 201 with the claim id"))).toHaveClass("add");
    expect(rows.filter((r) => r.textContent.includes("\\ No newline at end of file"))).toHaveLength(2);

    await user.click(within(file(SPEC)).getByText(SPEC));
    expect(await within(file(SPEC)).findByText("truncated at 256 KiB")).toBeInTheDocument();

    // A binary file opens to a line, without asking for a diff.
    await user.click(within(file(DELETED)).getByText(DELETED));
    expect(within(file(DELETED)).getByText("Binary file: no text diff.")).toBeInTheDocument();
    expect(urls(spy, "/api/artifacts/diff").some((u) => u.includes(encodeURIComponent(DELETED)))).toBe(false);
  });

  it("shows a friendly notice, not an error, for a project outside git (MAE-134/AC2)", async () => {
    mockFetch({ ...artifactRoutes(), "GET /api/artifacts": { status: 200, body: exampleNotGit() } });
    renderApp(URL_ARTIFACTS);

    await screen.findByText(exampleNotGit().notice ?? "");
    const notice = within(card()).getByRole("status");
    expect(notice).toHaveTextContent(exampleNotGit().notice ?? "");
    expect(notice).toHaveClass("notice");
    expect(within(card()).queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Changed artifacts" })).not.toBeInTheDocument();
  });

  it("says when nothing changed, and shows a base fallback notice with the HEAD label", async () => {
    const list: ArtifactList = {
      ...exampleArtifacts(),
      notice: "Run 01EVIL recorded a git_head that is not a commit of this repository; showing changes since HEAD.",
      base: { kind: "head", ref: "0123456789abcdef0123456789abcdef01234567", run_id: null, at: null },
      files: exampleArtifacts().files.map((f) => ({ ...f, status: "unchanged", added: 0, removed: 0 })),
    };
    mockFetch({ ...artifactRoutes(), "GET /api/artifacts": { status: 200, body: list } });
    renderApp(URL_ARTIFACTS);

    expect(await screen.findByText("No changes")).toBeInTheDocument();
    expect(within(card()).getByRole("status")).toHaveTextContent("showing changes since HEAD");
    expect(screen.getByTestId("artifact-base")).toHaveTextContent("Changes since HEAD · 0123456");
  });

  it("names the refusal when the list fails (e.g. 504 git_timeout)", async () => {
    mockFetch({ ...artifactRoutes(), "GET /api/artifacts": { status: 504, body: { error: "git_timeout", detail: "git diff timed out after 10s" } } });
    renderApp(URL_ARTIFACTS);

    expect(await screen.findByRole("alert")).toHaveTextContent(`Could not load the artifacts of ${CURRENT_MILESTONE}: git_timeout`);
  });

  it("switches milestone from the picker, drops a run base and refetches", async () => {
    const spy = mockFetch(artifactRoutes());
    const user = userEvent.setup();
    renderApp(`${URL_ARTIFACTS}&milestone=${encodeURIComponent(CURRENT_MILESTONE)}&base=run%3A01M8TS40G1CEHRPX59AG998AM8`);
    await screen.findByText("4 changed · 1 unchanged");
    expect(urls(spy, "/api/artifacts?")).toEqual([`/api/artifacts?milestone=${encodeURIComponent(CURRENT_MILESTONE)}&base=run%3A01M8TS40G1CEHRPX59AG998AM8`]);

    await user.selectOptions(screen.getByRole("combobox", { name: "Milestone" }), "claims-intake/build-planning");

    await waitFor(() => {
      expect(urls(spy, "/api/artifacts?")).toContain(`/api/artifacts?milestone=${encodeURIComponent("claims-intake/build-planning")}`);
    });
    const params = new URLSearchParams(window.location.search);
    expect(params.get("milestone")).toBe("claims-intake/build-planning");
    expect(params.has("base")).toBe(false);
  });

  it("renders diff text as text, never as HTML", async () => {
    const routes = artifactRoutes();
    const diff = exampleArtifactDiff();
    const [blueprint] = diff.files;
    if (!blueprint) throw new Error("artifact-diff.json has no files");
    routes[fileDiffKey(CURRENT_MILESTONE, BLUEPRINT)] = {
      status: 200,
      body: { ...diff, files: [{ ...blueprint, diff: `${blueprint.diff ?? ""}+<img src=x onerror="alert(1)">\n` }] },
    };
    mockFetch(routes);
    const { container } = renderApp(URL_ARTIFACTS);

    const region = await screen.findByRole("region", { name: `Unified diff of ${BLUEPRINT}` });
    expect(within(region).getByText('+<img src=x onerror="alert(1)">')).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("defaults to the last milestone when every milestone is completed or skipped (critique M4)", async () => {
    const plan = structuredClone(fixtureMilestones);
    plan.summary = { ...plan.summary, current_milestone_ids: [], next_milestone_ids: [] };
    for (const e of plan.epics) for (const m of e.milestones) m.status = "completed";
    const lastEpic = plan.epics.at(-1);
    const last = lastEpic?.milestones.reduce((a, b) => (b.order > a.order ? b : a));
    const ref = `${lastEpic?.id ?? ""}/${last?.id ?? ""}`;
    const spy = mockFetch({ ...artifactRoutes(ref), "GET /api/milestones": { status: 200, body: plan } });
    renderApp(URL_ARTIFACTS);

    await screen.findByText("4 changed · 1 unchanged");
    expect(screen.getByRole("combobox", { name: "Milestone" })).toHaveValue(ref);
    expect(urls(spy, "/api/artifacts?")).toEqual([`/api/artifacts?milestone=${encodeURIComponent(ref)}`]);
    expect(screen.queryByText(/initialise the plan first/)).not.toBeInTheDocument();
  });

  it("shows a placeholder, not a milestone, when the plan has none", async () => {
    const plan = structuredClone(fixtureMilestones);
    plan.summary = { ...plan.summary, current_milestone_ids: [], next_milestone_ids: [] };
    for (const e of plan.epics) e.milestones = [];
    const spy = mockFetch({ ...artifactRoutes(), "GET /api/milestones": { status: 200, body: plan } });
    renderApp(URL_ARTIFACTS);

    expect(await within(card()).findByText("The plan has no milestones yet.")).toBeInTheDocument();
    const select = screen.getByRole("combobox", { name: "Milestone" });
    expect(select).toHaveValue("");
    expect(within(select).getByRole("option", { name: "Choose a milestone" })).toBeDisabled();
    expect(urls(spy, "/api/artifacts?")).toEqual([]);
  });

  it("lists secret-named files as not shown and never fetches their diff (critique M2)", async () => {
    const list: ArtifactList = {
      ...exampleArtifacts(),
      files: [...exampleArtifacts().files, { path: "docs/.env", status: "excluded", added: 0, removed: 0, binary: false }],
    };
    const spy = mockFetch({ ...artifactRoutes(), "GET /api/artifacts": { status: 200, body: list } });
    renderApp(URL_ARTIFACTS);

    expect(await screen.findByText("4 changed · 1 unchanged · 1 not shown")).toBeInTheDocument();
    const excluded = screen.getByRole("list", { name: "Excluded artifacts" });
    expect(within(excluded).getByText("docs/.env")).toBeInTheDocument();
    expect(within(excluded).getByText("excluded")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Changed artifacts" })).queryByText("docs/.env")).not.toBeInTheDocument();
    expect(urls(spy, "/api/artifacts/diff").some((u) => u.includes(encodeURIComponent("docs/.env")))).toBe(false);
  });
});
