import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { apiFetch } from "./client";
import type { Todo, TodoCreateRequest, TodoList, TodoPatchRequest, TodoResult } from "./notesTypes";

/** Every todo query starts with `todos`, so one prefix invalidates them all (`todo.updated`). */
export const todoKeys = {
  all: ["todos"] as const,
  list: (showDone: boolean) => ["todos", { all: showDone }] as const,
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

type Snapshot = [readonly unknown[], TodoList | undefined][];

/**
 * Why: an optimistic write must touch every cached list (open and all) and be
 * undone exactly if the server refuses it.
 * What: cancels in-flight todo queries, applies `change` to each cached list
 * and returns the previous lists for {@link restore}.
 */
async function optimistic(qc: QueryClient, change: (todos: Todo[]) => Todo[]): Promise<Snapshot> {
  await qc.cancelQueries({ queryKey: todoKeys.all });
  const previous = qc.getQueriesData<TodoList>({ queryKey: todoKeys.all });
  for (const [key, data] of previous) {
    if (data) qc.setQueryData<TodoList>(key, { todos: change(data.todos) });
  }
  return previous;
}

function restore(qc: QueryClient, snapshot: Snapshot | undefined): void {
  for (const [key, data] of snapshot ?? []) qc.setQueryData(key, data);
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
 * success, a refusal (`409 drift`...) restores the row; lists refetch after.
 * Test: TodosNotes.test "mark done" and "drift" cases.
 */
export function useUpdateTodo() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ todo, changes }: UpdateTodoVars) =>
      apiFetch<TodoResult>(`/api/todos/${encodeURIComponent(todo.id)}`, { method: "PATCH", json: changes, headers: ifMatch(todo) }),
    onMutate: ({ todo, changes }) =>
      optimistic(qc, (todos) =>
        todos.map((t) =>
          t.id === todo.id
            ? {
                ...t,
                ...(changes.title != null ? { title: changes.title } : {}),
                ...(changes.description != null ? { description: changes.description } : {}),
                ...(changes.status != null ? { status: changes.status } : {}),
                ...(changes.tags != null ? { tags: changes.tags } : {}),
              }
            : t,
        ),
      ),
    onSuccess: (result) => {
      replaceTodo(qc, result.todo);
    },
    onError: (_err, _vars, snapshot) => {
      restore(qc, snapshot);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: todoKeys.all }),
  });
}

/**
 * Why/What: DN-e2-9 — `DELETE /api/todos/{id}` with `If-Match`; the row goes
 * at once and comes back if the server refuses.
 * Test: TodosNotes.test "deletes a todo".
 */
export function useDeleteTodo() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (todo: Todo) =>
      apiFetch<undefined>(`/api/todos/${encodeURIComponent(todo.id)}`, { method: "DELETE", headers: ifMatch(todo) }),
    onMutate: (todo) => optimistic(qc, (todos) => todos.filter((t) => t.id !== todo.id)),
    onError: (_err, _todo, snapshot) => {
      restore(qc, snapshot);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: todoKeys.all }),
  });
}
