# Maestro Operator Console (frontend)

The single-page app served by `maestro --ui`: Vite, React 19, strict TypeScript, react-router, TanStack Query and Zustand. Design: `docs/ui-operator-console-design-2026-11-26.md` §8. Build plan: `docs/build-plan-e1-console-mvp.md` §5. Visual target: `docs/prototypes/operator-console-preview.html`.

Only UI contributors and CI need Node. Python-only work never does (build plan §5.4).

## Requirements

- Node 24 LTS (`ui/.nvmrc`; `nvm use` picks it up) and the npm that ships with it.
- Install with `npm ci`, never `npm install`, unless you are changing dependencies. Commit `package-lock.json` with any dependency change.

## Dev loop

Two processes:

```bash
# 1. The API, from the project you want to look at (default port 7341)
maestro --ui --no-browser

# 2. The Vite dev server with hot reload, from ui/
cd ui && npm ci && npm run dev    # http://127.0.0.1:5173
```

Vite proxies `/api` to `http://127.0.0.1:7341`. Set `MAESTRO_UI_PORT=<port>` before `npm run dev` if the console listens elsewhere.

Auth: the API only accepts requests that carry the session cookie. `maestro --ui` prints a launch URL ending in `#t=<token>`. Open the same fragment on the dev server (`http://127.0.0.1:5173/#t=<token>`); the app posts the token to `POST /api/auth`, receives the HttpOnly cookie, and removes the fragment from the address bar. A 401 at any point shows the "Session expired" screen; relaunch `maestro --ui` to get a fresh token.

### Without a backend: the mock API

`mock/server.mjs` is a dependency-free Node server that implements the Slice B contract (and the Slice A reads the shell needs) with a scripted runtime: launching `design-001` replays the preview's 24-event run (tool calls and results, runtime text, a `chain.critic_gate` WARN with 2 findings), completes it as `awaiting_input`, and writes a 2-question awaiting-input batch; sending rulings starts a follow-up run in the same session; `POST /api/runs` answers 409 `run_in_progress` while a run is active; Cancel works on any running turn; an Ask whose text mentions "escalate" stops at an escalation confirm (answer it in the Inbox or on Run detail; No ends the run as cancelled).

```bash
cd ui
npm run dev:mock      # mock API on 127.0.0.1:7341 (or MAESTRO_UI_PORT / --port)
npm run dev           # second terminal: Vite proxies /api to it → http://127.0.0.1:5173
```

To try the production build instead: `npm run build && npm run mock:static` serves `../src/open_maestro/ui/static` and the API on one port. `--speed 0.25` runs the scripts 4x faster (tests, screenshots). The mock needs no token; its fixtures are imported from `src/test/fixtures.ts` (Node strips the types), so it shows the same Acme Claims Portal as the tests.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Vite dev server with the `/api` proxy |
| `npm run dev:mock` | Mock console API on 7341 (`mock/server.mjs`, see above) |
| `npm run mock:static` | Mock API plus the built SPA from `../src/open_maestro/ui/static` on one port |
| `npm run build` | Type-check, then build into `../src/open_maestro/ui/static/` |
| `npm test` | Vitest + Testing Library, single run (no watch mode) |
| `npm run typecheck` | `tsc --noEmit` (strict) |
| `npm run lint` | ESLint flat config: typescript-eslint (strict, type-aware) and react-hooks; zero warnings allowed |
| `npm run gen:api` | `openapi-typescript ../openapi.json -o src/api/schema.d.ts` |

`gen:api` is a placeholder until the backend exports its schema: the FastAPI app will dump `openapi.json` (build plan §5.3). Until then `src/api/types.ts` holds hand-written types that mirror `src/open_maestro/milestones/models.py` and the Slice A contract; replace them with aliases into `schema.d.ts` once it exists.

From the repository root, `scripts/build_ui.sh` runs `npm ci && npm run build` and prints the output size. CI's `ui` job runs lint, typecheck, test and build on every pull request and uploads the built SPA as the `console-spa` artifact.

## Never commit `static/`

The build output in `src/open_maestro/ui/static/` is git-ignored (DN-3). Wheels and sdists get it from CI. Without a build, `maestro --ui` serves a fallback page that explains how to run `scripts/build_ui.sh`.

## Layout

```
src/
  main.tsx            token exchange, then render
  App.tsx             routes; SessionExpired after any 401
  auth.ts             #t= fragment → POST /api/auth → strip fragment
  events.ts           useEventStream() (one EventSource → store + query invalidation), useLiveSync()
  api/                client.ts (fetch wrapper, ApiError), queries.ts + runQueries.ts (TanStack hooks),
                      types.ts (Slice A) + runTypes.ts (Slice B), normalize.ts (tolerant wire → UI shapes)
  state/store.ts      Zustand: session, active run, per-run log buffers (≤ 2,000 lines), pending
                      interactions, Inbox count, stream status, last seq, last rulings sent
  lib/                milestones.ts, events.ts (frame parsing, log formatting, usage), format.ts, runs.ts
  components/         LogStream, MetricStrip, PromptCard, LaunchConfirm, InteractionCard,
                      PendingInteractionCard, RunConflict
  layout/Shell.tsx    sidebar, header, lock pill, demo banner
  ds/                 design system (below)
  screens/            Dashboard, Milestones, Launch, Ask, Runs, RunDetail, Inbox, NotInitialized,
                      Planned, SessionExpired
  test/               fixtures (+ fixturesRuns), fetch mock, fake EventSource, setup
mock/                 server.mjs + scripts.mjs: the mock API above
```

## Live events

`useEventStream()` (mounted once, in the Shell) opens one `EventSource('/api/events')`. The browser reconnects a dropped stream and sends `Last-Event-ID`; the server replays from its buffer. After a reconnect the app refetches runs, awaiting-input, interactions, project and milestones; a refused stream (e.g. 404) is marked unavailable and not retried.

Frames are accepted in both shapes: the backend brief's flat `{seq, run_id, ts, event, ...payload}` and the design's `{seq, run_id, ts, type, payload}` (`lib/events.ts: parseFrame`). Every frame with a `run_id` becomes a line in that run's buffer (de-duplicated by `seq`, capped at 2,000). Cumulative usage is read from any payload that carries `tokens: {input, output}` / `usage: {input_tokens, output_tokens}` and `cost` / `cost_usd`.

Subscribed event names (`SUBSCRIBED_EVENTS`; EventSource only delivers names it listens for, unnamed frames go through `onmessage`, anything else is ignored):

- Log: `task.received`, `source.load`, `memory.recalled`, `search.completed`, `context.threshold`, `agent.selected`, `model.quota_exhausted`, `runtime.started`, `runtime.working`, `runtime.text`, `runtime.permission_denied`, `runtime.completed`, `tool.call`, `tool.result`, `chain.step_started`, `chain.step_completed`, `chain.critic_gate`, `swarm.started`, `swarm.worker_started`, `swarm.worker_completed`, `session.saved`.
- Lifecycle: `run.started` (sets the active run; invalidates runs, project), `run.completed` (clears it; invalidates runs, project, milestones, prompts, awaiting-input), `run.notice`, `interaction.requested` / `interaction.resolved` (store + interactions query), `awaiting.updated` / `awaiting.written` / `awaiting.cleared` (Inbox count + awaiting-input query), `milestone.updated` / `milestone.status_changed` / `milestone.blocker_added` / `milestone.blocker_resolved` (milestones, project, prompts), `reset` (refetch everything live).

`useLiveSync()` mirrors `GET /api/awaiting-input`, `GET /api/interactions` and `GET /api/runs` into the store, so the badge, the active run and the header pill are right on first load, not only after the next event.

## Design system and tokens

Components live in `src/ds/` under the names the design uses (Button, CodeChip, MonoText, CountBadge, StatusBadge, DataTable, KpiCard/KpiRow, PageHeader, NavItem/Sidebar, TrustNote, DemoBanner, ThemeToggle).

- `src/ds/tokens.css`: the colour, radius, shadow and font tokens, copied verbatim from the preview's `:root` and dark blocks. Change a token here, not in components.
- Fonts: Geist and Geist Mono come from `@fontsource/geist` and `@fontsource/geist-mono` (latin subset, weights 400/500/600 and 400/500), imported in `src/main.tsx` and bundled by Vite, so the console makes no external requests. Their SIL OFL 1.1 licences are in `public/licenses/` and ship in the build. The system font stack in `tokens.css` is the fallback.
- `src/ds/components.css`: the preview's class vocabulary (`.kpi-card`, `.status-badge--*`, `.milestone-column`, ...). Copy further sections from the preview as later slices need them.
- `src/ds/console.css`: the few additions the React app needs (link nav items, skip link, static lock pill).

Theme: with no choice the console follows `prefers-color-scheme`. The header's Theme button stamps `data-theme="light|dark"` on `<html>` and remembers it in `localStorage`. Fonts: Geist and Geist Mono from Google Fonts with system fallbacks, as in the preview. Animations are disabled under `prefers-reduced-motion`.
