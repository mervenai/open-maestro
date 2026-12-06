import { AdminEmpty, AdminTab } from "./AdminLayout";

/**
 * Owner: S3 (MAE-293). Created by S0 (MAE-288) as a stub so the slice replaces
 * this file's body without touching the shell; no other slice edits it.
 * Why/What: an empty state until the slice lands.
 * Test: `AdminLayout.test.tsx` (stub text); the owning slice adds its own test.
 */
export function Agents() {
  return (
    <AdminTab title="Agents">
      <AdminEmpty>Agent definitions and where each comes from are not shown yet.</AdminEmpty>
    </AdminTab>
  );
}
