/**
 * Owner: S3 (MAE-293, MAE-294). Query keys and hooks for GET /api/admin/agents|sources|skills|mcp, POST /api/admin/sources/{kind}/{name}/sync.
 * Created empty by S0 (MAE-288) so each e3 slice adds its hooks in its own
 * file and never edits another slice's (plan §3.2).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type AdminAgent = Schemas["AdminAgent"];
export type AdminSource = Schemas["AdminSource"];
export type AdminSources = Schemas["AdminSources"];
export type AdminSkill = Schemas["AdminSkill"];
export type AdminMcp = Schemas["AdminMcp"];
export type AdminMcpServer = Schemas["AdminMcpServer"];
export type SyncAccepted = Schemas["SyncAccepted"];

/** `admin.sources.synced` invalidates `all` (events.ts mirrors this literal in its e3-S3 section). */
export const adminRegistryKeys = {
  all: ["admin-registry"] as const,
  agents: ["admin-registry", "agents"] as const,
  sources: ["admin-registry", "sources"] as const,
  skills: ["admin-registry", "skills"] as const,
  mcp: ["admin-registry", "mcp"] as const,
};

/** While a sync runs, the sources list is re-read this often, in case an SSE frame is missed. */
export const SYNC_POLL_MS = 2_000;

/** Why/What: `GET /api/admin/agents` for Admin › Agents. Test: Agents.test. */
export function useAdminAgents() {
  return useQuery({
    queryKey: adminRegistryKeys.agents,
    queryFn: async ({ signal }) => (await apiFetch<Schemas["AdminAgents"]>("/api/admin/agents", { signal })).agents,
  });
}

/**
 * Why/What: `GET /api/admin/sources`; polled every `SYNC_POLL_MS` while any
 * source's sync reads `running` (SSE also invalidates it). Test: SourcesSkills.test.
 */
export function useAdminSources() {
  return useQuery({
    queryKey: adminRegistryKeys.sources,
    queryFn: ({ signal }) => apiFetch<AdminSources>("/api/admin/sources", { signal }),
    refetchInterval: (query) => (query.state.data?.sources.some((s) => s.sync.state === "running") ? SYNC_POLL_MS : false),
  });
}

/** Why/What: `GET /api/admin/skills` for Admin › Sources & skills. Test: SourcesSkills.test. */
export function useAdminSkills() {
  return useQuery({
    queryKey: adminRegistryKeys.skills,
    queryFn: async ({ signal }) => (await apiFetch<Schemas["AdminSkills"]>("/api/admin/skills", { signal })).skills,
  });
}

/** Why/What: `GET /api/admin/mcp` for Admin › MCP (masked server projection). Test: Mcp.test. */
export function useAdminMcp() {
  return useQuery({
    queryKey: adminRegistryKeys.mcp,
    queryFn: ({ signal }) => apiFetch<AdminMcp>("/api/admin/mcp", { signal }),
  });
}

/**
 * Why: Sync now (MAE-294) answers 202 at once; the job reports over SSE.
 * What: `POST /api/admin/sources/{kind}/{name}/sync`; on success refetches
 * the sources list so the row reads `running`. Test: SourcesSkills.test.
 */
export function useSyncSource() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ kind, name }: { kind: string; name: string }) =>
      apiFetch<SyncAccepted>(`/api/admin/sources/${encodeURIComponent(kind)}/${encodeURIComponent(name)}/sync`, { method: "POST" }),
    onSettled: () => qc.invalidateQueries({ queryKey: adminRegistryKeys.sources }),
  });
}

/** Why/What: an `origin` as words: `source:team` → "source team", null → "unknown". Test: Agents.test. */
export function originLabel(origin: string | null): string {
  if (!origin) return "unknown";
  return origin.startsWith("source:") ? `source ${origin.slice("source:".length)}` : origin;
}
