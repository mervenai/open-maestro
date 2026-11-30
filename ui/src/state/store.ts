import { create } from "zustand";

/** Placeholder for the run the server reports via `run.started` (Slice B). */
export interface ActiveRun {
  runId: string;
  promptId: string | null;
  startedAt: string;
}

export type StreamStatus = "idle" | "connecting" | "open" | "unavailable";

export interface ConsoleState {
  sessionExpired: boolean;
  activeRun: ActiveRun | null;
  pendingInteractions: number;
  streamStatus: StreamStatus;
  expireSession: () => void;
  setActiveRun: (run: ActiveRun | null) => void;
  setPendingInteractions: (count: number) => void;
  setStreamStatus: (status: StreamStatus) => void;
}

const initial = {
  sessionExpired: false,
  activeRun: null,
  pendingInteractions: 0,
  streamStatus: "idle" as StreamStatus,
};

/**
 * Why: the EventSource handler and the 401 handler live outside React and
 * must update UI state; Zustand's `getState()` makes that a plain call (DN-5).
 * What: the live slice (active run, pending interactions, stream status) plus
 * the session-expired flag that swaps the whole app for the relaunch screen.
 * Test: `useConsoleStore.getState().expireSession()` then render `<App>` and
 * assert the session-expired heading; `resetConsoleStore()` between tests.
 */
export const useConsoleStore = create<ConsoleState>()((set) => ({
  ...initial,
  expireSession: () => {
    set({ sessionExpired: true });
  },
  setActiveRun: (activeRun) => {
    set({ activeRun });
  },
  setPendingInteractions: (pendingInteractions) => {
    set({ pendingInteractions: Math.max(0, pendingInteractions) });
  },
  setStreamStatus: (streamStatus) => {
    set({ streamStatus });
  },
}));

/** Why/What: restores initial state for test isolation. Test: used in setup.ts. */
export function resetConsoleStore(): void {
  useConsoleStore.setState(initial);
}
