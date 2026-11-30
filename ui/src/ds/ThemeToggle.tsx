import { useState } from "react";
import { Button } from "./Button";
import { applyTheme, effectiveTheme, type Theme } from "./theme";

/**
 * Why: the preview's header "Theme" button flips light/dark over whatever is
 * in effect (system preference included).
 * What: toggles `data-theme` on <html> and persists it. The accessible name
 * starts with the visible label and states the action ("Theme, switch to dark").
 * Test: click → data-theme flips and the name's target theme follows.
 */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(() => effectiveTheme());
  const next: Theme = theme === "dark" ? "light" : "dark";
  return (
    <Button
      variant="ghost"
      size="sm"
      title={`Switch to ${next} theme`}
      onClick={() => {
        applyTheme(next);
        setTheme(next);
      }}
    >
      Theme<span className="visually-hidden">, switch to {next}</span>
    </Button>
  );
}
