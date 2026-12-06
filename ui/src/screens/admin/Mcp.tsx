import { useAdminMcp, type AdminMcpServer } from "../../api/adminRegistryQueries";
import { CodeChip } from "../../ds/CodeChip";
import { DataTable, type Column } from "../../ds/DataTable";
import { AdminTab } from "./AdminLayout";
import { RegistryQuery } from "./RegistryQuery";

/** Why/What: names with each value marked hidden ("TRACKER_TOKEN (value hidden)"); "none" for none. Test: Mcp.test. */
function hiddenValues(names: string[]) {
  return names.length ? names.map((n) => `${n} (value hidden)`).join(", ") : <span className="muted">none</span>;
}

/** Why/What: "1 value" / "2 values". Test: Mcp.test ("1 value hidden"). */
function plural(n: number, word: string): string {
  return `${String(n)} ${word}${n === 1 ? "" : "s"}`;
}

const COLUMNS: Column<AdminMcpServer>[] = [
  { key: "name", header: "Server", cell: (s) => <CodeChip>{s.name}</CodeChip> },
  { key: "type", header: "Type", cell: (s) => (s.invalid ? <span className="muted">not a valid server entry</span> : (s.type ?? (s.url ? "unspecified" : "stdio"))) },
  {
    key: "command",
    header: "Command",
    cell: (s) =>
      s.invalid ? null : (
        <>
          {s.command ? <CodeChip>{s.command}</CodeChip> : <span className="muted">none</span>}
          {s.args_count > 0 && (
            <div className="small muted">
              {s.flags.length ? `flags ${s.flags.join(" ")}; ` : ""}
              {plural(s.values_hidden, "value")} hidden
            </div>
          )}
        </>
      ),
  },
  { key: "env", header: "Environment", cell: (s) => (s.invalid ? null : hiddenValues(s.env_keys)) },
  { key: "headers", header: "Headers", cell: (s) => (s.invalid ? null : hiddenValues(s.header_names)) },
  { key: "url", header: "URL", cell: (s) => (s.url ? <CodeChip>{s.url}</CodeChip> : <span className="muted">none</span>) },
];

/**
 * Owner: S3 (MAE-293 AC3, DN-e3.8). Why: the operator checks which MCP
 * servers turns can use without opening a file that may hold tokens.
 * What: the resolved file's name and each server through the allowlist
 * (`GET /api/admin/mcp`): type, command, flag names with "N values hidden",
 * env key and header names with "value hidden", URL without credentials or
 * path; a notice when the file changed since the console loaded it. Values
 * never reach the browser. Test: `Mcp.test.tsx`; e2e `admin-registry.spec.ts`.
 */
export function Mcp() {
  const mcp = useAdminMcp();
  return (
    <AdminTab title="MCP">
      <RegistryQuery query={mcp} what="MCP servers">
        {(data) => (
          <>
            {data.file ? (
              <p className="small muted">
                Contents of <CodeChip>{data.file}</CodeChip>. The running console loaded its copy at start. Values are never shown.
              </p>
            ) : (
              <p className="small muted">No MCP config file was found; turns run without MCP servers.</p>
            )}
            {data.differs_from_running && (
              <p className="small" role="status">
                This file differs from what the console loaded at start; restart the console to use it.
              </p>
            )}
            <DataTable caption="MCP servers" columns={COLUMNS} rows={data.servers} rowKey={(s, i) => `${String(i)}:${s.name}`} empty="No MCP servers." />
          </>
        )}
      </RegistryQuery>
    </AdminTab>
  );
}
