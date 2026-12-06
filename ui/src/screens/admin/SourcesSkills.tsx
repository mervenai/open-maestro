import { errorDetail } from "../../api/client";
import { originLabel, useAdminSkills, useAdminSources, useSyncSource, type AdminSkill, type AdminSource } from "../../api/adminRegistryQueries";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";
import { DataTable, type Column } from "../../ds/DataTable";
import { StatusBadge } from "../../ds/StatusBadge";
import { fmtStamp } from "../../lib/format";
import { AdminTab } from "./AdminLayout";
import { RegistryQuery } from "./RegistryQuery";

/** Sync state → the shared status-badge colour (`ds/components.css`). */
const BADGE: Record<AdminSource["sync"]["state"], string> = {
  idle: "cancelled",
  running: "running",
  ok: "completed",
  failed: "failed",
  timeout: "failed",
  cancelled: "blocked",
};

const SKILL_COLUMNS: Column<AdminSkill>[] = [
  { key: "skill", header: "Skill", cell: (s) => <>{s.name} <CodeChip>{s.id}</CodeChip></> },
  { key: "tags", header: "Tags", cell: (s) => (s.tags.length ? s.tags.join(", ") : <span className="muted">none</span>) },
  { key: "origin", header: "Origin", cell: (s) => originLabel(s.origin) },
];

/**
 * Why/What: one source's Sync now control: the button (disabled with the
 * reason on the demo, or while any sync runs) and the last result (state
 * badge, masked message, finish time). Test: SourcesSkills.test.
 */
function SyncCell({ source, enabled, reason, busy, onSync }: { source: AdminSource; enabled: boolean; reason: string | null; busy: boolean; onSync: () => void }) {
  const { sync } = source;
  const running = sync.state === "running";
  return (
    <>
      <Button size="sm" onClick={onSync} disabled={!enabled || busy} aria-label={`Sync now ${source.kind} source ${source.name}${enabled ? "" : ` (${reason ?? "disabled"})`}`}>
        {running ? "Syncing…" : enabled ? "Sync now" : `Sync now: ${reason ?? "disabled"}`}
      </Button>
      {sync.state !== "idle" && (
        <div className="small" role="status">
          <StatusBadge status={BADGE[sync.state]} label={sync.state} /> {sync.message}
          {sync.finished_at && <span className="muted"> {fmtStamp(sync.finished_at)}</span>}
        </div>
      )}
    </>
  );
}

/**
 * Owner: S3 (MAE-293 AC2, MAE-294). Why: the operator sees the configured
 * agent and skill sources and the skills they provide, and can update one
 * source without restarting the console.
 * What: Sources (`GET /api/admin/sources`): name and kind, URL without
 * credentials, ref, last sync and remote head, stale, and Sync now with its
 * progress and last result (one sync at a time; disabled in demo with the
 * reason); Skills (`GET /api/admin/skills`): id, name, tags, origin. Adding
 * or removing a source stays on the CLI.
 * Test: `SourcesSkills.test.tsx`; e2e `admin-registry.spec.ts`.
 */
export function SourcesSkills() {
  const sources = useAdminSources();
  const skills = useAdminSkills();
  const sync = useSyncSource();

  const columns = (data: { sync_enabled: boolean; sync_disabled_reason: string | null; sources: AdminSource[] }): Column<AdminSource>[] => {
    const busy = sync.isPending || data.sources.some((s) => s.sync.state === "running");
    return [
      { key: "source", header: "Source", cell: (s) => <>{s.name} <span className="muted small">{s.kind}</span></> },
      { key: "url", header: "URL", cell: (s) => <CodeChip>{s.url}</CodeChip> },
      { key: "ref", header: "Ref", cell: (s) => s.ref ?? <span className="muted">remote default</span> },
      {
        key: "last",
        header: "Last sync",
        cell: (s) =>
          s.last_sync ? (
            <>
              {fmtStamp(s.last_sync)}
              {s.last_remote_head && <div className="small muted">{s.last_remote_head.slice(0, 12)}</div>}
            </>
          ) : (
            <span className="muted">never</span>
          ),
      },
      { key: "stale", header: "Stale", cell: (s) => (s.stale ? "yes" : "no") },
      {
        key: "sync",
        header: "Sync",
        cell: (s) => <SyncCell source={s} enabled={data.sync_enabled} reason={data.sync_disabled_reason} busy={busy} onSync={() => { sync.mutate({ kind: s.kind, name: s.name }); }} />,
      },
    ];
  };

  return (
    <AdminTab title="Sources & skills">
      <h3>Sources</h3>
      <RegistryQuery query={sources} what="sources">
        {(data) => (
          <>
            <p className="small muted">
              Read from <CodeChip>~/.open-maestro/sources.yaml</CodeChip>. Sync now stops after {data.deadline_seconds} s and reloads this console's agents without a restart (a running REPL keeps its own until restarted). Add or remove sources on the CLI
              (<CodeChip>--add-agent-source</CodeChip>, <CodeChip>--remove-agent-source</CodeChip>).
            </p>
            <DataTable caption="Sources" columns={columns(data)} rows={data.sources} rowKey={(s) => `${s.kind}/${s.name}`} empty="No sources configured." />
          </>
        )}
      </RegistryQuery>
      {sync.isError && (
        <p className="err-line" role="alert">
          {errorDetail(sync.error)}
        </p>
      )}
      <h3>Skills</h3>
      <RegistryQuery query={skills} what="skills">
        {(rows) => <DataTable caption="Skills" columns={SKILL_COLUMNS} rows={rows} rowKey={(s) => s.id} empty="No skills discovered." />}
      </RegistryQuery>
    </AdminTab>
  );
}
