import { useMutation, useMutationState, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { ApiError, apiFetch } from "./client";
import type { Todo, TodoCreateRequest, TodoList, TodoPatchRequest, TodoResult } from "./notesTypes";

/** Every todo query starts with `todos`, so one prefix invalidates them all (`todo.updated`). */
export const todoKeys = {
  all: ["todos"] as const,
  list: (showDone: boolean) => ["todos", { all: showDone }] as const,
  /** Mutation key of every write to an existing todo (PATCH, DELETE). */
  write: ["todos", "write"] as const,
};

/** The 409 code a stale `If-Match` answers (DN-e2-9). */
export const TODO_DRIFT = "drift";

/**
 * Why: DN-e2-9 — the item's `updated_at` is its version.
 * What: the `If-Match` header for `todo`. Test: ifMatch({updated_at: "t"}) → {"If-Match": '"t"'}.
 */
export function ifMatch(todo: Pick<Todo, "updated_at">): Record<string, string> {
  return { "If-Match": `"${todo.updated_at}"` };
}

/**
 * Why/What: `GET /api/todos` (open todos) or `?all=true` with done and
 * cancelled ones. Test: TodosNotes.test renders the fixture rows.
 */
export function useTodos(showDone: boolean) {
  return useQuery({
    queryKey: todoKeys.list(showDone),
    queryFn: ({ signal }) => apiFetch<TodoList>(showDone ? "/api/todos?all=true" : "/api/todos", { signal }),
  });
}

/** Where one todo sat in one cached list before an optimistic write. */
type RowSnapshot = { key: readonly unknown[]; index: number; previous: Todo }[];

/**
 * Why: an optimistic write must touch every cached list (open and all), and a
 * refusal must undo only that row: restoring whole lists would also undo a
 * write to another row that is still in flight (review of B3).
 * What: cancels in-flight todo queries, applies `change` to `todo`'s row in
 * each cached list (`null` removes it) and returns where the row was, for
 * {@link restoreRow}.
 */
async function optimistic(qc: QueryClient, todo: Todo, change: (t: Todo) => Todo | null): Promise<RowSnapshot> {
  await qc.cancelQueries({ queryKey: todoKeys.all });
  const snapshot: RowSnapshot = [];
  for (const [key, data] of qc.getQueriesData<TodoList>({ queryKey: todoKeys.all })) {
    const index = data?.todos.findIndex((t) => t.id === todo.id) ?? -1;
    if (!data || index < 0) continue;
    const previous = data.todos[index] as Todo;
    snapshot.push({ key, index, previous });
    const next = change(previous);
    const todos = [...data.todos];
    if (next) todos[index] = next;
    else todos.splice(index, 1);
    qc.setQueryData<TodoList>(key, { todos });
  }
  return snapshot;
}

/** What: puts each snapshot row back (replaced in place, or re-inserted where it was). */
function restoreRow(qc: QueryClient, snapshot: RowSnapshot | undefined): void {
  for (const { key, index, previous } of snapshot ?? []) {
    qc.setQueryData<TodoList>(key, (data) => {
      if (!data) return data;
      if (data.todos.some((t) => t.id === previous.id)) {
        return { todos: data.todos.map((t) => (t.id === previous.id ? previous : t)) };
      }
      const todos = [...data.todos];
      todos.splice(Math.min(index, todos.length), 0, previous);
      return { todos };
    });
  }
}

/**
 * Why: a refetch while another row's write is in flight would replace that
 * row's optimistic state with the server's old copy (review of B3).
 * What: invalidates the todo lists only when the settling write is the last
 * one in flight (it still counts as pending in `onSettled`).
 * Test: TodosNotes.test "a refusal rolls back only that row".
 */
function refetchWhenIdle(qc: QueryClient): Promise<void> | undefined {
  if (qc.isMutating({ mutationKey: todoKeys.write }) > 1) return undefined;
  return qc.invalidateQueries({ queryKey: todoKeys.all });
}

/**
 * Why: a row's version (`updated_at`) only changes when the server answers, so
 * a second edit of the same row before then would send a stale `If-Match` and
 * be refused (review of B3); the screen locks such rows instead.
 * What: the ids of todos with a PATCH or DELETE in flight.
 * Test: TodosNotes.test "a row is locked while its write is pending".
 */
export function usePendingTodoIds(): Set<string> {
  const ids = useMutationState({
    filters: { mutationKey: todoKeys.write, status: "pending" },
    select: (m) => (m.state.variables as { todo?: Todo } | undefined)?.todo?.id,
  });
  return new Set(ids.filter((id): id is string => typeof id === "string"));
}

/**
 * Why: a `409 drift` carries the todo as it is now; showing that at once (and
 * using its `updated_at` for the next `If-Match`) beats rolling back to the
 * stale copy until the refetch lands (review of B3).
 * What: the `todo` of a 409 `drift` body, else null.
 * Test: TodosNotes.test "a stale todo (409 drift) shows the server's current todo".
 */
export function driftTodo(err: unknown): Todo | null {
  if (!(err instanceof ApiError) || err.status !== 409 || err.code !== TODO_DRIFT) return null;
  const todo = (err.body as { todo?: unknown } | null)?.todo;
  return todo && typeof todo === "object" && typeof (todo as Todo).id === "string" ? (todo as Todo) : null;
}

/** What: puts the row back as it was, then, on a `409 drift`, as the server has it now. */
function rollBack(qc: QueryClient, err: unknown, snapshot: RowSnapshot | undefined): void {
  restoreRow(qc, snapshot);
  const current = driftTodo(err);
  if (current) replaceTodo(qc, current);
}

function replaceTodo(qc: QueryClient, todo: Todo): void {
  for (const [key, data] of qc.getQueriesData<TodoList>({ queryKey: todoKeys.all })) {
    if (data) qc.setQueryData<TodoList>(key, { todos: data.todos.map((t) => (t.id === todo.id ? todo : t)) });
  }
}

/**
 * Why/What: MAE-135 — `POST /api/todos`, then refetch the lists.
 * Test: TodosNotes.test "adds a todo" asserts the body.
 */
export function useCreateTodo() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: TodoCreateRequest) => apiFetch<TodoResult>("/api/todos", { method: "POST", json: body }),
    onSettled: () => qc.invalidateQueries({ queryKey: todoKeys.all }),
  });
}

export interface UpdateTodoVars {
  todo: Todo;
  changes: TodoPatchRequest;
}

/**
 * Why: MAE-135/AC2 — marking a todo done (or editing it) should feel instant
 * but never overwrite a change made in the REPL meanwhile.
 * What: `PATCH /api/todos/{id}` with `If-Match: "<updated_at>"`; the row
 * changes at once, the server's todo (new `updated_at`) replaces it on
 * success, a refusal restores that row only (as the `409 drift` body's
 * current todo when it carries one); lists refetch
 * after. A row with a write in flight is locked ({@link usePendingTodoIds}).
 * Test: TodosNotes.test "mark done" and "drift" cases.
 */
export function useUpdateTodo() {
  const qc = useQueryClient();
  return useMutation({
    mutationKey: todoKeys.write,
    mutationFn: ({ todo, changes }: UpdateTodoVars) =>
      apiFetch<TodoResult>(`/api/todos/${encodeURIComponent(todo.id)}`, { method: "PATCH", json: changes, headers: ifMatch(todo) }),
    onMutate: ({ todo, changes }) =>
      optimistic(qc, todo, (t) => ({
        ...t,
        ...(changes.title != null ? { title: changes.title } : {}),
        ...(changes.description != null ? { description: changes.description } : {}),
        ...(changes.status != null ? { status: changes.status } : {}),
        ...(changes.tags != null ? { tags: changes.tags } : {}),
      })),
    onSuccess: (result) => {
      replaceTodo(qc, result.todo);
    },
    onError: (err, _vars, snapshot) => {
      rollBack(qc, err, snapshot);
    },
    onSettled: () => refetchWhenIdle(qc),
  });
}

/**
 * Why/What: DN-e2-9 — `DELETE /api/todos/{id}` with `If-Match`; the row goes
 * at once and comes back (where it was; on `409 drift` as the server has it
 * now) if the server refuses.
 * Test: TodosNotes.test "deletes a todo".
 */
export function useDeleteTodo() {
  const qc = useQueryClient();
  return useMutation({
    mutationKey: todoKeys.write,
    mutationFn: ({ todo }: { todo: Todo }) =>
      apiFetch<undefined>(`/api/todos/${encodeURIComponent(todo.id)}`, { method: "DELETE", headers: ifMatch(todo) }),
    onMutate: ({ todo }) => optimistic(qc, todo, () => null),
    onError: (err, _vars, snapshot) => {
      rollBack(qc, err, snapshot);
    },
    onSettled: () => refetchWhenIdle(qc),
  });
}
