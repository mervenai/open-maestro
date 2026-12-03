import { useEffect, useRef } from "react";
import { Link, Outlet, useLocation } from "react-router";
import { useMilestones, useProject } from "../api/queries";
import { CriticGateAlerts } from "../components/CriticGateAlerts";
import { PlanWarning } from "../components/PlanWarning";
import type { LockInfo } from "../api/types";
import { CountBadge } from "../ds/CountBadge";
import { DemoBanner } from "../ds/DemoBanner";
import { NavItem, PlannedNavItem } from "../ds/NavItem";
import { NavSection, Sidebar } from "../ds/Sidebar";
import { ThemeToggle } from "../ds/ThemeToggle";
import { TrustNote } from "../ds/TrustNote";
import { useEventStream, useLiveSync } from "../events";
import { elapsedSeconds, fmtClock } from "../lib/format";
import { focusEpic } from "../lib/milestones";
import { useNow } from "../lib/useNow";
import { selectInboxBadge, useConsoleStore, type ActiveRun } from "../state/store";

/**
 * Why/What: the header's run-lock pill: running (from the live store, with a
 * ticking "mm:ss" and a link to the run), held by another surface (from
 * `/api/project`), or idle.
 * Test: App test with `lock: null` reads "Idle · lock free"; Dashboard live
 * case reads "Running design-001 · 00:".
 */
function LockPill({ run, lock }: { run: ActiveRun | null; lock: LockInfo | null | undefined }) {
  const now = useNow(run !== null);
  if (run) {
    return (
      <Link className="lock-pill is-running" to={`/runs/${run.runId}`} title="Open the running turn">
        <span className="dot" />
        Running {run.promptId ?? "free-form"} · {fmtClock(elapsedSeconds(run.startedAt, null, now))}
      </Link>
    );
  }
  if (lock && lock.held !== false) {
    const who = [lock.surface, lock.pid != null ? `pid ${lock.pid}` : null].filter(Boolean).join(" · ");
    return (
      <span className="lock-pill is-locked" role="status" title=".open-maestro/run.lock is held">
        <span className="dot" />
        Locked{who ? ` · ${who}` : ""}
      </span>
    );
  }
  return (
    <span className="lock-pill" role="status" title=".open-maestro/run.lock is free">
      <span className="dot" />
      Idle · lock free
    </span>
  );
}

/**
 * Why: every screen shares the preview's frame: demo banner, 200 px sidebar,
 * sticky header (project, lock pill, theme, trust note) and a focusable main.
 * What: renders the frame around the routed screen, opens the event stream,
 * and moves focus to <main> after in-app navigation (not on first load).
 * Test: App tests render routes through this shell and assert nav
 * `aria-current`, the project name and the trust note.
 */
export function Shell() {
  useEventStream();
  useLiveSync();
  const project = useProject();
  const milestones = useMilestones();
  const activeRun = useConsoleStore((s) => s.activeRun);
  const pending = useConsoleStore(selectInboxBadge);
  const location = useLocation();
  const mainRef = useRef<HTMLElement>(null);
  const firstRender = useRef(true);

  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    mainRef.current?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [location.pathname]);

  const epic = milestones.data ? focusEpic(milestones.data) : null;
  const projectName = project.data?.name ?? milestones.data?.project_name ?? "Maestro project";

  return (
    <>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <DemoBanner demo={project.data?.demo === true} />
      <CriticGateAlerts />
      <div className="shell shell--no-guide">
        <Sidebar>
          <NavItem to="/" end icon="dashboard" label="Dashboard" />
          <NavItem to="/projects" icon="projects" label="Projects" />
          <NavItem to="/milestones" icon="milestones" label="Milestones" />
          <NavItem to="/launch" icon="launch" label="Launch" />
          <NavItem to="/ask" icon="ask" label="Ask" />
          <NavItem to="/runs" icon="runs" label="Runs" />
          <NavItem to="/inbox" icon="inbox" label="Inbox" trailing={<CountBadge count={pending} />} />
          <NavSection label="Phase 2" />
          <NavItem to="/gates" icon="gates" label="Gates & Review" />
          <NavItem to="/todos" icon="todos" label="Todos & Notes" />
          <NavSection label="Phase 3" />
          <PlannedNavItem icon="admin" label="Admin" phase="P3" />
        </Sidebar>
        <div className="main-col">
          <header className="app-header">
            <div className="row">
              <Link to="/projects" className="proj-switch" title="Switch project">
                <div className="proj-name">{projectName}</div>
                {epic && <div className="proj-epic">Epic: {epic.name}</div>}
              </Link>
              <LockPill run={activeRun} lock={project.data?.lock} />
              <span className="spacer" />
              <ThemeToggle />
            </div>
            <TrustNote dataHandling={project.data?.data_handling} />
          </header>
          <main id="main" ref={mainRef} tabIndex={-1}>
            <PlanWarning warnings={milestones.data?.warnings} />
            <Outlet />
          </main>
        </div>
      </div>
    </>
  );
}
