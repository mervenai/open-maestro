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

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Vite dev server with the `/api` proxy |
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
  events.ts           useEventStream(): /api/events; no-op until the backend serves it
  api/                client.ts (fetch wrapper, ApiError), queries.ts (TanStack hooks), types.ts
  state/store.ts      Zustand: session, active run, pending interactions, stream status
  lib/milestones.ts   pure derivations (summary normalization, current/next, awaiting items)
  layout/Shell.tsx    sidebar, header, lock pill, demo banner
  ds/                 design system (below)
  screens/            Dashboard, Milestones, NotInitialized, Planned, SessionExpired
  test/               fixtures, fetch mock, setup
```

## Design system and tokens

Components live in `src/ds/` under the names the design uses (Button, CodeChip, MonoText, CountBadge, StatusBadge, DataTable, KpiCard/KpiRow, PageHeader, NavItem/Sidebar, TrustNote, DemoBanner, ThemeToggle).

- `src/ds/tokens.css`: the colour, radius, shadow and font tokens, copied verbatim from the preview's `:root` and dark blocks. Change a token here, not in components.
- Fonts: Geist and Geist Mono come from `@fontsource/geist` and `@fontsource/geist-mono` (latin subset, weights 400/500/600 and 400/500), imported in `src/main.tsx` and bundled by Vite, so the console makes no external requests. Their SIL OFL 1.1 licences are in `public/licenses/` and ship in the build. The system font stack in `tokens.css` is the fallback.
- `src/ds/components.css`: the preview's class vocabulary (`.kpi-card`, `.status-badge--*`, `.milestone-column`, ...). Copy further sections from the preview as later slices need them.
- `src/ds/console.css`: the few additions the React app needs (link nav items, skip link, static lock pill).

Theme: with no choice the console follows `prefers-color-scheme`. The header's Theme button stamps `data-theme="light|dark"` on `<html>` and remembers it in `localStorage`. Fonts: Geist and Geist Mono from Google Fonts with system fallbacks, as in the preview. Animations are disabled under `prefers-reduced-motion`.
