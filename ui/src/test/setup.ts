import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { clearSessionSecret } from "../api/client";
import { resetConsoleStore } from "../state/store";

// e2.1 S4 (MAE-273, X-5): every Vitest run renders times in a non-UTC zone
// (UTC+13 in the fixtures' November), so a UTC string shown as is fails.
process.env.TZ = "Pacific/Auckland";

// jsdom lacks matchMedia, EventSource and scrollTo; real browsers have all three.
// Default to "light system theme" and "no EventSource" (useEventStream no-ops).
beforeEach(() => {
  vi.stubGlobal("scrollTo", vi.fn());
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  resetConsoleStore();
  window.history.replaceState(null, "", "/");
  document.documentElement.removeAttribute("data-theme");
  window.localStorage.clear();
  window.sessionStorage.clear();
  clearSessionSecret();
});
