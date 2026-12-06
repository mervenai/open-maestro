import { AdminEmpty, AdminTab } from "./AdminLayout";

/**
 * Owner: S4 (MAE-296). Created by S0 (MAE-288) as a stub so the slice replaces
 * this file's body without touching the shell; no other slice edits it.
 * Why/What: an empty state until the slice lands.
 * Test: `AdminLayout.test.tsx` (stub text); the owning slice adds its own test.
 */
export function Usage() {
  return (
    <AdminTab title="Usage">
      <AdminEmpty>Spend per milestone, agent, model and runtime is not shown yet.</AdminEmpty>
    </AdminTab>
  );
}
