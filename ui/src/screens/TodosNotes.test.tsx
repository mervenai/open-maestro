import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { isMemoryUnavailable } from "../api/memoryQueries";
import type { MemoryStatus, Todo } from "../api/notesTypes";
import { driftTodo, ifMatch } from "../api/todoQueries";
import { invalidationsFor } from "../events";
import { mockFetch, renderApp, sentBodies, type MockRoutes } from "../test/render";
import { baseRoutes } from "../test/routesRuns";
import { DRIFT_MESSAGE } from "./TodosNotes";

const SLA: Todo = {
  id: "a1b2c3d4",
  title: "Confirm the claims intake SLA",
  description: "Needed before the blueprint review.",
  status: "pending",
  tags: ["intake"],
  created_at: "2026-12-01T09:00:00+00:00",
  updated_at: "2026-12-01T09:00:00+00:00",
  agent_id: null,
  turn: null,
};
const ERRORS: Todo = {
  ...SLA,
  id: "e5f6a7b8",
  title: "Draft the error model section",
  description: null,
  tags: [],
  status: "in_progress",
  updated_at: "2026-12-02T10:30:00.123456+00:00",
};
const MEMORY_ON: MemoryStatus = { available: true, backend: "basic-memory", project: "acme-claims", reason: null };
const MEMORY_OFF: MemoryStatus = {
  available: false,
  backend: null,
  project: null,
  reason: "Basic Memory is not installed (no `bm` on PATH). Install Basic Memory (`uv tool install basic-memory`) and restart the console.",
};

function routes(memory: MemoryStatus = MEMORY_OFF): MockRoutes {
  const r = baseRoutes();
  r["GET /api/todos"] = { status: 200, body: { todos: [SLA, ERRORS] } };
  r["GET /api/memory/status"] = { status: 200, body: memory };
  return r;
}

/** The headers sent with the first "METHOD path" call. */
function sentHeaders(spy: ReturnType<typeof mockFetch>, method: string, path: string): Record<string, string> {
  const call = spy.mock.calls.find(([input, init]) => (init?.method ?? "GET") === method && input === path);
  return (call?.[1]?.headers ?? {}) as Record<string, string>;
}

function row(title: string): HTMLElement {
  const cell = screen.getByText(title);
  const tr = cell.closest("tr");
  if (!tr) throw new Error(`no row for ${title}`);
  return tr;
}

describe("Todos & Notes", () => {
  it("is a live sidebar entry and lists the open todos", async () => {
    mockFetch(routes());
    renderApp("/todos");
    expect(await screen.findByRole("heading", { name: "Todos & Notes", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Todos & Notes" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByText("Confirm the claims intake SLA")).toBeInTheDocument();
    expect(screen.getByText("Needed before the blueprint review.")).toBeInTheDocument();
    expect(within(row("Draft the error model section")).getByRole("combobox", { name: "Status of Draft the error model section" })).toHaveValue(
      "in_progress",
    );
  });

  it("adds a todo", async () => {
    const r = routes();
    r["POST /api/todos"] = { status: 201, body: { todo: { ...SLA, id: "n1", title: "Book the review" } } };
    const spy = mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await screen.findByText("Confirm the claims intake SLA");
    await user.type(screen.getByRole("textbox", { name: "New todo" }), "  Book the review ");
    await user.click(screen.getByRole("button", { name: "Add todo" }));
    await waitFor(() => {
      expect(sentBodies(spy, "POST /api/todos")).toEqual([{ title: "Book the review" }]);
    });
    expect(await screen.findByText("Todo added · written to todos.json")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "New todo" })).toHaveValue("");
  });

  it("mark done sends If-Match and updates the row", async () => {
    const r = routes();
    const done = { ...SLA, status: "done", updated_at: "2026-12-03T08:15:42.000001+00:00" };
    r[`PATCH /api/todos/${SLA.id}`] = { status: 200, body: { todo: done } };
    const spy = mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await screen.findByText("Confirm the claims intake SLA");
    // The server's next GET would drop the done todo from the open list; keep it to see the row.
    r["GET /api/todos"] = { status: 200, body: { todos: [done, ERRORS] } };
    await user.click(screen.getByRole("checkbox", { name: "Done: Confirm the claims intake SLA" }));
    expect(screen.getByRole("checkbox", { name: "Done: Confirm the claims intake SLA" })).toBeChecked(); // optimistic
    await waitFor(() => {
      expect(sentBodies(spy, `PATCH /api/todos/${SLA.id}`)).toEqual([{ status: "done" }]);
    });
    expect(sentHeaders(spy, "PATCH", `/api/todos/${SLA.id}`)["If-Match"]).toBe('"2026-12-01T09:00:00+00:00"');
    expect(await screen.findByText("Marked done · written to todos.json")).toBeInTheDocument();
    expect(within(row("Confirm the claims intake SLA")).getByRole("combobox")).toHaveValue("done");
  });

  it("a stale todo (409 drift) shows the server's current todo and says why", async () => {
    const r = routes();
    const current = { ...ERRORS, status: "blocked", updated_at: "2026-12-03T07:00:00+00:00" };
    r[`PATCH /api/todos/${ERRORS.id}`] = {
      status: 409,
      body: { error: "drift", detail: "This todo changed since it was loaded.", todo: current },
    };
    const spy = mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await screen.findByText("Draft the error model section");
    // Hold the refetch: until it lands, what the row shows comes from the 409 body alone.
    const serve = spy.getMockImplementation();
    if (!serve) throw new Error("mockFetch has no implementation");
    let release: (res: Response) => void = () => undefined;
    spy.mockImplementation((input, init) =>
      (init?.method ?? "GET") === "GET" && typeof input === "string" && input.startsWith("/api/todos")
        ? new Promise<Response>((resolve) => (release = resolve))
        : serve(input, init),
    );
    await user.selectOptions(screen.getByRole("combobox", { name: "Status of Draft the error model section" }), "done");
    const status = screen.getByRole("combobox", { name: "Status of Draft the error model section" });
    await waitFor(() => {
      expect(sentBodies(spy, "GET /api/todos")).toHaveLength(2); // the refetch after the 409 is in flight
    });
    expect(status).toHaveValue("blocked"); // the server's current todo, not the stale in_progress
    release(new Response(JSON.stringify({ todos: [SLA, current] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    expect(await screen.findByText(DRIFT_MESSAGE)).toBeInTheDocument();
    expect(status).toHaveValue("blocked");
  });

  it("a 409 drift without a todo in the body rolls the row back", () => {
    expect(driftTodo(new ApiError(409, { error: "drift", detail: "changed" }))).toBeNull();
    expect(driftTodo(new ApiError(409, { error: "todos_unreadable", detail: "x", todo: ERRORS } as never))).toBeNull();
    expect(driftTodo(new ApiError(409, { error: "drift", detail: "x", todo: ERRORS } as never))).toEqual(ERRORS);
  });

  it("edits a title and deletes a todo, each with If-Match", async () => {
    const r = routes();
    r[`PATCH /api/todos/${SLA.id}`] = { status: 200, body: { todo: { ...SLA, title: "Confirm the SLA", updated_at: "2026-12-03T09:00:00+00:00" } } };
    r[`DELETE /api/todos/${ERRORS.id}`] = { status: 204 };
    const spy = mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await screen.findByText("Confirm the claims intake SLA");

    await user.click(screen.getByRole("button", { name: "Edit Confirm the claims intake SLA" }));
    const input = screen.getByRole("textbox", { name: "Title of Confirm the claims intake SLA" });
    await user.clear(input);
    await user.type(input, "Confirm the SLA{Enter}");
    await waitFor(() => {
      expect(sentBodies(spy, `PATCH /api/todos/${SLA.id}`)).toEqual([{ title: "Confirm the SLA" }]);
    });

    r["GET /api/todos"] = { status: 200, body: { todos: [SLA] } };
    await user.click(screen.getByRole("button", { name: "Delete Draft the error model section" }));
    await waitFor(() => {
      expect(screen.queryByText("Draft the error model section")).not.toBeInTheDocument();
    });
    expect(sentHeaders(spy, "DELETE", `/api/todos/${ERRORS.id}`)).toMatchObject(ifMatch(ERRORS));
    expect(await screen.findByText("Todo deleted · written to todos.json")).toBeInTheDocument();
  });

  it("a row is locked while its write is pending, and a refusal rolls back only that row", async () => {
    const r = routes();
    r[`PATCH /api/todos/${ERRORS.id}`] = { status: 409, body: { error: "drift", detail: "changed" } };
    const spy = mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await screen.findByText("Confirm the claims intake SLA");

    // The SLA write hangs: its row is optimistic and locked until the server answers.
    let release: (res: Response) => void = () => undefined;
    spy.mockImplementationOnce(() => new Promise<Response>((resolve) => (release = resolve)));
    await user.click(screen.getByRole("checkbox", { name: "Done: Confirm the claims intake SLA" }));
    const slaDone = screen.getByRole("checkbox", { name: "Done: Confirm the claims intake SLA" });
    expect(slaDone).toBeChecked();
    expect(slaDone).toBeDisabled();
    expect(screen.getByRole("combobox", { name: "Status of Confirm the claims intake SLA" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Delete Confirm the claims intake SLA" })).toBeDisabled();

    // Another row's write is refused meanwhile: it rolls back, the SLA row keeps its optimistic state.
    await user.selectOptions(screen.getByRole("combobox", { name: "Status of Draft the error model section" }), "done");
    expect(await screen.findByText(DRIFT_MESSAGE)).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Status of Draft the error model section" })).toHaveValue("in_progress");
    expect(screen.getByRole("checkbox", { name: "Done: Confirm the claims intake SLA" })).toBeChecked();

    const done = { ...SLA, status: "done", updated_at: "2026-12-03T08:15:42.000001+00:00" };
    r["GET /api/todos"] = { status: 200, body: { todos: [done, ERRORS] } };
    release(new Response(JSON.stringify({ todo: done }), { status: 200, headers: { "Content-Type": "application/json" } }));
    await waitFor(() => {
      expect(screen.getByRole("checkbox", { name: "Done: Confirm the claims intake SLA" })).toBeEnabled();
    });
    expect(screen.getByRole("checkbox", { name: "Done: Confirm the claims intake SLA" })).toBeChecked();
  });

  it("an open title edit cannot be saved while the row's other write is pending", async () => {
    const spy = mockFetch(routes());
    const user = userEvent.setup();
    renderApp("/todos");
    await screen.findByText("Confirm the claims intake SLA");
    await user.click(screen.getByRole("button", { name: "Edit Confirm the claims intake SLA" }));
    spy.mockImplementationOnce(() => new Promise<Response>(() => undefined)); // the status PATCH hangs
    await user.selectOptions(screen.getByRole("combobox", { name: "Status of Confirm the claims intake SLA" }), "blocked");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("Show done asks for every todo", async () => {
    const spy = mockFetch(routes());
    const user = userEvent.setup();
    renderApp("/todos");
    await screen.findByText("Confirm the claims intake SLA");
    await user.click(screen.getByRole("checkbox", { name: "Show done" }));
    await waitFor(() => {
      expect(spy.mock.calls.some(([input]) => input === "/api/todos?all=true")).toBe(true);
    });
  });

  it("memory absent: a calm notice with the install hint, and no search request", async () => {
    const spy = mockFetch(routes(MEMORY_OFF));
    renderApp("/todos");
    const notice = await screen.findByRole("note", { name: "Memory not available" });
    expect(notice).toHaveTextContent("uv tool install basic-memory");
    expect(screen.queryByRole("search")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remember" })).not.toBeInTheDocument();
    expect(spy.mock.calls.some(([input]) => typeof input === "string" && input.startsWith("/api/memory/search"))).toBe(false);
  });

  it("searches notes and shows title, snippet and permalink", async () => {
    const r = routes(MEMORY_ON);
    r["GET /api/memory/search"] = {
      status: 200,
      body: {
        results: [
          { title: "decision-claims-intake-uses-postgres", permalink: "acme-claims/memory/decision-claims-intake-uses-postgres", snippet: "Decision: claims intake uses Postgres." },
        ],
      },
    };
    const spy = mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await user.type(await screen.findByRole("textbox", { name: "Search notes" }), "postgres{Enter}");
    const results = await screen.findByRole("list", { name: "Search results" });
    expect(within(results).getByText("decision-claims-intake-uses-postgres")).toBeInTheDocument();
    expect(within(results).getByText("Decision: claims intake uses Postgres.")).toBeInTheDocument();
    expect(within(results).getByText("acme-claims/memory/decision-claims-intake-uses-postgres")).toBeInTheDocument();
    expect(spy.mock.calls.some(([input]) => input === "/api/memory/search?q=postgres&limit=10")).toBe(true);
    expect(screen.getByText("acme-claims")).toBeInTheDocument(); // the bm project
  });

  it("remember posts the note and shows the saved path", async () => {
    const r = routes(MEMORY_ON);
    r["POST /api/memory/notes"] = {
      status: 201,
      body: { title: "use-postgres", permalink: "acme-claims/memory/use-postgres", path: "memory/use-postgres.md", duplicate: false },
    };
    const spy = mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await user.type(await screen.findByLabelText("Remember"), "Use Postgres");
    await user.selectOptions(screen.getByLabelText("Type"), "decision");
    await user.click(screen.getByRole("button", { name: "Remember" }));
    await waitFor(() => {
      expect(sentBodies(spy, "POST /api/memory/notes")).toEqual([{ content: "Use Postgres", note_type: "decision" }]);
    });
    const saved = await screen.findByText("Saved to");
    expect(saved).toHaveTextContent("Saved to memory/use-postgres.md");
    expect(screen.getByLabelText("Remember")).toHaveValue("");
  });

  it("a secret in the note is refused inline; a 503 turns the panel into the notice", async () => {
    const r = routes(MEMORY_ON);
    r["POST /api/memory/notes"] = { status: 422, body: { error: "secret_detected", detail: "The note looks like it holds a secret." } };
    mockFetch(r);
    const user = userEvent.setup();
    renderApp("/todos");
    await user.type(await screen.findByLabelText("Remember"), "key sk-xxx");
    await user.click(screen.getByRole("button", { name: "Remember" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The note looks like it holds a secret.");

    r["POST /api/memory/notes"] = { status: 503, body: { error: "memory_unavailable", detail: "bm went away" } };
    r["GET /api/memory/status"] = { status: 200, body: MEMORY_OFF };
    await user.click(screen.getByRole("button", { name: "Remember" }));
    expect(await screen.findByRole("note", { name: "Memory not available" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Todos & Notes", level: 1 })).toBeInTheDocument(); // no error boundary
  });
});

describe("todo and memory hooks", () => {
  it("ifMatch quotes updated_at", () => {
    expect(ifMatch({ updated_at: "t" })).toEqual({ "If-Match": '"t"' });
  });

  it("isMemoryUnavailable reads 503 memory_unavailable only", () => {
    expect(isMemoryUnavailable(new ApiError(503, { error: "memory_unavailable", detail: "x" }))).toBe(true);
    expect(isMemoryUnavailable(new ApiError(504, { error: "memory_timeout", detail: "x" }))).toBe(false);
    expect(isMemoryUnavailable(new Error("x"))).toBe(false);
  });

  it("todo.updated invalidates the todo lists", () => {
    expect(invalidationsFor("todo.updated")).toEqual([["todos"]]);
  });
});
