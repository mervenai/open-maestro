import { useState, type SubmitEvent } from "react";
import { ApiError, errorDetail } from "../api/client";
import { TODO_STATUS_LABELS, TODO_STATUSES, type Todo, type TodoStatus } from "../api/notesTypes";
import { TODO_DRIFT, useCreateTodo, useDeleteTodo, usePendingTodoIds, useTodos, useUpdateTodo } from "../api/todoQueries";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { DataTable, type Column } from "../ds/DataTable";
import { PageHeader } from "../ds/PageHeader";
import { ToastHost } from "../ds/Toast";
import { showToast } from "../ds/toastStore";
import { NotesPanel } from "./todos/NotesPanel";

export const DRIFT_MESSAGE = "This todo changed in the REPL or another tab, so nothing was written. The list has been reloaded.";
const WRITTEN = "written to todos.json";

/**
 * Why: every todo write fails the same ways; a stale `If-Match` (409 drift)
 * must say so plainly (the optimistic row is already rolled back and the list
 * refetches), and a 401 belongs to the session screen.
 * What: toasts the drift message or the server's detail.
 * Test: TodosNotes.test "drift" case reads the toast.
 */
function onTodoError(err: unknown): void {
  if (err instanceof ApiError && err.status === 401) return;
  showToast(err instanceof ApiError && err.code === TODO_DRIFT ? DRIFT_MESSAGE : errorDetail(err));
}

function AddTodo() {
  const create = useCreateTodo();
  const [title, setTitle] = useState("");

  function submit(e: SubmitEvent<HTMLFormElement>) {
    e.preventDefault();
    const text = title.trim();
    if (!text) return;
    create.mutate(
      { title: text },
      {
        onSuccess: () => {
          setTitle("");
          showToast(`Todo added · ${WRITTEN}`);
        },
        onError: onTodoError,
      },
    );
  }

  return (
    <form className="row" aria-label="Add a todo" onSubmit={submit}>
      <input
        type="text"
        aria-label="New todo"
        placeholder="New todo"
        value={title}
        maxLength={500}
        style={{ flex: 1, width: "auto" }}
        onChange={(e) => {
          setTitle(e.target.value);
        }}
      />
      <Button type="submit" size="sm" variant="primary" disabled={create.isPending || !title.trim()}>
        Add todo
      </Button>
    </form>
  );
}

function TitleCell({ todo, editing, locked, onDone }: { todo: Todo; editing: boolean; locked: boolean; onDone: () => void }) {
  const update = useUpdateTodo();
  const [draft, setDraft] = useState(todo.title);
  if (!editing) {
    return (
      <div>
        <span style={todo.status === "done" || todo.status === "cancelled" ? { textDecoration: "line-through" } : undefined}>{todo.title}</span>
        {todo.description && <div className="small muted">{todo.description}</div>}
        {todo.tags.length > 0 && (
          <div className="row" style={{ marginTop: 2 }}>
            {todo.tags.map((t) => (
              <CodeChip key={t}>{t}</CodeChip>
            ))}
          </div>
        )}
      </div>
    );
  }
  return (
    <form
      className="row"
      aria-label={`Edit ${todo.title}`}
      onSubmit={(e) => {
        e.preventDefault();
        const text = draft.trim();
        if (locked) return; // the row's version is not known until its pending write answers
        if (!text || text === todo.title) {
          onDone();
          return;
        }
        update.mutate(
          { todo, changes: { title: text } },
          {
            onSuccess: () => {
              showToast(`Todo renamed · ${WRITTEN}`);
            },
            onError: onTodoError,
          },
        );
        onDone();
      }}
    >
      <input
        type="text"
        aria-label={`Title of ${todo.title}`}
        value={draft}
        maxLength={500}
        autoFocus
        style={{ flex: 1, width: "auto" }}
        onChange={(e) => {
          setDraft(e.target.value);
        }}
      />
      <Button type="submit" size="sm" variant="primary" disabled={locked || !draft.trim()}>
        Save
      </Button>
      <Button size="sm" variant="ghost" onClick={onDone}>
        Cancel
      </Button>
    </form>
  );
}

/**
 * Why: MAE-135 — todo housekeeping beside the milestones (design §6 "Todos &
 * Notes"), on the same `todos.json` as the REPL's `/todo`.
 * What: add form, "Show done" toggle, and a table with a done checkbox, the
 * title (inline edit), a status select and Delete. Writes are optimistic and
 * carry `If-Match: "<updated_at>"`; a 409 drift rolls the row back and toasts.
 * A row is locked while its own write is in flight (its version is not known
 * until the server answers).
 * Test: TodosNotes.test todo cases.
 */
function TodosPanel() {
  const [showDone, setShowDone] = useState(false);
  const todos = useTodos(showDone);
  const update = useUpdateTodo();
  const remove = useDeleteTodo();
  const pending = usePendingTodoIds();
  const [editing, setEditing] = useState<string | null>(null);

  function setStatus(todo: Todo, status: TodoStatus) {
    if (status === todo.status) return;
    update.mutate(
      { todo, changes: { status } },
      {
        onSuccess: () => {
          showToast(`Marked ${TODO_STATUS_LABELS[status].toLowerCase()} · ${WRITTEN}`);
        },
        onError: onTodoError,
      },
    );
  }

  const columns: Column<Todo>[] = [
    {
      key: "done",
      header: "Done",
      cell: (t) => (
        <input
          type="checkbox"
          aria-label={`Done: ${t.title}`}
          checked={t.status === "done"}
          disabled={pending.has(t.id)}
          onChange={(e) => {
            setStatus(t, e.target.checked ? "done" : "pending");
          }}
        />
      ),
    },
    {
      key: "title",
      header: "Todo",
      cell: (t) => (
        <TitleCell
          todo={t}
          editing={editing === t.id}
          locked={pending.has(t.id)}
          onDone={() => {
            setEditing(null);
          }}
        />
      ),
    },
    {
      key: "status",
      header: "Status",
      cell: (t) => (
        <select
          aria-label={`Status of ${t.title}`}
          value={t.status}
          disabled={pending.has(t.id)}
          style={{ width: "auto" }}
          onChange={(e) => {
            setStatus(t, e.target.value as TodoStatus);
          }}
        >
          {TODO_STATUSES.map((s) => (
            <option key={s} value={s}>
              {TODO_STATUS_LABELS[s]}
            </option>
          ))}
        </select>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      cell: (t) => (
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Edit ${t.title}`}
            disabled={pending.has(t.id)}
            onClick={() => {
              setEditing(t.id);
            }}
          >
            Edit
          </Button>
          <Button
            size="sm"
            variant="danger"
            aria-label={`Delete ${t.title}`}
            disabled={pending.has(t.id)}
            onClick={() => {
              remove.mutate({ todo: t }, {
                onSuccess: () => {
                  showToast(`Todo deleted · ${WRITTEN}`);
                },
                onError: onTodoError,
              });
            }}
          >
            Delete
          </Button>
        </div>
      ),
    },
  ];

  let body;
  if (todos.isPending) body = <p className="muted small">Loading todos…</p>;
  else if (todos.error) body = <p className="notice notice--warn small">Todos could not be loaded: {errorDetail(todos.error)}</p>;
  else
    body = (
      <DataTable
        caption="Project todos"
        columns={columns}
        rows={todos.data.todos}
        rowKey={(t) => t.id}
        empty={showDone ? "No todos yet." : "No open todos."}
      />
    );

  return (
    <section className="card stack" aria-labelledby="todos-title">
      <div className="card-title" style={{ marginBottom: 0 }}>
        <h2 id="todos-title">Todos</h2>
        <CodeChip>.open-maestro/todos.json</CodeChip>
        <span className="spacer" />
        <label className="check">
          <input
            type="checkbox"
            checked={showDone}
            onChange={(e) => {
              setShowDone(e.target.checked);
            }}
          />
          Show done
        </label>
      </div>
      <AddTodo />
      {body}
    </section>
  );
}

/**
 * Why: design §6 "Todos & Notes (Ph2)", MAE-135 — project housekeeping (todos
 * and Basic Memory notes) beside the milestones.
 * What: route `/todos`: the todos panel and the notes panel side by side
 * (stacked on narrow screens), with the toast host for write confirmations.
 * Test: `TodosNotes.test.tsx`; e2e `todos-notes.spec.ts` adds a todo on the demo.
 */
export function TodosNotes() {
  return (
    <>
      <PageHeader title="Todos & Notes" sub="Project todos (shared with the REPL's /todo) and Basic Memory notes." />
      <div className="grid-2">
        <TodosPanel />
        <NotesPanel />
      </div>
      <ToastHost />
    </>
  );
}
