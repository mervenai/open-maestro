# e3 Admin integration QA: `main` @ `4ce85b3` (#122–#127), 2026-12-07

Environment: macOS (Darwin 25.5.0), own demo console `uv run maestro --ui --demo --no-browser --ui-port 0 --no-memory`
(uv PID 34826 / python PID 34830, http://127.0.0.1:50164), Playwright Chromium from a local scratch directory. User demo PID 43883 untouched (still alive at end).
Zero tokens: scripted runtime only. Screenshots: captured locally, not committed.

## Results

| # | Check | Quoted observation | Result |
|---|---|---|---|
| 0 | Build hygiene | `npm ci && npm run build` → `✓ built in 253ms`; `git status --porcelain` → empty (static/ is gitignored: `.gitignore:21:/src/open_maestro/ui/static/`) | PASS |
| 1a | pytest | `1 failed, 3602 passed in 263.35s (0:04:23)` — `FAILED tests/test_check_wheel.py::test_real_wheel_when_built` | PASS* (env) |
| 1a' | wheel failure root cause | stale local `dist/open_maestro-4.3.0-py3-none-any.whl` (Dec 6 13:41, pre-#123): `FAIL required entries: missing .../dot-open-maestro/capabilities.yaml, .../mcp.json`. Fresh `uv build --out-dir <scratchpad>/dist` → `check_wheel: all checks passed` | not a code defect |
| 1b | vitest | `Test Files  45 passed (45)` / `Tests  454 passed (454)` | PASS |
| 1c | Playwright run 1 / run 2 | `51 passed (40.3s)` / `51 passed (39.1s)` | PASS, 0 flakes |
| 2.1 | Projects | row: `☆Acme Claims Portal (demo) demo live :50164 Design Blueprint 26% …`; console errors 0 | PASS |
| 2.2 | Dashboard | `OVERALL 26% 20 of 100 weight done · Design Blueprint at 40%`; meter `aria-valuenow` = `26`; `CURRENT / NEXT Design Blueprint Next: Build Planning`; errors 0 | PASS |
| 2.3 | Milestones | columns `8`, completed `2`, blocker `Blocker RR-2 Client has not confirmed staging DB access (owner: Acme IT) …`; errors 0 | PASS |
| 2.4 | Launch + confirm sheet | `Confirm launch Your approval before any code is written. Prompt design-001 …`; `lc-runtime`: `scripted enforced for every step: scripted/model per step`; run `01M968D1W9ZNXHP331SDF7MC6Y`; errors 0 | PASS |
| 2.5 | Live log | `27` log lines; first tool line `04:03:37.362 tool.call Read · file_path=docs/execution-plan-claims-intake.md`; verdict `WARN`; errors 0 | PASS |
| 2.6 | Inbox questions | link `Inbox 2 , 2 pending`; KPI `INBOX PENDING 2 questions waiting`; errors 0 | PASS |
| 2.7 | Rule / defer | POST body `{"answers":{"1":"REST with OpenAPI 3.1; GraphQL is out of scope for v1.","2":"DEFER"}}`; follow-up session `scripted-script` (same); Inbox 0; errors 0 | PASS |
| 2.8 | Gates critic + personas | `blind-reader pass … fidelity pass … quote-context skipped …`; decision 200 → `acknowledged · operator · ui · Today 04:03 — Mechanism mismatch tracked for design-005.`; errors 0 | PASS |
| 2.9 | Artifact diff | `Changes since run 01JDYN3V8F5Z… (Dec 5 09:18) · 000880a`; `+40 −0`; errors 0 | PASS |
| 2.10 | Mark complete | PATCH 200; toast `Design Blueprint marked complete · overall 35% · 2 of 3 exit criteria unverified`; completed cols `3`; errors 0 | PASS |
| 2.F | Final Dashboard | `OVERALL 35% 35 of 100 weight done`; `CURRENT / NEXT Build Planning Next: Implementation`; total console errors `{"main":0,"usage":0,"dash":0}` | PASS |
| 3.1 | /admin/models S1 card | `Default model none No default: the router chooses a model for each step. Pins every step: chain, critic and swarm, and bypasses the cost ceiling, prefer-local and quota skipping. …` | PASS |
| 3.2 | S2 headers | `["Model","Tier / cost","Routing order","Price in / out per M","Availability","Quota","Speed","API key",""]` | PASS |
| 3.3 | claude-haiku row | `Claude Haiku 4.5 claude-haiku anthropic claude-cli: claude-haiku-4-5-20251001 fast low 2 (project) runtime-reported available ok not measured — Edit` | PASS |
| 3.4 | 1440×900 no h-scroll | `{"scrollWidth":1440,"innerWidth":1440,"ok":true}` | PASS |
| 3.5 | card/table no overlap | card `{"x":232,"y":319.75,"width":1192,"height":215.03}`, table `{"x":233,"y":589.78,"width":1190,"height":2062.31}` → overlap `false` | PASS |
| 3.6 | S1 save → S2 refetch? | PATCH 200 (`"default_model":"claude-haiku" … "etag":"5c0b52e7…"`). Requests after: `["PATCH /api/console/settings","GET /api/models","GET /api/project"]`; GET /api/admin/models count `0`. Table marks default: `false` (row text unchanged) | INFO (see N-1) |
| 3.7 | S2 price edit | openai-gpt4o-mini input price `""`→`0.2`: PATCH 200, `Saved. Comments kept.`; requests `["PATCH /api/admin/capabilities/openai-gpt4o-mini","GET /api/admin/models","GET /api/models"]`; card still `claude-haiku · runtime claude-cli Saved in .open-maestro/console.yaml.` | PASS |
| 3.8 | 2nd S1 save after S2 edit | `{"status":200,"ifMatch":"\"5c0b52e7…dbcd\"", … "default_model":"claude-sonnet" … "stale":false}` — no drift | PASS |
| 3.9 | /admin/agents | `Agentic Coder Optimizer agentic-coder-optimizer … ops bundled agentic-coder-optimizer.md smart … can write` | PASS |
| 3.10 | /admin/sources + Sync now | `claude-mpm-skills skills https://github.com/bobmatnyc/claude-mpm-skills remote default never yes Sync now: disabled in demo`; button `{"label":"Sync now skills source claude-mpm-skills (disabled in demo)","disabled":true}` | PASS |
| 3.11 | /admin/mcp | `demo-http http none none Authorization (value hidden) https://example.invalid/…`; `demo-tracker stdio demo-tracker-mcp flags --api-key; 1 value hidden TRACKER_TOKEN (value hidden)` | PASS |
| 3.12 | /admin/usage | `default/design-blueprint 6 146,900 25,893 $1.10 8 of 8 $1.10 scripted` | PASS |
| 3.13 | secrets | `grep -c demo-secret-not-real` over settings/models/agents/sources/mcp/skills/usage GET bodies → all `0`; DOM count models/agents/sources/mcp/usage → `0` each | PASS |
| 4.1 | S1 save → Launch / Ask | before: `console default (scripted/claude-sonnet)`; save claude-opus-4-7 (200) then SPA nav: Launch `lc-model` → `console default (scripted/claude-opus-4-7)`, Ask `ask-model` → `console default (scripted/claude-opus-4-7)`; errors 0 | PASS |
| 4.2 | Run → Usage + Dashboard without reload | Usage before `Over the last 11 runs … Total $2.13`; after (same page, no reload) `Over the last 13 runs … default/design-blueprint 6 146,900 25,893 $1.10 … Total $2.50`. Dashboard before `Design Blueprint 4 runs $0.73 … All runs $2.13 scripted · 419,240 tokens`; after `Design Blueprint 6 runs $1.10 … All runs $2.50 scripted · 478,603 tokens` | PASS |
| 4.3 | Clear quota | `{"status":200,"body":"{\"cleared\":[]}"}`; requests `["POST /api/admin/quota/clear","GET /api/admin/models"]`; card `claude-sonnet · runtime claude-cli`; 21 rows; errors 0 | PASS |
| 5.1 | openapi drift | `dump_openapi.py <scratchpad>/openapi.json` + `diff -q` vs `docs/api/openapi.json` → `NO DRIFT (byte-identical)` (CI mode writes in place + git diff; run out-of-tree to stay read-only) | PASS |
| 5.2 | gen:api | `🚀 ../docs/api/openapi.json → src/api/schema.d.ts`; `git status --porcelain ui/src/api` → `[]` | PASS |
| 5.3 | admin paths | `['/api/admin/agents', '/api/admin/capabilities/{model_id}', '/api/admin/mcp', '/api/admin/models', '/api/admin/quota/clear', '/api/admin/skills', '/api/admin/sources', '/api/admin/sources/{kind}/{name}/sync', '/api/console/settings', '/api/usage']` | PASS |
| 5.4 | sentinels | contract.py: `1175 e3-S1 / 1223 end`, `1225 e3-S2 / 1355 end`, `1357 e3-S3 / 1503 end`, `1505 e3-S4 / 1580 end` → open 4 end 4. events.ts: open 8 end 8 (two regions, lines 68–86 events arrays, 123–134 `invalidationsFor`, each S1→S4). contract.test.ts: open 8 end 8 (37–60, 323–361, each S1→S4). mock/server.mjs and test/routesRuns.ts: 4/4 S1→S4 | PASS (see N-3) |
| 6 | error paths | S1: `HTTP 428 precondition_required`; `HTTP 409 {"error":"drift","detail":"console.yaml changed since it was read; reload and try again."}`; `HTTP 422 unknown_pin`; `HTTP 422 invalid_request … default_model Field required`. S2: `HTTP 428 precondition_required` (capabilities.yaml); `HTTP 409 {"error":"drift","detail":"capabilities.yaml changed since it was read; …"}`; `HTTP 422 relative_cost Input should be a valid number`; `HTTP 422 field_not_editable … read-only for claude-haiku`; unknown id `HTTP 404 unknown_model`. S4: `group_by=bogus` → `HTTP 422 {"error":"invalid_group_by", …}`; `since=notadate` → `HTTP 422 invalid_usage_since`. S3 sync → `HTTP 409 disabled_in_demo`. No 500 | PASS |
| 7.1 | git porcelain at end | empty (`porcelain-empty=yes`) after build, both Playwright runs, gen:api, uv build | PASS |
| 7.2 | ~/.open-maestro | `diff` of `ls` and `ls -la` before/after → `unchanged` (sizes+mtimes). Demo used `<tmp>/maestro-demo-*/home/.open-maestro` | PASS |
| 8 | teardown | SIGINT to 34830; `kill -0 34830 exit=1`, `kill -0 34826 exit=1`; demo temp dir `No such file or directory`; int-demo.log removed. PID 43883 still running | PASS |

## Flakes
None: both Playwright runs `51 passed`, no retries, no skips.

## Integration defects
No integration defects found (no 500s, no console errors, no stale-etag drift across S1/S2, no layout collision, walkthrough intact, contract in sync).

Notes (not blocking):
- N-1 (Info): an S1 save does not refetch `GET /api/admin/models`, and the table has no default marker. Nothing in the table depends on the default, so no stale data. If the table is meant to show the default, that is a missing feature, not a regression.
- N-2 (Low UX, demo only): on the same page the S1 dropdown lists `openai-gpt4o · openai-sdk` with no unavailable mark (`/api/models` → `('openai-gpt4o', True, None)`, scripted demo serves any model, DN-e3.1), while the S2 table directly below says `unavailable: OPENAI_API_KEY is not set …`. Intended, but the two can confuse a presenter.
- N-3 (Info): events.ts and contract.test.ts each have two sentinel regions (8 markers), in S1→S4 order each time. This matches plan §3.2 (events array + `invalidationsFor` case block) and is not drift.
- N-4 (Env): `test_real_wheel_when_built` fails only because of a stale local `dist/` wheel built before #123. Rebuilding (`npm run build && uv build`) fixes it. CI builds fresh.
- Also seen: the Usage "PRICED" column counts steps, not runs (`4` runs, `5 of 5` priced). This is in S4 itself, not an integration issue.
- One failure screenshot (captured locally, not committed) comes from my first admin script, which looked for `Select design-001` after step 10 had already completed that milestone. That was a test-script mistake; the re-run (admin2) used the first available prompt (`build-001`).
