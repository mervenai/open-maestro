import { AdminEmpty, AdminTab } from "./AdminLayout";

/**
 * Owner: S3 (MAE-293). Created by S0 (MAE-288) as a stub so the slice replaces
 * this file's body without touching the shell; no other slice edits it.
 * Why/What: an empty state until the slice lands.
 * Test: `AdminLayout.test.tsx` (stub text); the owning slice adds its own test.
 */
export function Mcp() {
  return (
    <AdminTab title="MCP">
      <AdminEmpty>The MCP servers this console loaded are not shown yet.</AdminEmpty>
    </AdminTab>
  );
}
