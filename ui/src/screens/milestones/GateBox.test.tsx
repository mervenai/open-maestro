import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { MilestonePlan } from "../../api/types";
import { fixtureMilestones, fixtureProject } from "../../test/fixtures";
import { mockFetch, renderApp } from "../../test/render";
import { baseRoutes } from "../../test/routesRuns";

const BOARD = "Claims intake modernisation milestones";

/** The fixture's Design Blueprint with three missing globs: one producer, two, none. */
function withProducers(): MilestonePlan {
  const plan = structuredClone(fixtureMilestones);
  const bp = plan.epics[0]?.milestones.find((m) => m.id === "design-blueprint");
  if (bp) {
    bp.artifact_check = {
      required_missing: ["docs/blueprint*.md", "docs/*contract*.md", "docs/legacy/*"],
      detected: [],
      producers: {
        "docs/blueprint*.md": ["design-001"],
        "docs/*contract*.md": ["design-001", "design-004"],
        "docs/legacy/*": [],
      },
    };
  }
  return plan;
}

async function gate(): Promise<HTMLElement> {
  const board = await screen.findByRole("list", { name: BOARD });
  const current = within(board).getByRole("listitem", { name: "Design Blueprint" });
  return within(current).getByRole("list", { name: "Missing required artifacts" });
}

describe("GateBox missing-artifact guidance (MAE-242/AC1, AC3)", () => {
  it("names the prompt producing each missing glob with a Launch link", async () => {
    mockFetch({
      "GET /api/project": { status: 200, body: fixtureProject },
      "GET /api/milestones": { status: 200, body: withProducers() },
    });
    renderApp("/milestones");

    const list = await gate();
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    const [blueprint, contract, legacy] = items as [HTMLElement, HTMLElement, HTMLElement];
    expect(blueprint).toHaveTextContent("docs/blueprint*.md");
    expect(blueprint).toHaveTextContent("Produced by design-001 · Launch");
    expect(within(blueprint).getByRole("link", { name: "Launch design-001 to produce docs/blueprint*.md" })).toHaveAttribute(
      "href",
      "/launch?milestone=claims-intake%2Fdesign-blueprint&prompt=design-001",
    );
    expect(contract).toHaveTextContent("Produced by design-001 · Launch, design-004 · Launch");
    expect(within(contract).getAllByRole("link", { name: /^Launch design-00[14] to produce/ })).toHaveLength(2);
    expect(legacy).toHaveTextContent("No playbook prompt writes this.");
    expect(within(legacy).queryByRole("link")).not.toBeInTheDocument();
  });

  it("the Launch link opens Launch with that prompt preselected (S1 H-6)", async () => {
    mockFetch({
      ...baseRoutes(),
      "GET /api/project": { status: 200, body: fixtureProject },
      "GET /api/milestones": { status: 200, body: withProducers() },
    });
    renderApp("/milestones");

    const list = await gate();
    await userEvent.click(within(list).getByRole("link", { name: "Launch design-004 to produce docs/*contract*.md" }));
    expect(await screen.findByRole("heading", { name: "Launch", level: 1 })).toBeInTheDocument();
    expect(window.location.search).toBe("?milestone=claims-intake%2Fdesign-blueprint&prompt=design-004");
    expect(await screen.findByRole("button", { name: /Selected\s+design-004/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("keeps Mark complete disabled while artifacts are missing", async () => {
    mockFetch({
      "GET /api/project": { status: 200, body: fixtureProject },
      "GET /api/milestones": { status: 200, body: withProducers() },
    });
    renderApp("/milestones");
    const list = await gate();
    const current = list.closest("section") as HTMLElement;
    expect(within(current).getByRole("button", { name: "Mark complete" })).toBeDisabled();
  });
});
