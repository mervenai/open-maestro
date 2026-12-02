/**
 * API types for Todos & Notes (e2 B3, MAE-135; DN-e2-8, DN-e2-9).
 *
 * Why: the screen's types come from the committed contract (`schema.d.ts`),
 * like `types.ts`, kept in their own module so the slice stays additive.
 * What: aliases into `components["schemas"]`, the runtime list of todo
 * statuses (with a drift guard against the server's enum) and the note types
 * the "Remember" form offers.
 * Test: `npm run typecheck` (the guards) and `contract.test.ts` (the examples).
 */
import type { components } from "./schema";
import type { Assert, Equal } from "./types";

type Schemas = components["schemas"];

export const TODO_STATUSES = ["pending", "in_progress", "done", "blocked", "cancelled"] as const;
export type TodoStatus = (typeof TODO_STATUSES)[number];
/** Fails to compile if the server's `TodoStatus` enum and this list diverge. */
export type TodoStatusMatchesServer = Assert<Equal<TodoStatus, Schemas["TodoStatus"]>>;

/** What a todo's status reads as in the table. */
export const TODO_STATUS_LABELS: Record<TodoStatus, string> = {
  pending: "Pending",
  in_progress: "In progress",
  done: "Done",
  blocked: "Blocked",
  cancelled: "Cancelled",
};

export type Todo = Schemas["Todo"];
export type TodoList = Schemas["TodoList"];
export type TodoResult = Schemas["TodoResult"];
export type TodoCreateRequest = Schemas["TodoCreate"];
export type TodoPatchRequest = Omit<Schemas["TodoPatch"], "status"> & { status?: TodoStatus | null };

export const MEMORY_NOTE_TYPES = ["note", "decision", "gotcha", "milestone"] as const;
export type MemoryNoteType = (typeof MEMORY_NOTE_TYPES)[number];
/** Fails to compile if the server's `note_type` values and this list diverge. */
export type MemoryNoteTypeMatchesServer = Assert<Equal<MemoryNoteType, NonNullable<Schemas["MemoryNoteCreate"]["note_type"]>>>;

export type MemoryStatus = Schemas["MemoryStatus"];
export type MemorySearchResult = Schemas["MemorySearchResult"];
export type MemorySearchResults = Schemas["MemorySearchResults"];
export type MemoryNoteCreateRequest = Schemas["MemoryNoteCreate"];
export type MemoryNote = Schemas["MemoryNote"];
