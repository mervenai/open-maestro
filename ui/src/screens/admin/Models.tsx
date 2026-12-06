import { AdminTab } from "./AdminLayout";
import { DefaultModelCard } from "./DefaultModelCard";
import { ModelsTable } from "./ModelsTable";

/**
 * Why: the Models tab holds two slices' work, so it only composes them and is
 * never edited again (plan §3.2, S0): S1 owns `DefaultModelCard.tsx`, S2 owns
 * `ModelsTable.tsx`.
 * What: the "Models" tab with the default-model card above the catalogue table.
 * Test: `AdminLayout.test.tsx` (`/admin/models`).
 */
export function Models() {
  return (
    <AdminTab title="Models">
      <DefaultModelCard />
      <ModelsTable />
    </AdminTab>
  );
}
