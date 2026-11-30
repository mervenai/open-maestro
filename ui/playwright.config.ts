// Playwright e2e for the Operator Console (MAE-131, design §12, build plan C3/DN-9).
// `npm run e2e` expects the SPA already built (`npm run build`) and a Python env
// with the `[ui]` extra (`uv sync --all-extras`); global-setup.ts starts
// `maestro --ui --demo --no-browser --ui-port 0` and tears it down with SIGINT.
import { defineConfig, devices } from "@playwright/test";

const CI = Boolean(process.env.CI);

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./e2e/test-results",
  globalSetup: "./e2e/global-setup.ts",
  globalTeardown: "./e2e/global-teardown.ts",
  // One console per process and one run lock per project: keep tests ordered.
  fullyParallel: false,
  workers: 1,
  forbidOnly: CI,
  retries: CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  // @slow runs the scripted demo at real speed; opt in with E2E_SLOW=1.
  grepInvert: process.env.E2E_SLOW === "1" ? undefined : /@slow/,
  reporter: CI
    ? [["list"], ["html", { open: "never", outputFolder: "playwright-report" }], ["github"]]
    : [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 1280, height: 900 },
    actionTimeout: 15_000,
    trace: "on-first-retry",
    screenshot: "only-on-failure",
    video: "off",
  },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
});
