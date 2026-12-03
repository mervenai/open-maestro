import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

/** `GET /api/gates?doc=`: the doc's ledger personas merged with the critic gates of retained runs (B1.3). */
export type GateStatus = Schemas["GateStatus"];
export type GateRow = Schemas["GateRow"];
/** `GET /api/gates/docs` (e2 B2): the doc picker. */
export type GateDoc = Schemas["GateDoc"];
export type GateDocList = Schemas["GateDocList"];
/** `GET /api/gates/report?doc=&persona=` (e2 B2, MAE-133). */
export type PersonaReport = Schemas["PersonaReport"];

/**
 * Gates & Review query keys. `["gates"]` prefixes every one, so a
 * `critic.decision` / `chain.critic_gate` / `run.completed` frame refreshes
 * the doc list and every open doc panel with one invalidation.
 */
export const gateKeys = {
  all: ["gates"] as const,
  docs: ["gates", "docs"] as const,
  status: (doc: string) => ["gates", "status", doc] as const,
  report: (doc: string, persona: string) => ["gates", "report", doc, persona] as const,
};

/** Why/What: `GET /api/gates/docs` → the picker's docs (open BLOCKs first). Test: GatesReview.test. */
export function useGateDocs() {
  return useQuery({
    queryKey: gateKeys.docs,
    queryFn: async ({ signal }) => (await apiFetch<GateDocList>("/api/gates/docs", { signal })).docs,
  });
}

/** Why/What: `GET /api/gates?doc=` for the selected doc; idle with no doc. Test: GatesReview.test. */
export function useGateStatus(doc: string | null) {
  return useQuery({
    queryKey: gateKeys.status(doc ?? ""),
    queryFn: ({ signal }) => apiFetch<GateStatus>(`/api/gates?doc=${encodeURIComponent(doc ?? "")}`, { signal }),
    enabled: doc !== null,
  });
}

/**
 * Why: MAE-133: a persona row opens the report behind its RESULT line.
 * What: `GET /api/gates/report?doc=&persona=`, fetched only while the drawer
 * is open (`enabled`); a 404 `unknown_report` is an `ApiError`, not retried.
 * Test: GatesReview.test "opens a persona report as text".
 */
export function useGateReport(doc: string, persona: string, enabled: boolean) {
  return useQuery({
    queryKey: gateKeys.report(doc, persona),
    queryFn: ({ signal }) =>
      apiFetch<PersonaReport>(`/api/gates/report?doc=${encodeURIComponent(doc)}&persona=${encodeURIComponent(persona)}`, { signal }),
    enabled,
    retry: false,
  });
}

/** `GET /api/reviews?doc=&limit=` (e2 B1.5, MAE-133): every stored persona review across docs. */
export type ReviewList = Schemas["ReviewList"];
export type ReviewEntry = Schemas["ReviewEntry"];

/** Under `["gates"]`: a `run.completed` frame (a `cli-review` run may have ended) refreshes the list. */
export const reviewKeys = { list: ["gates", "reviews"] as const };

/** Why/What: `GET /api/reviews` → the reviews, newest first (server default limit). Test: ReviewsList.test. */
export function useReviews() {
  return useQuery({
    queryKey: reviewKeys.list,
    queryFn: async ({ signal }) => (await apiFetch<ReviewList>("/api/reviews", { signal })).reviews,
  });
}

/** `GET /api/artifacts?milestone=` and `GET /api/artifacts/diff?milestone=&path=&base=` (e2 B1.6, MAE-134). */
export type ArtifactList = Schemas["ArtifactList"];
export type ArtifactFile = Schemas["ArtifactFile"];
export type ArtifactDiff = Schemas["ArtifactDiff"];
export type ArtifactFileDiff = Schemas["ArtifactFileDiff"];
export type DiffBase = Schemas["DiffBase"];

/**
 * Artifact keys sit under `["gates"]`, so a `run.completed` (a run may have
 * written artifacts) or `reset` frame refreshes the Artifacts view as well.
 */
export const artifactKeys = {
  list: (milestone: string, base: string | null) => ["gates", "artifacts", milestone, base ?? ""] as const,
  diff: (milestone: string, path: string, base: string | null) => ["gates", "artifacts", milestone, base ?? "", path] as const,
};

/** Why/What: the `milestone` (and optional `base`, `path`) query string, encoded. Test: ArtifactDiff.test. */
function artifactQuery(milestone: string, base: string | null, path?: string): string {
  const q = new URLSearchParams({ milestone });
  if (base) q.set("base", base);
  if (path !== undefined) q.set("path", path);
  return q.toString();
}

/** Why/What: `GET /api/artifacts?milestone=` → the milestone's matched files with status and counts; idle with no milestone. Test: ArtifactDiff.test. */
export function useArtifacts(milestone: string | null, base: string | null) {
  return useQuery({
    queryKey: artifactKeys.list(milestone ?? "", base),
    queryFn: ({ signal }) => apiFetch<ArtifactList>(`/api/artifacts?${artifactQuery(milestone ?? "", base)}`, { signal }),
    enabled: milestone !== null,
    retry: false,
  });
}

/**
 * Why: a milestone can match many files; each diff is fetched only when its
 * file is expanded. What: `GET /api/artifacts/diff?milestone=&path=&base=` →
 * that file's entry (`files[0]`, or null). Test: ArtifactDiff.test.
 */
export function useArtifactFileDiff(milestone: string, path: string, base: string | null, enabled: boolean) {
  return useQuery({
    queryKey: artifactKeys.diff(milestone, path, base),
    queryFn: async ({ signal }) => (await apiFetch<ArtifactDiff>(`/api/artifacts/diff?${artifactQuery(milestone, base, path)}`, { signal })).files[0] ?? null,
    enabled,
    retry: false,
  });
}
