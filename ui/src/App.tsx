import { BrowserRouter, Link, Navigate, Route, Routes } from "react-router";
import { setUnauthorizedHandler } from "./api/client";
import { PageHeader } from "./ds/PageHeader";
import { Shell } from "./layout/Shell";
import { AdminLayout } from "./screens/admin/AdminLayout";
import { Agents } from "./screens/admin/Agents";
import { Mcp } from "./screens/admin/Mcp";
import { Models } from "./screens/admin/Models";
import { SourcesSkills } from "./screens/admin/SourcesSkills";
import { Usage } from "./screens/admin/Usage";
import { Ask } from "./screens/Ask";
import { Dashboard } from "./screens/Dashboard";
import { GatesReview } from "./screens/GatesReview";
import { Inbox } from "./screens/Inbox";
import { Launch } from "./screens/Launch";
import { Milestones } from "./screens/Milestones";
import { Projects } from "./screens/Projects";
import { RunDetail } from "./screens/RunDetail";
import { Runs } from "./screens/Runs";
import { SessionExpired } from "./screens/SessionExpired";
import { TodosNotes } from "./screens/TodosNotes";
import { useConsoleStore } from "./state/store";

// Any 401 from /api/* swaps the whole app for the relaunch screen.
setUnauthorizedHandler(() => {
  useConsoleStore.getState().expireSession();
});

function NotFound() {
  return (
    <>
      <PageHeader title="Not found" sub="This console has no such page." />
      <Link to="/">Back to the Dashboard</Link>
    </>
  );
}

/**
 * Why: one router for the v1 console routes (design §8): Dashboard,
 * Milestones, and the Slice B run screens (Launch, Ask, Runs, Run detail,
 * Inbox), the e2 screens, and Admin (e3, MAE-288) with one route per tab,
 * `/admin` opening Models.
 * What: SessionExpired replaces everything after a 401; otherwise the Shell
 * frames the routed screen.
 * Test: `App.test.tsx` (401 → session expired, placeholders) and the screen
 * tests, which all render through here.
 */
export function App() {
  const expired = useConsoleStore((s) => s.sessionExpired);
  if (expired) return <SessionExpired />;
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<Dashboard />} />
          <Route path="milestones" element={<Milestones />} />
          <Route path="projects" element={<Projects />} />
          <Route path="launch" element={<Launch />} />
          <Route path="ask" element={<Ask />} />
          <Route path="runs" element={<Runs />} />
          <Route path="runs/:id" element={<RunDetail />} />
          <Route path="gates" element={<GatesReview />} />
          <Route path="inbox" element={<Inbox />} />
          <Route path="todos" element={<TodosNotes />} />
          <Route path="admin" element={<AdminLayout />}>
            <Route index element={<Navigate to="models" replace />} />
            <Route path="models" element={<Models />} />
            <Route path="agents" element={<Agents />} />
            <Route path="sources" element={<SourcesSkills />} />
            <Route path="mcp" element={<Mcp />} />
            <Route path="usage" element={<Usage />} />
          </Route>
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
