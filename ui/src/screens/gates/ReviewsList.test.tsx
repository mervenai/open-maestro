import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp, mockFetch } from "../../test/render";
import { exampleReviews, reviewRoutes } from "../../test/routesReviews";

/**
 * Reviews view of Gates & Review (e2 B1.5, MAE-133). Mocks come from
 * `test/routesReviews.ts`, which reads the shared example
 * `tests/fixtures/api/reviews.json` (the backend contract test validates the
 * same bytes); scenarios override values, never shapes.
 */

const URL_REVIEWS = "/gates?view=reviews";
const table = () => screen.findByRole("table", { name: "Persona reviews" });
const rowOf = async (text: string) => {
  const cell = within(await table()).getByText(text);
  const row = cell.closest("tr");
  if (!row) throw new Error(`no row for ${text}`);
  return row;
};

describe("Reviews view", () => {
  it("lists every stored review with persona chips, gate state, current/stale and the run link", async () => {
    mockFetch(reviewRoutes());
    renderApp(URL_REVIEWS);

    expect(screen.getByRole("button", { name: "Reviews" })).toHaveAttribute("aria-pressed", "true");
    const rows = within(await table()).getAllByRole("row");
    expect(rows).toHaveLength(1 + exampleReviews().reviews.length);

    const blueprint = await rowOf("docs/blueprint-claims-intake.md");
    expect(within(blueprint).getByText("current")).toBeInTheDocument();
    expect(blueprint).toHaveClass("is-current");
    expect(within(blueprint).getByText("b66aac51b92a6895")).toBeInTheDocument();
    expect(within(blueprint).getByText("deep-review")).toBeInTheDocument();
    expect(within(blueprint).getByText("Gate passed")).toBeInTheDocument();
    const personas = within(blueprint).getByRole("list", { name: "Personas" });
    expect(within(personas).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["blind-reader pass", "fidelity pass", "quote-context skipped"]);
    expect(within(blueprint).getByRole("link", { name: /^Run 01JE1A9R/ })).toHaveAttribute("href", "/runs/01JE1A9R6K2TX5HB8N3VD0QZ7K");

    const carried = await rowOf("docs/template-spec.md");
    expect(within(carried).getAllByText(/carried/)).toHaveLength(3);
    expect(within(carried).queryByRole("link", { name: /^Run / })).toBeNull();

    const stale = await rowOf("docs/spec-claims-intake.md");
    expect(within(stale).getByText("stale")).toBeInTheDocument();
    expect(within(stale).getByText("Gate not passed")).toBeInTheDocument();
    expect(within(stale).getByText("fidelity missing")).toBeInTheDocument();
    expect(stale).not.toHaveClass("is-current");

    // A review whose doc is gone: the id, no link to the gates view.
    const orphan = await rowOf("claims-notes-0f3a5c7e9b1d2468");
    expect(within(orphan).getByText("doc not found")).toBeInTheDocument();
    expect(within(orphan).queryByRole("link", { name: /claims-notes/ })).toBeNull();
  });

  it("opens the doc's gates from a row (row click → /gates?doc=)", async () => {
    const user = userEvent.setup();
    mockFetch(reviewRoutes());
    renderApp(URL_REVIEWS);

    const stale = await rowOf("docs/spec-claims-intake.md");
    await user.click(within(stale).getByRole("link", { name: "docs/spec-claims-intake.md" }));

    await waitFor(() => {
      expect(window.location.search).toBe(`?doc=${encodeURIComponent("docs/spec-claims-intake.md")}`);
    });
    expect(await screen.findByRole("heading", { name: "Review gate" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Gates & review" })).toHaveAttribute("aria-pressed", "true");
  });

  it("shows the empty state with the review command when nothing was reviewed", async () => {
    mockFetch(reviewRoutes({ reviews: [] }));
    renderApp(URL_REVIEWS);

    expect(await screen.findByText("No persona reviews yet")).toBeInTheDocument();
    expect(screen.getByText("maestro --review <doc>")).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Persona reviews" })).toBeNull();
  });

  it("says why when the list fails to load", async () => {
    mockFetch({ ...reviewRoutes(), "GET /api/reviews": { status: 404, body: { error: "not_initialized", detail: "Initialise the project first." } } });
    renderApp(URL_REVIEWS);

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not list the reviews: not_initialized");
  });
});
