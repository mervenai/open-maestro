# Hub mode: can one `maestro --ui` serve several projects, and should it?

Date: 2026-12-06 · Base: `main` @ `2ae7add` · Status: **Proposed** (go/no-go below; the PM records the decision as a D-n row in the design doc, MAE-297 AC2) · Story: MAE-297 (e3 S5, DN-e3.9, X-7, OQ-e3-7)

Related docs: `docs/build-plan-e3-admin.md` §S5 and DN-e3.9 (this file is the `docs/findings/hub-mode-investigation.md` that MAE-297/AC1 and X-7 name) · `docs/traceability-e3-admin.md` (MAE-297/AC1, AC2, X-7) · `docs/findings/e3-admin-research-2026-12-06.md` §F · `docs/ui-operator-console-design-2026-11-26.md` §7.3 and D-5 · `docs/build-plan-e1-console-mvp.md` OQ-e1-2 · stories MAE-119, MAE-172, MAE-173, MAE-283.

Method: read-only. Code is cited as `path:line` under `src/open_maestro/` unless the path starts with `tests/`, `ui/src/` or `docs/`. Nothing was run except `grep`, plus a read-only parse of the operator's `~/.open-maestro/projects.yaml` and `ui-servers.yaml` (not edited). I did not measure per-process memory: starting a console against the real HOME would write to the registry, and the sandbox refused a redirected HOME. Memory is therefore not quantified anywhere below.

## Context

D-5 says one project per process because of the `Path.cwd()` call sites and the singleton bus (`docs/ui-operator-console-design-2026-11-26.md:316`, §7.3 at `:146-148`). When that was written there were 80 sites; there are now 92 in code. The Projects picker (MAE-119) works around D-5. It reuses a live console listed in `~/.open-maestro/ui-servers.yaml`, or it spawns `maestro --ui --no-browser --ui-port 0` with `cwd=<project>` (`ui/consoles.py:1-9`, `ui/routes/projects.py:78-113`). This doc answers two questions: can one process serve several projects, and should it?

## Finding 1: the `Path.cwd()` census (92 in code)

Command: `grep -rn 'Path.cwd()' src/ | wc -l` prints **94**. Two of those are docstrings (`orchestrator/pm.py:114`, `ui/routes/todos.py:5`), so there are **92 call sites in code** across 20 files. The tests contain 10 more (7 files). Per-file counts are in the Appendix.

The grep undercounts how much depends on the process cwd. Three further dependencies are invisible to it:
- `os.getcwd()` at `runtime/claude_settings.py:126` (Claude settings scope) and `mcp/server.py:65` (MCP server project root, which `MAESTRO_PROJECT_ROOT` overrides).
- **Agent subprocesses inherit the process cwd.** `AgentConfig.cwd` defaults to `None` (`runtime/base.py:152`), and no orchestrator or turn code sets it (no assignment under `orchestrator/`, `turns/` or `agents/`). `ClaudeCLIRuntime._cwd_for` documents that "None means the parent process's cwd" (`runtime/claude_cli.py:452-456`). The same pattern is in `kimi_cli.py:248,414`, `claude_sdk.py:142` and `openai_sdk.py:742`. So every agent edits files in whatever directory the console process happens to be in.
- An import-time default: `_DashboardHandler.project_path: Path = Path.cwd()` (`milestones/server.py:24`) is a class attribute, so it is evaluated once when the module is imported.

Every one of the 92 sites means "the project root" except one. `ui/demo/__init__.py:321` saves the cwd so it can restore it after `os.chdir(project.root)` (`:335-339`). No site uses cwd for temporary files or for git operations on HOME. The git calls (`critic_mod.snapshot_head`, `detect_source_changes`) run against the project repository.

| Subsystem (files) | Sites | What cwd means | Hub needs `project_root`? | Refactor size | Test surface (files touching the module) |
|---|---|---|---|---|---|
| cli: `cli.py`, `interactive.py` | 15 + 25 = 40 | The project the REPL or one-shot run is working on (milestones, run lock, memory, history, agents dir) | Only `interactive.py:1628` (`_resolve_agent_tiers`, which the console calls at `ui/bootstrap.py:99,104`). The REPL and one-shot CLI stay single-project. | S on the console path; L to convert all 40 (not needed) | 18 (`cli`), 7 (`interactive`) |
| orchestrator: `pm.py`, `chain.py`, `swarm.py` | 21 + 7 + 7 = 35 | Project root, including the critic/review git baselines (`pm.py:864-1043`, `chain.py:911-948`, `swarm.py:684-850`) and `deep_review(project_path=Path.cwd())` (`pm.py:1941`) | Yes. `ProjectManager` is built without a root (`turns/service.py:580-590`). `ChainRunner` already has `self.project_root or Path.cwd()` (`chain.py:474,538,642,881`), but its critic snapshots ignore that and call `Path.cwd()` directly (`chain.py:911-912,948`). | **L** | 22 (pm), 19 (chain), 6 (swarm) |
| review | 0 direct; the ~16 critic/review sites above are counted under orchestrator | `review/` takes a path argument | Covered by orchestrator | (in orchestrator) | — |
| runtime: `scripted.py:648`, `kimi_acp.py:384`, `tools.py:216`, plus the implicit subprocess cwd above | 3 (+2 `os.getcwd`, +5 runtimes that inherit cwd) | The agent's working directory | Yes. `AgentConfig.cwd` must be set for every call. | **M** | 16 |
| config, agents, mcp: `config/models.py:199`, `config/capabilities.py:525`, `agents/loader.py:46`, `mcp/config.py:36-41` | 1 + 1 + 1 + 4 = 7 | The project tier of config discovery | Yes. Today `load_mcp_config` and the agent tiers are resolved once at console start (`ui/bootstrap.py:104,178`). | S–M | 10, 11, 8 |
| milestones: `milestones/server.py:24`, `dashboard_server/store.py:22` | 2 | Project root (import-time and default argument) | Yes | S | 2 |
| stores: `session/store.py:68`, `todos/store.py:99` | 2 | Default project data directory | Yes (callers would pass a root) | S | 18, 2 |
| ui: `ui/launch.py:212`, `ui/registry.py:213`, `ui/demo/__init__.py:321` | 3 | Entry seam (`_serve(args, Path.cwd().resolve())`), a fallback default, and the demo's save/restore | `launch.py:212` is the only seam a `--project` flag needs | S | 13 |
| turns, memory, sources | 0 | `turns/service.py:215-237` and `ui/runs.py:265` already take `project_root`. Memory clients get `project_root` from their callers. Sources live in HOME (`sources/config.py:53,77`). | Already threaded, or HOME-scoped | — | — |
| tests | 10 in 7 files | Fixtures and assertions | The autouse fixture sets cwd to the project for every test (`tests/conftest.py:20-40`, `monkeypatch.chdir(tmp_path)`), and 32 test files call `chdir`, so the suite would not catch a missed site. A hub would need tests where cwd is not the project. | M | 2098 test functions in 128 files run under the fixture |

## Finding 2: process-wide state

| State | Where | Does a hub need one per project? | What breaks today if two projects share it |
|---|---|---|---|
| `EventBus` singleton (`__new__`) | `events/bus.py:30-39`; 18 `EventBus()` call sites in 14 `src` files (21 matches less 3 in docstrings); 15 test files reset `EventBus._instance` | Yes, or every event needs a project tag | `EventFeed` subscribes to `"*"` with no project filter (`ui/sse.py:103-113`), so project A's SSE stream would show project B's events. Run records and usage meters filter by `run_id` and would stay correct (`turns/records.py:634-636`, `turns/usage_meter.py:92-94`). Events emitted outside a run have no `run_id` and would reach every project: `todo.updated` (`ui/routes/todos.py:130`) and milestone events (`ui/routes/milestones.py:568`). |
| Quota circuit breaker `_exhausted: set[str]` | `runtime/quota.py:31`, written by `pm.py:503`, `chain.py:1192`, `review/blueprint.py:919` | Keyed by model or credential, so sharing it is arguably correct (one account) | A quota hit in project A disables that model in project B. That is right when both use the same key and wrong when one project overrides the key in its own `.open-maestro/models.yaml` (`config/models.py:199`). |
| Agent registry, loaded once | `ui/bootstrap.py:93-112`, kept in `ConsoleContext.registry` (`:67`) | Yes. The project tier is `<cwd>/.open-maestro/agents` (`interactive.py:1628`). | Project B's turns would use project A's project agents. |
| MCP servers, resolved once | `ui/bootstrap.py:178` → `mcp/config.py:36-41` | Yes | B's turns would get A's `mcp.json` servers. |
| `ConsoleContext` | `ui/bootstrap.py:55-78` (root, settings, registry, memory, session store, bus, defaults) | Yes. It is the natural per-project unit. | — (it is per-process by construction) |
| `app.state` wiring | `ui/app.py:33-36` (`console`, `feed`, `webio`, `runs`), `:165-167` (`project_root`, `auth`, `projects_open_lock`); 10 of the 16 route modules read it | Per-project `feed`, `webio`, `runs` and `project_root` | Every route reads a single `project_root` and a single `console`. |
| SSE ring buffer | `ui/sse.py:42` (`BUFFER_SIZE = 2000`), `:105` | Per project | A reconnect with `since=` would replay the other project's frames. |
| `RunLock` | `turns/lock.py:168-176`, `<root>/.open-maestro/run.lock` | Already per project (file under the root) | Nothing; this works across processes today. `RunManager` allows one active run per console (`ui/runs.py:267,543`), so a hub would need one `RunManager` per project. |
| `AuthState` (token, cookie per port) | `ui/auth.py:71-76,98-115,126-137` | Shared in a hub | The cookie's scope would become "every registered project" (Finding 4). |
| Process cwd and `os.environ` | The implicit subprocess cwd (Finding 1); the demo patches `HOME` and calls `chdir` for the whole process (`ui/demo/__init__.py:320-339`) | Cannot be per-project in one process | You cannot `chdir` per request on a shared asyncio loop. |
| Module caches | `ui/data_handling.py:129` `lru_cache` `_runtime_for_unlisted_model` ("fixed for a console's lifetime"); `runtime/scripted.py:367` `_CURSORS` (by script path), `:398` (by path and mtime); `orchestrator/critic.py:82` `_MTIME_SNAPSHOTS` (keyed by project path); `ui/routes/milestones.py:148` `_PRODUCERS_CACHE` (key includes `plan.project_id`, `:171-173`); `review/personas.py:45` (static); `runtime/claude_version.py:17,36` (CLI version); `runtime/kimi_cli.py:62` `_RESUME_BROKEN`; `runtime/claude_cli.py:181` pending emits | Only the first one, if model mapping becomes project-scoped. The rest are keyed safely or are genuinely global. | Low risk. A hot-switch should call `cache_clear()` on `_runtime_for_unlisted_model` and `scripted.reset_cursors()`. |

## Finding 3: the current workaround, as the operator sees it

How it works:
- **Registry.** `ProjectRegistry` stores `{id, name, path, last_opened, pinned}` in `~/.open-maestro/projects.yaml` with atomic writes. A corrupt file is moved to `.bak` (`ui/registry.py:88-205`). The id is a slug plus 8 hex characters of `sha256(path)` (`:60-67`). The open route looks entries up by **exact id** (`ui/routes/projects.py:39-41`) and never joins an id into a path, so there is no traversal through the id today.
- **Servers.** Each console upserts `{pid, port, path, started}` into `ui-servers.yaml` (mode 0600, no token stored) and removes it on exit (`ui/launch.py:108-140`). `live_servers()` prunes dead pids but trusts any live pid (`ui/consoles.py:50-69`); that is MAE-172.
- **Ports and tokens.** Ports are OS-assigned (`--ui-port 0`, `ui/consoles.py:108`; `ui/launch.py:234-235`). Each spawn gets a fresh token through `OPEN_MAESTRO_UI_TOKEN`, never through argv (`ui/consoles.py:130-131`). The token is single-use (`ui/auth.py:126-137`), and each port has its own cookie name `om_session_<port>` (`:71-76`).

What is wrong with it, concretely:
1. **One tab and one origin per project.** "Open" calls `window.open(r.url, "_blank", "noopener")` (`ui/src/screens/Projects.tsx:59`). With five projects the operator has five tabs on five ports and five cookies.
2. **Reused consoles can lock the operator out.** `mode: "existing"` returns a bare URL with no token (`ui/routes/projects.py:99-101`). That works only if this browser already holds the cookie for that port. Otherwise the result is a 401, and the documented remedy is "stop that console and open the project again" (`:7-11`; OQ-e1-2 is still open, `docs/build-plan-e1-console-mvp.md:351`). The UI has no Stop control: no route kills a console (grep of `ui/routes/*.py`, `ui/app.py`).
3. **Orphan processes.** Children are detached with `start_new_session=True` (`ui/consoles.py:143`), so they outlive the picker's console and its terminal. Nothing in the UI lists them or stops them.
4. **Spawned consoles ignore the parent's flags.** The child argv is fixed (`ui/consoles.py:100-108`), and only the environment is inherited (`:130`). `--critic-blocking` is re-applied through `MAESTRO_CRITIC_BLOCKING` (`ui/bootstrap.py:179-182`), but `--skip-sync`, `--no-memory`, `--model`, `--runtime` and `--agents-dir` are dropped. So every picker-spawned console runs a network source sync and **enables memory**. MAE-283 found that memory sync writes `permalink:` front-matter into a client's tracked files.
5. **Spawn timeout against blocking start-up.** Source sync and memory set-up run before the socket is bound (`ui/launch.py:228-230`), and the parent waits 10 s for the console line (`ui/consoles.py:33`). On a slow network the result is a 504 `spawn_timeout`, and the parent terminates the child (`:176-179`).
6. **N processes.** Each process loads its own agents, memory client and uvicorn. I did not measure the RSS cost (see Method).
7. **Registry hygiene.** The operator's `projects.yaml` today has **47 entries: 6 with paths that no longer exist** (four `acme-uat` copies under scratchpad and `T/tmp.*`, plus `pytest-of-jj/pytest-1518/test_probe0` and `pytest-1519/test_space0`). **46 of the 47 are under `/private/tmp` or `/private/var/folders`**; the only real project is `~/dev/demo/acme-claims`. The suite isolates HOME (`tests/conftest.py:34-35`), and no `tests/` function is named `test_probe` or `test_space`, so I could not trace where the two pytest entries came from. `list()` marks missing paths (`ui/registry.py:108-111`) but nothing removes them. `ProjectRegistry.remove()` exists (`:139-149`) but nothing calls it: there is no route and no CLI command (grep for `ProjectRegistry` users: `ui/init.py:57`, `ui/routes/projects.py` only). Every console start registers its project once it has a plan (`ui/launch.py:241`, `ui/registry.py:208-218`), so throwaway QA directories pile up. `ui-servers.yaml` is currently `servers: []`.

**MAE-172** (verify a reused server). Whatever option is chosen, this is needed whenever more than one process exists (options A, B and C below). It also has a gap: `GET /api/health` returns only `{status, version}` (`ui/routes/project.py:63-68`). It can show that the server is a Maestro console, but not that it is the console **for this path**. A recycled port held by another project's console would pass. MAE-172's check should compare a non-secret project identity, such as the `registry_id` that `/api/project` already returns (`:71-75`), or a `/api/health` field that carries it.

**MAE-173** (redact the bare token in spawn errors). `_log_tail` redacts only the `#t=` form (`ui/consoles.py:36,111-119`). The risk exists exactly as long as the picker spawns children: options A, B and C. Option D removes spawning, and MAE-173 with it. It is a small fix and should land regardless.

## Finding 4: options

| | A. Process-per-project, polish the picker | B. A `--project` flag | C. Hub-lite: one process, one active project, hot-switch | D. True multi-tenant hub |
|---|---|---|---|---|
| What | Registry pruning and "Forget"; MAE-172 with an identity check; MAE-173; pass `--skip-sync` and `--no-memory` through to children; a Stop button; optionally one front-door port that redirects | `maestro --ui --project <path>` resolves the path, then `os.chdir`s before `_serve` (`ui/launch.py:212`). Spawn passes the flag instead of relying only on `cwd=`. | A switch route refuses while a run is active or queued (`ui/runs.py:543`), then runs `close_console(app)` (`ui/app.py:39-50`), `os.chdir(new)`, `build_console_context`, `_attach_console`, resets `app.state.project_root`, clears the caches, and the SPA does a full reload | Thread `project_root` through all 92 sites plus the 7 implicit ones; one bus, feed, `RunManager`, registry and MCP config per project; `/p/{id}/api/...` routing; SPA routing |
| Files touched | about 6 src (`ui/registry.py`, `ui/consoles.py`, `ui/routes/projects.py`, `ui/routes/project.py`, `ui/contract.py`, `cli.py`) plus 1–2 SPA (`Projects.tsx`) | 2 (`cli.py`, `ui/launch.py`), +1 if spawn uses it | about 6 src (`ui/app.py`, `ui/launch.py`, a new route, `ui/routes/projects.py`, `ui/data_handling.py`, `milestones/server.py`) plus 2–3 SPA | about 20 (cwd) + 7 (runtimes) + `events/bus.py` + 10 route modules + bootstrap/app/sse/runs + most of the SPA's ~29 screens: **45 or more** |
| Effort | S–M (M with the front door) | S | M | L–XL (more than one epic) |
| Tests at risk | `tests/test_ui_projects.py`, `tests/test_project_registry.py`, `tests/test_cli_ui.py` (pinned argv) | `tests/test_cli_ui.py` | New switch tests. Low regression risk because the existing code still sees `cwd == root`. | Almost every file under the autouse `chdir`; the 15 files that reset the bus; 2098 test functions need a cwd ≠ root variant to prove the threading |
| Security | Unchanged (one token per console). The front door needs an OQ-e1-2 handoff: either store tokens in `ui-servers.yaml` (mode 0600) or have the child accept a loopback one-time code. Do not proxy: `Host` is pinned per port (`ui/auth.py:103-105`). | None new. Resolve the path and require `is_dir`. | One cookie now reaches **every registered project**. The switch target must be a registry id looked up exactly (as at `ui/routes/projects.py:39-41`), never a client-supplied path. Refuse uninitialised and missing paths. A half-failed switch must not leave cwd and the context out of step (re-check `app.state.project_root == Path.cwd()` on every request). | Same token scope. Every route gains a project id to validate. Cross-project event leakage (Finding 2) becomes a confidentiality bug. |
| Demo impact | None. The demo runs with a temporary HOME (`ui/demo/__init__.py:320-333`), so its picker lists only itself. | None | Switching must be disabled under `--demo`, because the demo patches HOME and calls `chdir` for the whole process (`:330-339`) | Demo has to be redone as one project among several |
| Main risk | The front door grows into a proxy | Small; it changes nothing about D-5 | `os.chdir` while detached tasks are still running (`runtime/claude_cli.py:181`, memory subprocesses); a stale SPA cache if the reload is skipped | The hidden-cwd class of bug (Finding 1): the suite cannot see a missed site |

## Finding 5: the smallest useful step (filed as Backlog story MAE-300)

**Summary as drafted** (MAE-300 in `docs/maestro-user-stories.csv` is authoritative and adds a fourth AC: the MAE-172 identity check on `/api/health`). Projects picker: forget missing projects, and keep spawned consoles as safe as their parent. As an operator, I want the Projects list to drop entries whose directory is gone, and I want consoles opened from the picker to inherit `--no-memory` and `--skip-sync` from the console I opened them from. Then the list shows only real projects (today it shows 47 entries, 6 of them dead), and a picker-spawned console never turns on memory sync on a client repository (MAE-283) or times out on a network sync (`ui/consoles.py:33,100-108`; MAE-297 Finding 3).

**AC (Given/When/Then).**
- Given a registry entry whose path does not exist, When the operator clicks "Forget" on it in Projects (a new authenticated `DELETE /api/projects/{id}` that calls `ProjectRegistry.remove`), Then the entry is gone from `projects.yaml` and from the list. An unknown id returns 404 `unknown_project`. The id is only ever looked up in the registry, never used as a path.
- Given at least one missing entry, When the operator clicks "Remove missing", Then every entry with `missing: true` is removed and no other entry changes.
- Given a console started with `--no-memory` and `--skip-sync`, When it spawns a console for another project, Then the child runs with memory off and sync skipped, passed by flag or environment and never through a token-bearing argv. `tests/test_ui_projects.py` asserts the child's argv and environment.
- Then `uv run pytest tests/test_ui_projects.py tests/test_project_registry.py -q` passes, and no source file outside `ui/` and `ui/src/` changes.

## Appendix: `Path.cwd()` inventory by file (code sites; command and docstring exclusions in Finding 1)

| File | Sites | Lines | Group |
|---|---|---|---|
| `interactive.py` | 25 | 397, 400, 403, 415, 419, 470, 488, 500, 552, 558, 561, 571, 625, 628, 631, 634, 637, 1245, 1428, 1432, 1454, 1495, 1499, 1507, 1628 | cli |
| `orchestrator/pm.py` | 21 (+1 docstring :114) | 119, 386, 459, 460, 670, 834, 864, 865, 867, 899, 939, 943, 1002, 1020, 1042, 1043, 1075, 1276, 1461, 1879, 1941 | orchestrator / review |
| `cli.py` | 15 | 91, 642, 725, 726, 730, 749, 768, 801, 816, 1071, 1075, 1138, 1155, 1157, 1160 | cli |
| `orchestrator/chain.py` | 7 | 474, 538, 642, 881 (fallbacks); 911, 912, 948 (bare) | orchestrator / review |
| `orchestrator/swarm.py` | 7 | 95, 373, 374, 564, 684, 685, 850 | orchestrator / review |
| `mcp/config.py` | 4 | 36, 37, 40, 41 | config |
| `config/models.py` | 1 | 199 | config |
| `config/capabilities.py` | 1 | 525 | config |
| `agents/loader.py` | 1 | 46 | config |
| `runtime/scripted.py` | 1 | 648 | runtime |
| `runtime/kimi_acp.py` | 1 | 384 | runtime |
| `runtime/tools.py` | 1 | 216 | runtime |
| `session/store.py` | 1 | 68 | stores |
| `todos/store.py` | 1 | 99 | stores |
| `milestones/server.py` | 1 | 24 (import time) | milestones |
| `dashboard_server/store.py` | 1 | 22 | milestones |
| `ui/launch.py` | 1 | 212 | ui (entry seam) |
| `ui/registry.py` | 1 | 213 | ui |
| `ui/demo/__init__.py` | 1 | 321 (save/restore, not root) | ui |
| `ui/routes/todos.py` | 0 (+1 docstring :5) | — | — |
| **Total** | **92** (94 with docstrings) | | |
| tests | 10 | `conftest.py` 1, `test_demo_mode.py` 3, `test_pm.py` 2, `test_artifact_diff.py`, `test_interactive.py`, `test_operator_io.py`, `test_pm_critic_events.py` 1 each | tests |

## Recommendation

**No-go** for an in-process hub (options C and D) in Phase 4. **Go** for option A without the front door, plus option B, as small Backlog work: the Finding 5 story, MAE-172 with the identity check, MAE-173, and an optional `--project` flag.

Rationale. A true hub is an epic-sized refactor. It has to change 92 explicit sites, 7 implicit cwd dependencies (agent subprocesses run in the process cwd) and a singleton bus whose SSE feed has no project filter. The test suite cannot catch a missed site, because every test runs with cwd equal to the project (`tests/conftest.py:40`). The failure mode is an agent editing the wrong client's repository, or one project's events reaching another project's tab. In exchange, the operator saves some tabs and processes, a cost nobody has measured. Hub-lite is feasible, because `close_console` and `_attach_console` already exist, but it widens the cookie to every registered project, and it buys little over a picker that reuses consoles reliably. The operator pain that is actually documented (dead entries, lock-outs on reused consoles, spawned consoles ignoring `--no-memory` and `--skip-sync`, orphans with no Stop control) is in the picker, and fixing it takes small, testable changes that leave D-5 unchanged. Revisit only on a measured trigger: an operator routinely runs more than about 5 projects at once, or per-process memory turns out to matter on the target machine.

**D-5 wording to adopt:** "D-5 (reaffirmed 2026-12-06, MAE-297): One project per console process. The code assumes the process cwd is the project (92 `Path.cwd()` sites, agent subprocesses inherit cwd, a process-wide `EventBus` and quota set, and an agent registry and MCP config loaded once). The Projects picker is the multi-project surface: it reuses a verified live console (MAE-172) or spawns one that inherits the parent's safety flags. An in-process hub is not planned. Reopen with a new decision only if the per-process cost is measured as a problem or an operator routinely needs more than 5 concurrent projects."
