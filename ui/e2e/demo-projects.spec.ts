/**
 * h1 MAE-309 (DN-h1.5): the demo refuses to open or spawn other project
 * consoles, so a hosted visitor never gets a 127.0.0.1 link or a non-demo
 * console. The Projects screen shows no Open button on the demo (pinning stays),
 * and the API answers 409 `disabled_in_demo` for any id.
 */
import { collectErrors, expect, sharedSessionHeaders, test } from "./fixtures";

test("the demo's Projects screen has no Open button and the open route answers 409", async ({ page, baseURL }) => {
  const errors = collectErrors(page);
  await page.goto("/projects");
  await expect(page.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
  const row = page.getByRole("row", { name: /Acme Claims Portal/ });
  await expect(row.getByText("demo", { exact: true })).toBeVisible();
  await expect(row.getByRole("button", { name: /pin Acme Claims Portal/i })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Open / })).toHaveCount(0);

  const res = await page.request.post("/api/projects/any-id/open", {
    headers: { Origin: baseURL ?? "", ...sharedSessionHeaders() },
  });
  expect(res.status()).toBe(409);
  expect(((await res.json()) as { error: string }).error).toBe("disabled_in_demo");
  expect(errors).toEqual([]);
});
