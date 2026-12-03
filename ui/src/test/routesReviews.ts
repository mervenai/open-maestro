import type { ReviewList, ReviewReport } from "../api/gateQueries";
import type { MockRoutes } from "./render";
import { gateRoutes } from "./routesGates";

// The backend's contract test validates these same bytes (DN-e2-10); Vite resolves the glob relative to this file.
const EXAMPLES = import.meta.glob<unknown>(["../../../tests/fixtures/api/reviews.json", "../../../tests/fixtures/api/review-report.json"], {
  eager: true,
  import: "default",
});

/** Why/What: a fresh copy of `tests/fixtures/api/reviews.json`, so tests may mutate it. Test: helper. */
export function exampleReviews(): ReviewList {
  const body = EXAMPLES["../../../tests/fixtures/api/reviews.json"];
  if (body === undefined) throw new Error("tests/fixtures/api/reviews.json not found");
  return structuredClone(body) as ReviewList;
}

/** Why/What: a fresh copy of `tests/fixtures/api/review-report.json` (`GET /api/reviews/{id}/{persona}`). Test: helper. */
export function exampleReviewReport(): ReviewReport {
  const body = EXAMPLES["../../../tests/fixtures/api/review-report.json"];
  if (body === undefined) throw new Error("tests/fixtures/api/review-report.json not found");
  return structuredClone(body) as ReviewReport;
}

/**
 * Why: the Reviews view's mocks must read the same bytes as the backend's
 * contract test, so a renamed field fails both sides (e2 B1.5).
 * What: `gateRoutes()` plus `GET /api/reviews` and the stale review's
 * blind-reader report (`GET /api/reviews/{id}/{persona}`), answered with the
 * shared examples.
 * Test: ReviewsList.test.
 */
export function reviewRoutes(body: ReviewList = exampleReviews()): MockRoutes {
  const report = exampleReviewReport();
  return {
    ...gateRoutes(),
    "GET /api/reviews": { status: 200, body },
    [`GET /api/reviews/${encodeURIComponent(report.review_id)}/${report.persona}`]: { status: 200, body: report },
  };
}
