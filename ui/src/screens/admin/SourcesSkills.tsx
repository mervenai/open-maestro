import { AdminEmpty, AdminTab } from "./AdminLayout";

/**
 * Owner: S3 (MAE-293, MAE-294). Created by S0 (MAE-288) as a stub so the slice replaces
 * this file's body without touching the shell; no other slice edits it.
 * Why/What: an empty state until the slice lands.
 * Test: `AdminLayout.test.tsx` (stub text); the owning slice adds its own test.
 */
export function SourcesSkills() {
  return (
    <AdminTab title="Sources & skills">
      <AdminEmpty>Agent and skill sources, with Sync now, are not shown yet.</AdminEmpty>
    </AdminTab>
  );
}
