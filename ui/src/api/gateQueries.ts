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
