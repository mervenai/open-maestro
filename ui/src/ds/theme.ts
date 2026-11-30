export type Theme = "light" | "dark";

const STORAGE_KEY = "maestro-console-theme";

/**
 * Why: the operator's explicit theme choice should survive reloads; with no
 * choice the page follows `prefers-color-scheme` (tokens.css handles that).
 * What: reads a stored "light"/"dark" (storage may throw in private modes).
 * Test: store "dark" → "dark"; store junk → null; throwing storage → null.
 */
export function readStoredTheme(): Theme | null {
  try {
    const v = window.localStorage.getItem(STORAGE_KEY);
    return v === "light" || v === "dark" ? v : null;
  } catch {
    return null;
  }
}

/** Why/What: the theme currently in effect (explicit attribute, else system). Test: ThemeToggle test. */
export function effectiveTheme(): Theme {
  const attr = document.documentElement.getAttribute("data-theme");
  if (attr === "light" || attr === "dark") return attr;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/**
 * Why/What: stamps `data-theme` on <html> (tokens.css keys off it) and
 * persists the choice best-effort.
 * Test: applyTheme("dark") → documentElement data-theme="dark".
 */
export function applyTheme(theme: Theme, persist = true): void {
  document.documentElement.setAttribute("data-theme", theme);
  if (!persist) return;
  try {
    window.localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    /* storage unavailable: the choice lasts for this page only */
  }
}
