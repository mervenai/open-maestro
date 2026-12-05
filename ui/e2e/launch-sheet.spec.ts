/**
 * Launch & chain truth (e2.1 S1; MAE-199, MAE-201, MAE-198, MAE-214, H-6).
 *
 * Why: in the 2026-12-03 rehearsal the confirm sheet said "Chain off: one
 * agent" and Run detail then showed a research → data-engineer hand-off; Ask's
 * chain/swarm toggles stayed live on a scripted console that ignores them.
 * What: on the shared demo console, `/launch?prompt=design-001` opens the sheet
 * preselected; it previews the hand-off with both agents on the scripted
 * runtime, says why chain is off and rates the console default's cost; Ask's
 * chain and swarm toggles are disabled with the reason as helper text each
 * input names (`aria-describedby`). Read-only:
 * nothing is launched.
 * Test: `npm run e2e -- launch-sheet`.
 */
import { collectErrors, expect, test } from "./fixtures";

test("the launch sheet previews design-001's research → writer hand-off", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/launch?milestone=design-blueprint&prompt=design-001");
  const sheet = page.getByRole("region", { name: "Confirm launch" });
  await expect(sheet).toBeVisible();
  await expect(sheet.getByText("design-001", { exact: true })).toBeVisible();

  const preview = sheet.getByTestId("turn-preview");
  await expect(preview).toContainText("research → writer hand-off (data-engineer)");
  await expect(preview.getByRole("listitem")).toHaveText([/^research research on scripted\//, /^data-engineer writer on scripted\//]);
  await expect(sheet.getByTestId("lc-chain-reason")).toContainText("Chain forced off on this console: This console replays a recorded script, which cannot plan a chain.");
  await expect(sheet.getByTestId("lc-cost-tier")).toHaveText("scripted · cost_level none");
  expect(errors).toEqual([]);
});

test("Ask disables chain and swarm on the scripted demo console, with the reason", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/ask");
  await expect(page.getByRole("option", { name: "console default (scripted)" })).toBeAttached();
  const chain = page.getByRole("checkbox", { name: "chain" });
  const swarm = page.getByRole("checkbox", { name: "swarm" });
  await expect(chain).toBeDisabled();
  await expect(chain).not.toBeChecked();
  await expect(swarm).toBeDisabled();
  await expect(page.locator("label.check", { has: chain })).toHaveAttribute("title", /replays a recorded script/);
  await expect(chain).toHaveAccessibleDescription(/^chain off: This console replays a recorded script/);
  await expect(swarm).toHaveAccessibleDescription(/^swarm off: .*swarm is off/);
  await expect(page.getByTestId("ask-toggle-help")).toBeVisible();
  await expect(page.locator("label.check", { has: swarm })).toHaveAttribute("title", /swarm is off/);
  await expect(page.getByRole("checkbox", { name: "dry-run" })).toBeEnabled();

  await page.getByRole("textbox", { name: "Request" }).fill("What does the claims intake service do?");
  await expect(page.getByTestId("ask-preview")).toContainText("expected: the router may pick another agent");
  expect(errors).toEqual([]);
});
