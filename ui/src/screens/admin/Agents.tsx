import { originLabel, useAdminAgents, type AdminAgent } from "../../api/adminRegistryQueries";
import { CodeChip } from "../../ds/CodeChip";
import { DataTable, type Column } from "../../ds/DataTable";
import { AdminTab } from "./AdminLayout";
import { RegistryQuery } from "./RegistryQuery";

const COLUMNS: Column<AdminAgent>[] = [
  {
    key: "agent",
    header: "Agent",
    cell: (a) => (
      <>
        {a.name} <CodeChip>{a.id}</CodeChip>
        {a.description && <div className="small muted">{a.description}</div>}
      </>
    ),
  },
  { key: "role", header: "Role", cell: (a) => a.role },
  {
    key: "origin",
    header: "Origin",
    cell: (a) => (
      <>
        {originLabel(a.origin)}
        {a.path && <div className="small muted">{a.path}</div>}
      </>
    ),
  },
  { key: "model", header: "Declared model", cell: (a) => <CodeChip>{a.declared_model}</CodeChip> },
  { key: "skills", header: "Skills", cell: (a) => (a.skills.length ? a.skills.join(", ") : <span className="muted">none</span>) },
  { key: "tools", header: "Tools", cell: (a) => (a.tools.length ? a.tools.join(", ") : <span className="muted">all</span>) },
  { key: "access", header: "Access", cell: (a) => (a.read_only ? "read-only" : "can write") },
];

/**
 * Owner: S3 (MAE-293 AC1). Why: the operator checks which agents this console
 * routes to, and where each definition came from, without reading files.
 * What: one row per agent (`GET /api/admin/agents`): name and id, role,
 * origin (bundled, home, project or the source's name) with the file path in
 * that tier, the declared `model:` under the DN-e3.4 note, skills, tools and
 * whether it is read-only. A Sync now reload refetches it (events.ts).
 * Test: `Agents.test.tsx`.
 */
export function Agents() {
  const agents = useAdminAgents();
  return (
    <AdminTab title="Agents">
      <RegistryQuery query={agents} what="agents">
        {(rows) => (
          <>
            {rows[0] && <p className="small muted">Declared model: {rows[0].model_note}</p>}
            <DataTable caption="Agents" columns={COLUMNS} rows={rows} rowKey={(a) => a.id} empty="No agents loaded." />
          </>
        )}
      </RegistryQuery>
    </AdminTab>
  );
}
