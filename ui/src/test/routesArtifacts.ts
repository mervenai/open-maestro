import type { ArtifactDiff, ArtifactList } from "../api/gateQueries";
import type { MockRoutes } from "./render";
import { gateRoutes } from "./routesGates";

// The backend's contract test validates these same bytes (DN-e2-10); Vite resolves the glob relative to this file.
const EXAMPLES = import.meta.glob<unknown>("../../../tests/fixtures/api/artifact*.json", { eager: true, import: "default" });

/** Why/What: a fresh copy of a shared example (`tests/fixtures/api/<stem>.json`), so tests may mutate it. Test: helper. */
function example(stem: "artifacts" | "artifact-diff" | "artifact-diff-not-git"): unknown {
  const body = EXAMPLES[`../../../tests/fixtures/api/${stem}.json`];
  if (body === undefined) throw new Error(`tests/fixtures/api/${stem}.json not found`);
  return structuredClone(body);
}

export const exampleArtifacts = (): ArtifactList => example("artifacts") as ArtifactList;
export const exampleArtifactDiff = (): ArtifactDiff => example("artifact-diff") as ArtifactDiff;
export const exampleNotGit = (): ArtifactDiff => example("artifact-diff-not-git") as ArtifactDiff;

/** The fixture plan's current milestone (`test/fixtures.ts`), the view's default. */
export const CURRENT_MILESTONE = "claims-intake/design-blueprint";

/** Why/What: the mock key of one file's `GET /api/artifacts/diff` (same parameter order as `gateQueries.ts`). Test: helper. */
export function fileDiffKey(milestone: string, path: string, base: string | null = null): string {
  const q = new URLSearchParams({ milestone });
  if (base) q.set("base", base);
  q.set("path", path);
  return `GET /api/artifacts/diff?${q.toString()}`;
}

/**
 * Why: the Artifacts view's mocks must read the same bytes as the backend's
 * contract test, so a renamed field fails both sides (B2.2).
 * What: `gateRoutes()` plus `GET /api/artifacts` (the list example) and one
 * `GET /api/artifacts/diff?...&path=` route per file of the diff example, for
 * `milestone`. Tests override bodies.
 * Test: ArtifactDiff.test.
 */
export function artifactRoutes(milestone: string = CURRENT_MILESTONE): MockRoutes {
  const routes: MockRoutes = { ...gateRoutes(), "GET /api/artifacts": { status: 200, body: exampleArtifacts() } };
  const diff = exampleArtifactDiff();
  for (const file of diff.files) routes[fileDiffKey(milestone, file.path)] = { status: 200, body: { ...diff, files: [file] } };
  return routes;
}
