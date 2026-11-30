import { BrowserRouter, Link, Route, Routes } from "react-router";
import { setUnauthorizedHandler } from "./api/client";
import { PageHeader } from "./ds/PageHeader";
import { Shell } from "./layout/Shell";
import { Dashboard } from "./screens/Dashboard";
import { Milestones } from "./screens/Milestones";
import { Planned } from "./screens/Planned";
import { SessionExpired } from "./screens/SessionExpired";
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
 * Why: one router for the v1 console routes (design §8); only Dashboard and
 * the read-only Milestones board are implemented in this slice, the others
 * are stable placeholders so links and deep links already work.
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
          <Route
            path="projects"
            element={
              <Planned
                title="Projects"
                slice="A"
                what="The projects picker over ~/.open-maestro/projects.yaml, with open and initialize, lands with the registry endpoint (GET /api/projects)."
                stories={["MAE-119", "MAE-120"]}
              />
            }
          />
          <Route
            path="launch"
            element={
              <Planned
                title="Launch"
                slice="B"
                what="Playbook prompts for the current milestone with remembered inputs and the launch confirm sheet."
                stories={["MAE-123"]}
              />
            }
          />
          <Route
            path="ask"
            element={
              <Planned
                title="Ask"
                slice="B"
                what="Free-form requests with agent, model, chain, swarm and dry-run toggles."
                stories={["MAE-124"]}
              />
            }
          />
          <Route
            path="runs"
            element={
              <Planned
                title="Runs"
                slice="B"
                what="Run records with status, tokens, cost and critic verdict, newest first."
                stories={["MAE-129"]}
              />
            }
          />
          <Route
            path="runs/:id"
            element={
              <Planned
                title="Run detail"
                slice="B"
                what="Live log over SSE, prompt, result, tokens, cost, permission denials and Cancel."
                stories={["MAE-125", "MAE-126", "MAE-129"]}
              />
            }
          />
          <Route
            path="inbox"
            element={
              <Planned
                title="Inbox"
                slice="B"
                what="Kickoff questions to rule on or defer, and mid-turn interactions such as escalation confirms."
                stories={["MAE-127", "MAE-128"]}
              />
            }
          />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
