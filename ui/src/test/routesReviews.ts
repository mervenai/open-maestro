import type { ReviewList } from "../api/gateQueries";
import type { MockRoutes } from "./render";
import { gateRoutes } from "./routesGates";

// The backend's contract test validates these same bytes (DN-e2-10); Vite resolves the glob relative to this file.
const EXAMPLES = import.meta.glob<unknown>("../../../tests/fixtures/api/reviews.json", { eager: true, import: "default" });

/** Why/What: a fresh copy of `tests/fixtures/api/reviews.json`, so tests may mutate it. Test: helper. */
export function exampleReviews(): ReviewList {
  const body = EXAMPLES["../../../tests/fixtures/api/reviews.json"];
  if (body === undefined) throw new Error("tests/fixtures/api/reviews.json not found");
  return structuredClone(body) as ReviewList;
}

/**
 * Why: the Reviews view's mocks must read the same bytes as the backend's
 * contract test, so a renamed field fails both sides (e2 B1.5).
 * What: `gateRoutes()` plus `GET /api/reviews` answered with the shared example.
 * Test: ReviewsList.test.
 */
export function reviewRoutes(body: ReviewList = exampleReviews()): MockRoutes {
  return { ...gateRoutes(), "GET /api/reviews": { status: 200, body } };
}
