# e2 Gates & Review Build Plan

- **Date:** 2026-12-01
- **Status:** Draft (decisions DN-e2-1..15 pending the user, via the PM)
- **Epic / milestone:** `e2-gates-review` / `build-planning` (playbook prompt `build-001`; the matrix is `build-002`)
- **Baseline:** `main` at `800d030` (v4.0.0, Phase 1 / e1 complete; QA in `docs/qa/e1-console-mvp-test-report.md`, scan in `docs/security/scan-report-e1-2026-12-01.md`, retro in `docs/findings/e1-console-mvp-retrospective-2026-12-01.md`)
- **Related:** `docs/ui-operator-console-design-2026-11-26.md` (design v0.4.2: §5.2, §6, §9, §11 Phase 2, §12, §13.1), `docs/build-plan-operator-console-2026-11-27.md` (§7 e2 milestones and story rows), `docs/traceability-e2-gates-review.md` (build-002), `docs/build-plan-e1-console-mvp.md` (format and conventions), `docs/prototypes/operator-console-preview.html` (`vGates`, `vDiff`, `vTodos`: the visual-fidelity target), `docs/playbooks/internal-engineering.yaml`, `docs/maestro-user-stories.csv`

---

## 1. Context and objective

e1 shipped the local console: `maestro --ui` serves a React SPA over FastAPI with token auth, the milestone board (blockers included, #50), playbook Launch, the SSE run log, the Inbox, `WebIO` mid-turn interactions and the scripted demo. Phase 2 of the design (§11) adds the governance layer the demo audience and engineer reviewers asked for: critic verdicts with acknowledge/override, an opt-in blocking critic, persona reviews with their GateLedger status, a view-only artifact diff, and project housekeeping (todos and memory notes).

What exists on `main` that e2 builds on (verified at `800d030`):

| Seam | Where | State |
|---|---|---|
| Chain critic gate | `src/open_maestro/orchestrator/chain.py:625-709` (`_run_critic_pass`; emit at **:697**, not :711 as design §4/§5.2 cite) | Advisory. Emits `chain.critic_gate {verdict, step_agent, files}` with **no findings**; sets `critic_verdict` on the step result, but `ChainExecutor._synthesize` (:791) builds fresh metadata and **drops it**, so a chained run's record has `critic_verdict: null`. |
| Single-turn code critic | `orchestrator/pm.py:743-765`, `_run_critic_pass` :1325 | Advisory; sets `result.metadata["critic_verdict"]`; **emits no event**. Skipped when the turn ran as a chain. |
| Artifact critic | `orchestrator/pm.py:766-781`, `_run_artifact_critic_pass` :1393 | Sets `artifact_critic_verdict`; writes `docs/reviews/artifact-critic-<stamp>.md`; **emits no event**. |
| Swarm aggregate critic | `orchestrator/swarm.py:915-971` | Returns text only: no metadata, no event. |
| Verdict parsing | `orchestrator/critic.py:372` (`APPROVE\|WARN\|BLOCK`), `extract_findings` :378 (first 6 table rows) | The critic says `APPROVE`; design D-8, Appendix B and the demo script say `PASS`. |
| Kill switch | `--no-critic-gate` → `MAESTRO_CRITIC_GATE=off` (`cli.py:221`, `:609`); `ProjectManager.critic_gate` (`pm.py:178`) | No blocking mode exists. |
| OperatorIO | `turns/io.py` (`confirm` → `bool \| None`; `None` = Esc) | `TurnService` holds `self.io` (`turns/service.py:179`) but does not pass it to `ProjectManager`/`ChainExecutor`. `TerminalRenderer` must never prompt inside the agent run (`interactive.py:970-976`). |
| WebIO | `ui/webio.py` (30-minute timeout, `interaction.requested`) | Any key works; `critic.gate` needs no WebIO change. |
| Run records | `turns/records.py:94-125` (`critic_verdict: str \| None`), `RunRecorder._on_event` :340 | Records `agent.selected` and `runtime.permission_denied`; ignores `chain.critic_gate` beyond the NDJSON log. |
| GateLedger | `review/gate.py:120` (append-only, keyed by the doc's sha256[:16]; gate names limited to `THRESHOLDS`; `_append` :137 is not atomic) | `PROFILES["deep-review"]` = blind-reader, fidelity, quote-context. |
| Persona reviews | `review/blueprint.py:514` (`deep_review`), `_persist_persona_reports` :638 → `.open-maestro/reviews/<doc-stem>-<sha16>/<persona>.md` (:651) | Runs 3 persona agents on frontier models outside `TurnService` (no run lock, no run record). |
| Milestone gate | `review/blueprint.py:674` (`milestone_review_problems`); `ui/routes/milestones.py:215` (`artifact_check_failed`, `review_gate_failed` 409) | Shipped in #50. |
| Non-git change detection | `orchestrator/critic.py:191-258` (in-memory mtime snapshot, per process, re-seeded every turn) | Not a durable diff base. |
| Todos | `todos/store.py` (`.open-maestro/todos.json`; `save` :47 is a plain overwrite; defaults to `Path.cwd()`) | REPL `/todo` only. |
| Memory | `memory/basic_memory_client.py` (`recall` :140 returns text only; `store` :179; `is_initialized` :99 blocks), `ConsoleContext.memory` (`ui/bootstrap.py:65`, `open_memory` :110) | Console holds a client; no routes. |
| Demo | `ui/demo/__init__.py` (temp copy, **not a git repo**; critic gate off; chain/swarm forced off in `ui/runs.py:340-345`); `ui/demo/script.yaml` design-001 turn emits a scripted `chain.critic_gate` WARN with `findings: [{loc, text}]`, `critic: artifact-critic`, `mode: advisory` | Fixture ships pass ledgers (`gates/b66aac51b92a6895.json` = the `rulings` turn's blueprint bytes; `8655c7e4fac0c8da` = `intake-api-contract-v0.md`; `cdb6832608134e75` = `template-spec.md`) but **no `reviews/` reports** (retro §4 "Not produced"). |
| Frontend | `ui/src/screens/RunDetail.tsx:63-66` (verdict badge), `ui/src/lib/events.ts:147` (critic log line with findings), `ui/src/layout/Shell.tsx:98-99` (Gates and Todos as planned "P2" nav items), `ui/e2e/demo-walkthrough.spec.ts:154,158` (steps 08-09 `test.skip`) | Types are hand-written (`ui/src/api/types.ts`, `runTypes.ts` with `Wire*` unions); the e1 plan's generated `openapi.json`/`schema.d.ts` (§5.3) did not land. |

**Objective.** Sequence MAE-132..135 (plus MAE-158 and MAE-161, which gate the e2 design-blueprint milestone) into four independently mergeable slices, name every file, endpoint and test, and surface the decisions the PM must take to the user before implementation starts.

**Non-goals for e2** (design §2, §5.1, §11): Submit PR or any git write to a remote (the diff is view-only); a numeric critic confidence (D-8); auto-revert on BLOCK (`docs/code-critic-gate-plan.md`); Admin, usage rollups and hub mode (e3); re-run with a widened allowlist (OQ-1, see DN-e2-13); hosting (Phase 4).

### 1.1 e2 exit criteria

Design §11, Phase 2 row, verbatim: *"Demo steps 8-9 real; BLOCK can pause a chain"*; scope: *"Critic panel + ack/override; optional blocking critic (`--critic-blocking` pauses the chain via `confirm("critic.gate")`); persona reviews + GateLedger; artifact diff; blockers, todos, memory notes"*. Programme plan §7.1 adds *"the golden transcript is still unchanged"* and *"flag off = chain unchanged"*. Each is made checkable below.

| # | Criterion | Check (evidence attached to `docs/qa/e2-gates-review-test-report.md`) |
|---|---|---|
| X-1 | Demo step 8 real | `ui/e2e/demo-walkthrough.spec.ts` `step 08` un-skipped and green: after steps 4-7, `/gates` shows the design-001 run's critic WARN with its 2 findings (`docs/blueprint-claims-intake.md:12`, `:20`) and file; **Acknowledge** returns 200 and survives a reload; persona reviews blind-reader and fidelity show PASS for `docs/blueprint-claims-intake.md`; the GateLedger table lists them plus quote-context `skipped`. |
| X-2 | Demo step 9 real | `step 09` green: the Artifact diff tab for `default/design-blueprint` lists `docs/blueprint-claims-intake.md` as a new file, `+40 −0`, rendered as a unified diff; no Submit/PR control exists. |
| X-3 | A BLOCK can pause a chain | `tests/test_critic_blocking.py`: a 2-step chain whose critic returns `## Verdict: BLOCK` after step 1 calls the gate hook exactly once; approve → step 2 runs; reject → step 2 never runs and the record is `failed` with `error: critic_rejected`; `None` (Esc/timeout) → treated as reject. `tests/test_ui_critic_gate.py`: on a console, the same chain surfaces a `critic.gate` confirm in `GET /api/interactions` and as `interaction.requested` on SSE, the run stays `running` until `POST /api/interactions/{id}`, and the decision is in the record's `critic_gates`. |
| X-4 | Flag off = chain unchanged; REPL unchanged | `tests/test_chain.py::test_no_hook_output_identical` (characterization written **before** B1.2/B1.4: result text, step order and runtime calls identical with the hook absent); `tests/test_interactive_golden.py` and `tests/test_cli_golden.py` green and byte-identical (`git log -- tests/golden/` shows no e2 commit). |
| X-5 | Acknowledge/override is recorded in the run | `tests/test_ui_gates.py::test_ack_and_override_recorded`: decision appended to `critic_gates[n].decisions` in `<id>.yaml`, a `critic.decision` line in `<id>.ndjson`, and a `critic.decision` SSE frame; override without a note → 422. |
| X-6 | Persona reviews + GateLedger status match `maestro --review` (programme plan §7.2) | `tests/test_ui_reviews.py::test_gates_match_ledger_check`: for a doc with a ledger written by `GateLedger.record`, `GET /api/gates?doc=` reports `gate_passed == (GateLedger.check(doc, "deep-review") == [])` and lists the same problems; a stale sha reads `not run on this version`. |
| X-7 | Non-git project shows a notice, not an error (MAE-134/AC2) | `tests/test_ui_artifacts.py::test_non_git_notice`: `200 {"git": false, "notice": ...}`; the SPA renders the notice (Vitest). |
| X-8 | Todos and memory notes | `tests/test_ui_todos.py` (mark done → `todos.json` updated; concurrent REPL write merged); `tests/test_ui_memory.py` (`bm` absent → `available: false`, search/notes `503 memory_unavailable`, never 500). |
| X-9 | Contract holds (retro proposal) | CI `ui` job regenerates `ui/src/api/openapi.json` and `schema.d.ts` and fails on `git diff --exit-code ui/src/api/`; `tests/test_api_contract_e2.py` validates every file in `docs/api/examples/e2/` against the response models; the Vitest `MockRoutes` tables load the same files. |
| X-10 | Security notes hold (§7) | `tests/test_ui_artifacts.py` (glob escaping the root, `..`, absolute and symlinked paths excluded; `.git/index` mtime unchanged by a diff request); `tests/test_ui_reviews.py` (traversal in the review id → 404); `tests/test_ui_memory.py` (secret in a note → 422). |
| X-11 | Full walkthrough in CI | Playwright: 10 of 10 walkthrough steps pass in the CI `ui` job; `no-egress.spec.ts` still green with the demo git baseline (DN-e2-11). |

## 2. Decisions needed from the PM / user

None decided yet. Each row has a recommendation. Items marked **§15** change plan-of-record or locked design text and need a design change-history entry when accepted. Items marked **AC** need a story CSV edit.

| # | Decision | Recommendation | Why | Status |
|---|---|---|---|---|
| DN-e2-1 | **Where the blocking pause lives** | **Inside `ChainExecutor.execute`, through an injected hook.** `ChainExecutor(..., critic_gate_hook: CriticGateHook \| None = None)` and the same parameter on `ProjectManager`, which passes it through (`pm.py:643`). After a step's critic pass returns BLOCK, `execute` awaits `hook(CriticGateInfo(step, total, agent_id, verdict, files, findings, critic))` → `"override" \| "reject"` **before the next step starts** (and after the last step, so the decision is recorded). `None` hook = today's code path, byte for byte. `TurnService` builds the hook only when blocking is on, from `self.io.confirm("critic.gate", message, default=False)`; `orchestrator/` never imports `turns.io`. Only chain steps can pause; the single-turn critic, the artifact critic and the swarm aggregate run after all work is done, so they stay advisory (recorded and acknowledgeable). | The pause must sit between steps, which only `execute` sees. An injected callable keeps the orchestrator free of the IO protocol and is unit-testable with a stub. Rejected: a generic `on_step_completed` hook (more surface than MAE-132 needs; YAGNI); a blocking `EventBus` subscriber on `chain.critic_gate` (control flow hidden in an event handler; any slow subscriber would stall every chain). | Open |
| DN-e2-2 | **What the operator's answers mean** | `True` = **override** (continue to the next step). `False` = **reject**: the chain stops, completed steps' output is kept in the result, the record ends `failed` with `error: "critic_rejected"`. `None` (Esc, the 30-minute WebIO timeout, or a cancelled run) = **reject, fail-closed**, recorded with `decided_by: "timeout"` or `"esc"`; this is a key-specific Esc rule like `repo.clarify` and `awaiting.rulings` (design §7.5), not a turn cancel. WARN and PASS never pause. The run lock stays held while paused (extends OQ-e1-9). | A BLOCK that nobody answers must not let the chain continue. Reusing `failed` avoids a new `RunStatus` value (Appendix B, Dashboard filters). Keeping completed steps' output matches the critic plan's "no auto-revert". | Open |
| DN-e2-3 | **Flag surface and REPL behaviour** (golden impact) | `--critic-blocking` is a process-wide CLI flag (design §11 names it), copied into `TurnSettings.critic_blocking`; `--critic-blocking` with `--no-critic-gate` is an argparse error. No per-run toggle in the console in e2; the Launch confirm sheet shows "Critic: blocking" or "advisory" read-only (as for D-6). **REPL and one-shot CLI:** with the flag, a BLOCK **stops the chain without prompting** (the hook returns `reject` and notifies "Chain stopped at step n: critic BLOCK (`--critic-blocking`)"), because `TerminalRenderer` owns the terminal (spinner, Esc-Esc reader) during the agent run. A REPL prompt with the spinner paused is a follow-up story. **Without the flag nothing changes**: the hook is `None`, and `tests/test_interactive_golden.py` runs with `--no-chain` anyway. | A mid-run questionary prompt would fight the spinner and the raw-key Esc-Esc reader, which the golden pins. Fail-closed stop is still a meaningful "blocking" mode for terminal users. Default unchanged satisfies the §2 non-goal "changing chain semantics by default". | Open |
| DN-e2-4 | **Where acknowledge/override is recorded** (§15 Appendix B) | **The run record plus the run's event log; not the GateLedger.** New `RunRecord.critic_gates: list[CriticGate]` with `{n, scope: chain\|turn\|swarm, step, total, step_agent, critic, mode: advisory\|blocking, verdict, files, findings: [{loc?, text}], decisions: [{decision: acknowledged\|overridden\|rejected, note, at, surface, decided_by: operator\|timeout\|esc}]}`. `RunRecorder` fills it from the critic events (DN-e2-5); `POST /api/runs/{id}/critic-gates/{n}/decision` appends a decision, rewrites the record atomically and appends `critic.decision` to `<id>.ndjson` and the bus. `overridden` needs a non-empty `note`. The GateLedger view on the Gates screen is **merged at read time**: `GET /api/gates?doc=` returns ledger rows plus critic rows from records whose gate `files` include the doc (as the preview's table shows). | The GateLedger is keyed by a doc's sha, accepts only `THRESHOLDS` gate names, and `check()` drives `/complete` and `review_gate_failed`; a critic row would either be ignored or wrongly block milestone completion. Critic verdicts belong to a run step, not a doc version. "Both" would duplicate state. Design §5.1 already names run records plus the ledger as the trail. | Open |
| DN-e2-5 | **Critic event contract and verdict vocabulary** (§15 Appendix A, D-8 wording) | One event name for every critic pass, **`chain.critic_gate`** (kept for the existing LogStream, preview and demo script), with the demo script's payload as the contract: `{verdict, critic: code-critic\|artifact-critic, scope, mode, step?, total?, step_agent, files, findings: [{loc?, text}], review_path?}`. Emit it from all four critic paths (`chain.py`, `pm.py` code and artifact critics, `swarm.py`). Normalise `APPROVE` → `PASS` at the event/record/API boundary (D-8); the REPL's printed text stays `APPROVE`. `ChainExecutor._synthesize` carries the worst verdict into `metadata["critic_verdict"]`; `RunRecord.critic_verdict` = worst of `critic_gates` (BLOCK > WARN > PASS). | MAE-132/AC1 needs "findings and affected files"; today only the chain path emits, without findings, and chained runs record `null`. One name avoids a frontend fork. Normalising at the boundary keeps terminal output (and goldens) unchanged. | Open |
| DN-e2-6 | **Artifact diff source** | **git only.** Base = the `git_head` recorded at the start of the **earliest retained run record for that milestone** (new optional `RunRecord.git_head`, captured by `RunRecorder` with `critic.snapshot_head`), else `HEAD`; `?base=head\|run:<id>` overrides. Files = the milestone's artifact globs (`milestones/models.py` `artifacts[].path`) matched under the root. Diff = `git --no-optional-locks diff --no-ext-diff --no-textconv <base> -- <files>` (committed + uncommitted), plus untracked matched files rendered as new-file diffs in Python (never `git add -N`). **Not a git repo** → `200 {"git": false, "notice": ...}` (MAE-134/AC2). Per-file cap 256 KiB and binary detection → `{"truncated": true}` / `{"binary": true}`. | Matches the design (§6 "`git diff` over milestone artifact globs") and the preview. A run-start base shows what the milestone's runs changed even after a commit; HEAD alone goes empty after one. Rejected for e2: a file snapshot at run start (disk per run, and the critic's mtime snapshot is in-memory and re-seeded every turn); revisit if non-git clients become common. | Open |
| DN-e2-7 | **Persona review trigger from the console** | **Read-only in e2.** The Gates screen lists reports and ledger status and, for a doc whose gate is not passed, shows the exact `maestro --review <doc>` command with a copy button and a cost note. A console-triggered review becomes a new backlog story (ID at story-sync): `POST /api/reviews {doc}` as a `RunManager` job that holds `run.lock`, writes a run record, reuses `review/blueprint.deep_review(doc, project_path=root)`, is cancellable, confirms with a cost warning, and is disabled in demo mode. | MAE-133's AC only asks to list reviews. `deep_review` seats 3 persona agents on frontier models with up to 24 turns each, runs outside `TurnService` (no lock, no record, no cancel), and takes minutes; doing it right is an M on its own. If the user wants it in e2, add it to B1 as B1.7 (M). | Open |
| DN-e2-8 | **Memory notes backend** | **Basic Memory only, through the console's existing client** (`ConsoleContext.memory`). Add `BasicMemoryClient.search(query, limit) -> list[{title, permalink, snippet}]` (`recall` returns bare text). `GET /api/memory/status` → `{available, backend, reason}`; kuzu, `MAESTRO_MEMORY_BACKEND=none`, `bm` missing, `--no-memory` and demo mode all read `available: false`, and search/notes answer `503 memory_unavailable` (the screen shows an install hint). Console calls use their own timeouts (search 10 s, write 15 s → `504 memory_timeout`), never the blocking `is_initialized()` (:99), and never sit on a run or milestone path (R-7). | Graceful absence is the common case (demo, CI, many installs). The kuzu backend is legacy (`memory/__init__.py`). Short timeouts keep a slow `bm` from tying up the shared event loop's request. | Open |
| DN-e2-9 | **Todos API shape** | `GET /api/todos?status=&tag=&all=` → `{todos: [TodoItem]}` (open items unless `all`); `POST /api/todos {title, description?, tags?}` → `201 {todo}`; `PATCH /api/todos/{id}` with `If-Match: "<updated_at>"`, body `{title?, description?, status?, tags?}` → `200 {todo}`, `409 drift`, `404 unknown_todo`, `422 invalid_status`, `428 if_match_required`; `DELETE /api/todos/{id}` (same `If-Match`) → `204`. `TodoStore` gains an atomic save (temp file + rename) and the route does re-read-modify-write per request, so a REPL `/todo` write between two console requests is merged, not lost. Bus event `todo.updated {id, status}`. | Item-level ETags (its `updated_at`) give the drift safety the board has without making every edit conflict with unrelated REPL edits. Status values come from `TodoStatus` (`pending, in_progress, done, blocked, cancelled`). DELETE mirrors `/todo delete`; drop it if the user prefers soft-cancel only. | Open |
| DN-e2-10 | **A committed API contract** (retro §5 proposal 1) | B1.0 lands, before any endpoint code: (1) pydantic request/response models for every e2 endpoint and the e2 event payloads in `src/open_maestro/ui/contract.py`, with routes declaring `response_model=`; (2) `ui/src/api/openapi.json` dumped from `create_app().openapi()` and `ui/src/api/schema.d.ts` from `openapi-typescript` (`npm run gen:api`), both committed (the existing `gen:api` script in `ui/package.json` reads `../openapi.json`, which is never generated today); CI fails on drift; (3) `docs/api/console-contract-e2.md`: the readable index (endpoints, error codes, events, examples) linking to the models; (4) `docs/api/examples/e2/*.json`: one example per response and event, validated by `tests/test_api_contract_e2.py` and loaded into the Vitest `MockRoutes` tables (`ui/src/test/render.tsx`). e1 endpoints are not migrated in e2 (optional follow-up). | e1's contract was a table in a doc; event names and fields drifted between #51 and #53 and were caught only at integration (retro §3 row 6). Generated types plus shared example files make drift a CI failure on whichever side moved. Scoping to e2 avoids churning 40 working e1 routes. | Open |
| DN-e2-11 | **Demo steps 8-9 fixture additions** | (1) Seed `fixture-project/dot-open-maestro/reviews/blueprint-claims-intake-b66aac51b92a6895/{blind-reader,fidelity}.md` (and `intake-api-contract-v0-8655c7e4fac0c8da/`) with report text whose `RESULT` lines match the shipped ledger counts; quote-context stays `skipped`. (2) No new critic fixture: the design-001 scripted `chain.critic_gate` WARN is persisted by B1.2's `RunRecorder` change. (3) `prepare_demo_project` initialises the temp copy as a git repo with one baseline commit (`git -c user.name=... commit`, no hooks, `GIT_CONFIG_GLOBAL=/dev/null`), so step 9 shows `docs/blueprint-claims-intake.md` as a new file `+40 −0`; when `git` is missing the diff tab shows the non-git notice and the e2e step skips with a reason. (4) Also set `MAESTRO_DEEP_REVIEW=off` in demo mode (defence in depth: with a git repo, the auto deep review would otherwise see a new blueprint). (5) Seed 3 todos in `dot-open-maestro/todos.json` for the Todos screen (not a walkthrough step). | Steps 8-9 must be real, not mocked (§11). The ledgers already match the `rulings` turn's final blueprint bytes (`b66aac51…`), so only the report text is missing. A demo-only baseline commit is the smallest change that makes the real diff path work on a temp copy. | Open |
| DN-e2-12 | **e2 design-blueprint: the spec and the review gate** (programme plan §7.1) | After DN-e2-1..5 are decided, write `docs/spec-critic-blocking.md` (about 2 pages: the hook, answer semantics, REPL behaviour, record and event shapes) and pass `maestro --review` on it. Land **MAE-158** (fidelity must not read `.open-maestro/gates`/`reviews`) as B1.1 first, and record the live PASS as **MAE-161**'s evidence. B1.4 (`chain.py` blocking) waits for the spec's gate; B1.0-B1.3 and B1.5-B1.6 do not. | The programme plan sequences MAE-132 "after the spec review passes". Two live `--review` attempts failed on persona content, one self-referential (MAE-158); without that fix the e2 design-blueprint milestone could only complete with Force. | Open |
| DN-e2-13 | **OQ-1: re-run with a widened allowlist** (design register, target Phase 2, Medium) | **Accept "not in v1" and close OQ-1 as Accepted**: denials stay listed on Run detail (D-6); no re-run Interaction. | Medium items must be closed or consciously accepted in their target phase (§13.1). The e1 retro reports no operator demand; the security reviewer would need to design tool-level grants first. | Open |
| DN-e2-14 | **OQ-2: OS notification on interaction timeout** (target Phase 2, Low) | **No OS notification**; instead a pending `critic.gate` counts in the Inbox badge, prefixes `document.title` with "(1)" and shows a toast, and the 30-minute timeout is stated on the card. Close OQ-2 as Accepted. | A paused chain makes the question more relevant, but browser notifications need a permission prompt and are blocked in the artifact/iframe contexts some operators use; the badge plus title covers the local single-user case. | Open |
| DN-e2-15 | **Story AC amendments** (AC) | MAE-132: add AC3 "Given a WARN or BLOCK verdict, when the operator acknowledges or overrides it in the Gates panel, then the decision is stored in the run record" and AC4 "Given --critic-blocking is not set, then chain behaviour and REPL output are unchanged". MAE-134/AC1: "changed" = since the milestone's first recorded run, else HEAD (DN-e2-6). MAE-135: add AC3 "Given Basic Memory is installed, when a note is saved from the console, then it is returned by the console's memory search; given it is not installed, then a notice is shown and no request fails with 500". | The ACs predate the design's §6 ack/override row and say nothing about memory notes or the diff base; the matrix flags them as gaps (traceability §3 G-1, G-4, G-5). | Open |

## 3. Slices

Sizes: **S** ≈ 1 day or under 300 changed lines; **M** ≈ 2-3 days; **L** ≈ 4-6 days. Delivery rule (programme plan §4): one story (or story part) per branch `feat/MAE-nnn-<slug>`, one PR, squash-merge; CI and code-critic on every PR; impl-005 scans the new endpoints before e2 closes. Before any PR that changes `orchestrator/`, `turns/` or `review/`, add the characterization test first and keep the goldens byte-identical. Agents commit and push early and keep status in the PR body (retro §5 proposal 4).

```mermaid
flowchart LR
  subgraph B1["B1 Gates & reviews API (backend)"]
    B10[B1.0 contract] --> B12[B1.2 critic events + record]
    B11[B1.1 MAE-158] --> SPEC[spec-critic-blocking.md + live review PASS, MAE-161]
    B12 --> B13[B1.3 ack/override]
    B12 --> B14[B1.4 --critic-blocking]
    SPEC --> B14
    B10 --> B15[B1.5 reviews + gates]
    B10 --> B16[B1.6 artifact diff]
  end
  subgraph B2["B2 Gates & Review screen + Diff tab"]
    B21[B2.1 Gates tab] --> B23[B2.3 critic.gate card]
    B22[B2.2 Artifact diff tab]
  end
  subgraph B3["B3 Todos & Notes"]
    B31[B3.1 todos API] --> B33[B3.3 screen]
    B32[B3.2 memory API] --> B33
  end
  subgraph B4["B4 Demo 8-9 + e2e"]
    B41[B4.1 fixture + git baseline] --> B42[B4.2 un-skip 08-09]
  end
  B10 --> B21
  B10 --> B22
  B10 --> B31
  B10 --> B32
  B13 --> B21
  B15 --> B21
  B14 --> B23
  B16 --> B22
  B21 --> B42
  B22 --> B42
  B12 --> B41
```

**Parallel tracks.** After B1.0 merges: B1.1, B1.5, B1.6, B3.1 and B3.2 touch disjoint files and can run at once; B2 runs one PR behind its endpoint against the generated types and the shared example files (DN-e2-10). B4.1's fixture content can be authored during B1. B1.4 is the only PR that changes chain semantics and waits for the spec gate (DN-e2-12).

### 3.1 Slice B1: "Gates & reviews API" (backend, size **L**)

**Goal.** Every critic pass produces a recorded, acknowledgeable gate with findings; `--critic-blocking` pauses a chain through `confirm("critic.gate")`; persona reviews, GateLedger status and the milestone artifact diff are served read-only.

**Stories.** MAE-132 (backend), MAE-133 (backend), MAE-134 (backend), MAE-158; MAE-161 evidence.

| PR | Story | Size | Files (create **C** / modify **M**) | Endpoints | Tests |
|---|---|---|---|---|---|
| B1.0 | contract (DN-e2-10) | S-M | **C** `src/open_maestro/ui/contract.py` (pydantic models: `CriticFinding`, `CriticDecision`, `CriticGate`, `CriticDecisionBody`, `ReviewList`, `ReviewReport`, `GateStatus`, `ArtifactList`, `ArtifactDiff`, `TodoItemOut`, `TodoList`, `TodoCreate`, `TodoPatch`, `MemoryStatus`, `MemoryHits`, `NoteCreate`, `NoteCreated`, event payloads `CriticGateEvent`, `CriticDecisionEvent`, `TodoUpdatedEvent`), `docs/api/console-contract-e2.md`, `docs/api/examples/e2/*.json`, `ui/src/api/openapi.json`, `ui/src/api/schema.d.ts`, `scripts/dump_openapi.py`; **M** `ui/package.json` (`gen:api` dumps first, then writes `src/api/schema.d.ts`), `.github/workflows/ci.yml` (`ui` job: `npm run gen:api && git diff --exit-code ui/src/api/`), `src/open_maestro/ui/app.py` (e2 routers registered with stub handlers answering `501 not_implemented` until their PR lands) | stubs for all §4.2 rows | `tests/test_api_contract_e2.py` (every example validates against its model; every e2 route declares a `response_model`; `openapi.json` up to date) |
| B1.1 | MAE-158 | S | **M** `src/open_maestro/review/blueprint.py` (`_default_persona_kwargs`, persona seating: path filter / tool guard excluding `.open-maestro/gates` and `.open-maestro/reviews`), `src/open_maestro/review/personas.py` (grounding rule text names the exclusion) | — | `tests/test_review.py` (extend: a fidelity run whose tool guard is asked to `Read` `.open-maestro/gates/x.json` is refused; persona prompt never names those paths) |
| B1.2 | MAE-132 (events + record; DN-e2-4/5) | M | **M** `src/open_maestro/orchestrator/chain.py` (`_run_critic_pass` emits the enriched payload with `findings`, `step`, `total`, `critic`, `scope: chain`, `mode`; `_synthesize` carries the worst verdict), `orchestrator/pm.py` (code and artifact critic passes emit `chain.critic_gate` with `scope: turn`, `review_path`), `orchestrator/swarm.py` (`_aggregate_critic` emits with `scope: swarm`), `orchestrator/critic.py` (new `parse_findings(text) -> list[dict]` over `extract_findings`, `normalize_verdict`), `turns/records.py` (`CriticGate`, `critic_gates`, `git_head`; `RunRecorder._on_event` collects `chain.critic_gate`; `critic_verdict` = worst, normalised), `src/open_maestro/ui/runs.py` (`run.completed` payload adds `critic_gates` count) | — | **First:** `tests/test_chain.py::test_no_hook_output_identical`, `::test_critic_gate_event_payload_today` (characterization). **Then:** `tests/test_chain.py` (event carries findings and step; `_synthesize` keeps the worst verdict), `tests/test_pm_critic_events.py` (turn and artifact critic emit; text unchanged), `tests/test_swarm.py` (extend: aggregate emits), `tests/test_run_records.py` (extend: gates collected from events; APPROVE → PASS; scripted demo payload round-trips), goldens unchanged |
| B1.3 | MAE-132 (ack/override) | S | **C** `src/open_maestro/ui/routes/gates.py` (decision endpoint); **M** `turns/records.py` (`RunRecordStore.amend(run_id, fn)`: re-read, mutate, atomic write under a per-run `asyncio.Lock`) | `POST /api/runs/{id}/critic-gates/{n}/decision` | `tests/test_ui_gates.py` (acknowledge a WARN; override a BLOCK with a note; override without note → 422; unknown run/gate → 404; decision on a gate pending in a live `critic.gate` interaction → 409 `gate_pending`; `critic.decision` in `.ndjson` and on SSE; REPL-surface records accept decisions) |
| B1.4 | MAE-132 (blocking; DN-e2-1..3) | M | **M** `src/open_maestro/cli.py` (`--critic-blocking`; mutual exclusion with `--no-critic-gate`), `turns/models.py` (`TurnSettings.critic_blocking`), `turns/service.py` (build `critic_gate_hook` from `self.io.confirm(CRITIC_GATE, ...)` when on; pass to `ProjectManager`; map a reject to `outcome.error = "critic_rejected"`), `turns/io.py` (`CRITIC_GATE = "critic.gate"`; HeadlessIO unchanged: unseeded confirm → `False` = reject), `orchestrator/pm.py` (`critic_gate_hook` param → `ChainExecutor`), `orchestrator/chain.py` (await the hook after a BLOCK; stop on reject; emit `critic.decision`), `interactive.py` (REPL passes a fail-closed hook when the flag is set, DN-e2-3), `ui/launch.py`/`ui/bootstrap.py` (settings carry the flag), `ui/routes/project.py` (`GET /api/project` adds `critic_mode: advisory\|blocking`) | (uses `GET/POST /api/interactions`) | `tests/test_critic_blocking.py` (X-3 unit rows; WARN never calls the hook; hook absent → identical to B1.2's characterization), `tests/test_ui_critic_gate.py` (X-3 console rows with a scripted 2-step chain from `tests/fixtures/scripted/critic-block.yaml`, build-003), `tests/test_cli.py` (extend: `--critic-blocking` with `--no-critic-gate` is an argparse error), `tests/test_interactive_golden.py` unchanged |
| B1.5 | MAE-133 (backend) | S-M | **C** `src/open_maestro/ui/routes/reviews.py`, `src/open_maestro/review/listing.py` (pure: `list_reviews(root)`: walk `.open-maestro/reviews/<stem>-<sha16>/`, map each dir to the current doc by stem + sha; `gate_status(root, doc)`: `GateLedger._records` latest per gate + `check(doc, "deep-review")` + critic rows from run records, DN-e2-4) | `GET /api/reviews`, `GET /api/reviews/{review_id}/{persona}`, `GET /api/gates?doc=` | `tests/test_ui_reviews.py` (X-6; report text served redacted; stale review (doc changed) marked `stale: true`; unknown or traversing id → 404; doc outside root or not a blueprint pattern → 422), `tests/test_review_listing.py` |
| B1.6 | MAE-134 (backend; DN-e2-6) | M | **C** `src/open_maestro/milestones/artifact_diff.py` (pure, no FastAPI: `matched_files(root, milestone)`, `diff_base(root, milestone, base)`, `milestone_diff(root, milestone, base, path=None)` via `asyncio.create_subprocess_exec("git", "--no-optional-locks", ...)` with a 10 s timeout), `src/open_maestro/ui/routes/artifacts.py`; **M** `turns/records.py` (`RunRecorder` stores `git_head` at open; no-op outside git) | `GET /api/artifacts?milestone=`, `GET /api/artifacts/diff?milestone=&path=&base=` | `tests/test_artifact_diff.py` (temp git repo: committed, staged, unstaged and untracked artifact changes; base from the earliest run record; `base=head`; binary and >256 KiB files flagged; `.git/index` mtime unchanged), `tests/test_ui_artifacts.py` (X-7, X-10; `path` not in the matched set → 404 `unknown_artifact`) |

**Demo steps covered.** 8 and 9 at API level (B4 proves them end to end).

**Exit check.** `uv run pytest -q` green with the goldens byte-identical; in a scratch git project, `maestro --ui --critic-blocking` with a real chain that trips the critic shows a pending `critic.gate` in `GET /api/interactions`, and answering it continues or stops the chain; `curl` on `/api/gates?doc=docs/blueprint-x.md` agrees with `maestro --review`'s final `Gate:` line.

**Risks.** Changing chain semantics (design §11 main risk): the hook is `None` by default, B1.2's characterization test lands first, and B1.4 waits for the spec gate. Lock held for up to 30 minutes by a paused chain (OQ-e1-9): accepted for local single-user; the card shows the deadline. Event payload growth reaches `--stream` NDJSON consumers: fields are additive. Chain steps on real runtimes ignore `--runtime` (MAE-191): blocking tests use the scripted runtime, where #53 fixed the pin. `git` subprocesses on the shared event loop: async subprocess with a timeout, never `subprocess.run` in a handler.

### 3.2 Slice B2: "Gates & Review screen + Artifact diff tab" (frontend, size **M**)

**Goal.** The preview's `vGates`/`vDiff` screens on real data: critic verdicts with Acknowledge/Override, a pending `critic.gate` card with Approve/Reject, persona reviews with a report drawer, the merged GateLedger table, and the view-only unified diff.

**Stories.** MAE-132, MAE-133, MAE-134 (frontend).

| PR | Story | Size | Files | Endpoints used | Tests |
|---|---|---|---|---|---|
| B2.1 | MAE-132, MAE-133 | M | **C** `ui/src/screens/Gates.tsx` (route `/gates`, tabs "Gates & review" / "Artifact diff", milestone picker defaulting to the current milestone, empty state "No critic verdict yet → Go to Launch" as in the preview), `ui/src/screens/gates/CriticPanel.tsx` (verdict badge, findings with `loc`, files, scope/mode, decision history, **Acknowledge** and **Override…** with a required note for BLOCK), `ui/src/screens/gates/PersonaReviews.tsx` (PASS/FAIL/SKIPPED/stale badges, report drawer rendering markdown as text, `maestro --review <doc>` copy command when the gate is not passed: DN-e2-7), `ui/src/screens/gates/GateLedgerTable.tsx`, `ui/src/api/gateQueries.ts`; **M** `ui/src/layout/Shell.tsx` (Gates & Review becomes a live nav item), `ui/src/App.tsx` (route), `ui/src/events.ts` (`critic.decision` invalidates gate and run queries), `ui/src/screens/RunDetail.tsx` (verdict badge links to `/gates?run=<id>`), **C** `ui/src/test/routesGates.ts` (`MockRoutes` built from `docs/api/examples/e2/`) | `GET /api/runs`, `GET /api/runs/{id}`, `POST .../critic-gates/{n}/decision`, `GET /api/reviews`, `GET /api/reviews/{id}/{persona}`, `GET /api/gates?doc=` | `ui/src/screens/Gates.test.tsx` (findings and files listed for a BLOCK; Acknowledge posts and re-renders as acknowledged; Override needs a note; ledger rows merged; not-passed doc shows the command), `ui/src/screens/gates/*.test.tsx` |
| B2.2 | MAE-134 | S-M | **C** `ui/src/screens/gates/ArtifactDiff.tsx` (file list with `+/−` counts and new/modified/binary/truncated tags, unified diff in the preview's `.diff` table with line numbers and hunk rows, `role="region"` and `tabindex=0` for keyboard scroll, non-git notice, base label "since run 01J… (date)" or "HEAD"), `ui/src/lib/diff.ts` (parse unified diff into rows; no HTML injection: text nodes only) | `GET /api/artifacts?milestone=`, `GET /api/artifacts/diff?...` | `ui/src/lib/diff.test.ts` (hunk, add, delete, context, no-newline marker), `ui/src/screens/gates/ArtifactDiff.test.tsx` (new file `+40 −0`; non-git notice; truncated tag), 400 px layout added to `ui/e2e/layout.spec.ts` |
| B2.3 | MAE-132 (blocking UI) | S | **C** `ui/src/components/CriticGateCard.tsx` (for a pending interaction with `key == "critic.gate"`: the latest `chain.critic_gate` frame of that run, findings, **Override and continue** / **Reject and stop**, 30-minute deadline); **M** `ui/src/components/PendingInteractionCard.tsx` (dispatch on key), `ui/src/screens/Inbox.tsx` and `ui/src/screens/Gates.tsx` (show the card; Inbox badge counts it; `document.title` prefix, DN-e2-14), `ui/src/components/LaunchConfirm.tsx` ("Critic: blocking/advisory" read-only from `GET /api/project`) | `GET /api/interactions`, `POST /api/interactions/{id}` | `ui/src/components/CriticGateCard.test.tsx` (posts `true`/`false`; shows findings from the SSE frame; disappears on `interaction.resolved`) |

**Demo steps covered.** 8 and 9 rendered against the shared examples; end to end in B4.

**Exit check.** `npm run typecheck && npm run lint && npm test` green; the SPA against a real `maestro --ui` (not the mock routes) shows a seeded review and a live critic WARN (retro §5 proposal 2: an integration run against the real backend, counts cited in the PR).

**Risks.** Rendering model-written review markdown: text-only renderer, no raw HTML. Large diffs freezing the page: server caps (256 KiB per file) plus row virtualisation only if a test shows a problem (YAGNI). Contract drift: generated types (B1.0) and the shared examples.

### 3.3 Slice B3: "Todos & Notes" (size **M**)

**Goal.** Project housekeeping beside the milestones: todo CRUD over `.open-maestro/todos.json`, Basic Memory search and "remember", with a clean absent-memory state. Blockers already ship on the board (#50, DN-14); B3 adds only the AC1 Dashboard assertion.

**Stories.** MAE-135.

| PR | Story | Size | Files | Endpoints | Tests |
|---|---|---|---|---|---|
| B3.1 | MAE-135 (todos; DN-e2-9) | S-M | **C** `src/open_maestro/ui/routes/todos.py`; **M** `src/open_maestro/todos/store.py` (atomic `save`; `update_if(item_id, expected_updated_at, **changes)` raising `TodoDrift`; constructor always given the console root, never `Path.cwd()`) | `GET /api/todos`, `POST /api/todos`, `PATCH /api/todos/{id}`, `DELETE /api/todos/{id}` | `tests/test_todo_store.py` (new; no todo tests exist today: add/list/update round trip, atomic write, drift detection), `tests/test_ui_todos.py` (mark done → `todos.json` has `status: done`; REPL `/todo add` between two console calls is kept; stale `If-Match` → 409; missing → 428; invalid status → 422; `todo.updated` emitted) |
| B3.2 | MAE-135 (memory; DN-e2-8) | S-M | **C** `src/open_maestro/ui/routes/memory.py`; **M** `src/open_maestro/memory/basic_memory_client.py` (`search()` returning `{title, permalink, snippet}` from `bm tool search --json`; optional `timeout=` on `search`/`store`), `src/open_maestro/memory/__init__.py` (`MemoryClient` protocol unchanged; `search` checked with `hasattr`) | `GET /api/memory/status`, `GET /api/memory/search?q=&limit=`, `POST /api/memory/notes` | `tests/test_ui_memory.py` (`bm` absent → status false and 503s; fake `bm` on `PATH` (a script in `tmp_path`) → search hits mapped, note stored with `--directory memory`; timeout → 504; a `sk-ant-…` key in the note → 422 `secret_detected`; empty content → 422), `tests/test_basic_memory.py` (extend: `search` parsing) |
| B3.3 | MAE-135 (screen) | M | **C** `ui/src/screens/Todos.tsx` (route `/todos`: open todos table with status select and inline add; "Show done"; Notes panel: search box, results with title and snippet, "Remember" textarea with note type; absent-memory notice with the install hint), `ui/src/api/todoQueries.ts`, `ui/src/api/memoryQueries.ts`; **M** `ui/src/layout/Shell.tsx` (Todos & Notes live), `ui/src/events.ts` (`todo.updated`), `ui/src/screens/Dashboard.test.tsx` (add a blocker via the board's mutation → "Active blockers" increments: MAE-135/AC1) | (B3.1, B3.2) | `ui/src/screens/Todos.test.tsx` (mark done sends `If-Match` and updates the row; drift message; memory absent notice; remember posts and shows the saved path) |

**Demo steps covered.** None (the walkthrough has no housekeeping step); the demo shows seeded todos and the "memory not available in demo" notice.

**Exit check.** In a project with `bm` installed: add a todo in the console, `/todo list` in a REPL shows it; mark it done in the REPL, the console shows `done` after refetch; remember a note, find it by search. Without `bm`: the Notes panel shows the notice and the network tab has no 5xx other than the documented 503.

**Risks.** `bm` latency (R-7): own timeouts, no run/milestone path awaits memory. Notes land in `<project>/memory/`, a folder clients may commit: the toast names the path, and secrets are refused. Concurrent `todos.json` writes: atomic save plus re-read-modify-write.

### 3.4 Slice B4: "Demo steps 8-9 + e2e" (size **M**)

**Goal.** The 10-step walkthrough runs end to end on the scripted runtime in CI, with steps 8-9 on real endpoints.

**Stories.** MAE-130 (demo fixture addition), Playwright e2e for MAE-132..134.

| PR | Story | Size | Files | Endpoints | Tests |
|---|---|---|---|---|---|
| B4.1 | demo fixture (DN-e2-11) | S-M | **C** `src/open_maestro/ui/demo/fixture-project/dot-open-maestro/reviews/blueprint-claims-intake-b66aac51b92a6895/{blind-reader,fidelity}.md`, `.../reviews/intake-api-contract-v0-8655c7e4fac0c8da/{blind-reader,fidelity}.md`, `.../dot-open-maestro/todos.json`; **M** `src/open_maestro/ui/demo/__init__.py` (`_git_baseline(dest)`: `git init -q`, `add -A`, `commit -q -m "demo baseline"` with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, author/committer env, `core.hooksPath=/dev/null`; skipped with a log line when `git` is missing; `MAESTRO_DEEP_REVIEW=off` added to the patched env), `src/open_maestro/ui/demo/script.yaml` (comment only: the design-001 critic event is the step 8 source), `scripts/check_wheel.py` (fixture `reviews/` present) | — | `tests/test_demo_mode.py` (extend: reviews present and their RESULT counts equal the shipped ledgers; temp copy is a git repo with one commit and a clean tree; `HOME` untouched; deep review env off), `tests/test_ui_reviews.py::test_demo_fixture_reviews_pass` |
| B4.2 | e2e (X-1, X-2, X-11) | S-M | **M** `ui/e2e/demo-walkthrough.spec.ts` (un-skip `step 08` and `step 09` with the X-1/X-2 assertions; step 08 clicks Acknowledge and reloads), `ui/e2e/smoke.spec.ts` (`/gates`, `/todos` render with no console errors), `ui/e2e/no-egress.spec.ts` (unchanged; must stay green), `docs/demo/e2-gates-review-demo-script.md` (demo-001 draft: the spoken lines for steps 8-9, including that blocking is shown in pytest and the scripted demo stays advisory) | — | the specs above; CI `ui` job artifacts (report, traces) |

**Demo steps covered.** 8 (critic WARN, persona reviews, ledger) and 9 (artifact diff) live; the full 1-10 walkthrough in Playwright.

**Exit check.** §1.1 X-1, X-2, X-11; the merged SPA driven against the real `maestro --ui --demo` with counts and fix commits cited in the PR (retro §5 proposal 2).

**Risks.** The demo forces chain off (`ui/runs.py:340-345`, OQ-e1-5), so a live blocking pause cannot be shown in the demo; X-3 is proven in pytest, and the demo script says so aloud. `git` missing on a presenter's machine: step 9 degrades to the notice. Fixture drift: B4.1's test ties the review text to the ledger counts and shas.

### 3.5 Deferred and carried items

| Item | Ref | Deferred to | Note |
|---|---|---|---|
| Console-triggered persona review | DN-e2-7 | new backlog story | Read-only plus copyable command in e2. |
| REPL prompt at `critic.gate` with the spinner paused | DN-e2-3 | new backlog story | e2 REPL behaviour is fail-closed stop. |
| Per-run blocking toggle on Launch/Ask | DN-e2-3 | not planned | Process flag only, shown read-only. |
| Non-git artifact diff via run-start snapshots | DN-e2-6 | revisit on demand | Notice only in e2. |
| Migrating e1 endpoints to `response_model` + generated types | DN-e2-10 | optional follow-up | e2 endpoints only. |
| `GET /api/sessions`, `POST /api/session/reset` | e1 §3.4, OQ-e1-6 | still deferred | Not in MAE-132..135. |
| Re-run with a widened allowlist | OQ-1, DN-e2-13 | not in v1 (Accepted) | D-6 stands. |
| Live blocking pause in the demo | B4 risk | not planned | Proven in `tests/test_ui_critic_gate.py`. |
| e1 carried issues (MAE-171..180, MAE-190..199) | e1 retro §4 | backlog | MAE-191 (chain runtime pin) and MAE-198 (Ask toggles on scripted) touch chain paths; schedule MAE-191 before any real-runtime blocking UAT. |

## 4. Backend file map and REST contract

### 4.1 Module map

| Module (new unless marked **M**) | Responsibility | Existing API it calls |
|---|---|---|
| `ui/contract.py` | Pydantic models for e2 requests, responses and event payloads (DN-e2-10) | — |
| `ui/routes/gates.py` | Critic decision endpoint | `RunRecordStore.amend` (new), `WebIO.pending` (gate pending check), `EventBus.emit` |
| `ui/routes/reviews.py` | Review list, report text, gate status | `review.listing` |
| `review/listing.py` | Pure listing of `.open-maestro/reviews/` and merged gate status | `GateLedger._records/check`, `gate.sha`, `blueprint.BLUEPRINT_PATTERNS`, `RunRecordStore.list_recent` |
| `ui/routes/artifacts.py` | Matched artifact list and diff | `milestones.artifact_diff`, `MilestoneStore.load(create_if_missing=False)` |
| `milestones/artifact_diff.py` | git-based diff of milestone artifact globs | `critic.in_git_repo`, `critic.snapshot_head`, `RunRecordStore.list_recent` |
| `ui/routes/todos.py` | Todo CRUD | `TodoStore` (**M**: atomic save, `update_if`) |
| `ui/routes/memory.py` | Memory status, search, notes | `ConsoleContext.memory`, `BasicMemoryClient.search` (**M**), `store`, `events.redact.redact_text` |
| **M** `orchestrator/chain.py`, `pm.py`, `swarm.py`, `critic.py` | Critic events, worst-verdict propagation, blocking hook | characterization tests first (B1.2) |
| **M** `turns/records.py`, `turns/service.py`, `turns/models.py`, `turns/io.py` | `critic_gates`, `git_head`, `amend`; hook construction; `critic_blocking`; `CRITIC_GATE` key | — |
| **M** `cli.py`, `interactive.py`, `ui/launch.py`, `ui/bootstrap.py`, `ui/routes/project.py`, `ui/runs.py`, `ui/app.py` | Flag plumbing, REPL fail-closed hook, `critic_mode`, router registration | — |
| **M** `review/blueprint.py`, `review/personas.py` | MAE-158 exclusion | — |
| **M** `ui/demo/__init__.py` + fixture | Reviews, git baseline, deep-review off, todos | — |

### 4.2 REST contract (`/api`, e2 additions)

Plan of record for `ui/contract.py` and `docs/api/console-contract-e2.md` (B1.0). Auth, Host and Origin rules, the 64 KiB body cap and the error envelope `{"error", "detail", ...}` are unchanged from e1 (`docs/build-plan-e1-console-mvp.md` §4.2). Every GET answers `404 not_initialized` on an uninitialised project, without creating anything.

| Method and path | Slice | Request | 2xx response | Errors |
|---|---|---|---|---|
| `GET /api/runs/{id}` (**changed**) | B1.2 | — | adds `critic_gates: [CriticGate]`, `git_head: str \| null`; `critic_verdict` normalised (`PASS\|WARN\|BLOCK\|null`) | as e1 |
| `POST /api/runs/{id}/critic-gates/{n}/decision` | B1.3 | `{"decision": "acknowledged" \| "overridden", "note": str \| null}` | `200 {"gate": CriticGate}` | `404 unknown_run \| unknown_gate`, `409 gate_pending` (answer the interaction instead), `422 note_required` (overridden without note), `422 invalid_decision` |
| `GET /api/project` (**changed**) | B1.4 | — | adds `"critic_mode": "advisory" \| "blocking" \| "off"` | — |
| `GET /api/reviews?doc=` | B1.5 | optional doc filter (root-relative) | `{"reviews": [{"id": "<stem>-<sha16>", "doc": "docs/…" \| null, "sha": str, "current": bool, "stale": bool, "personas": [{"persona", "result": "pass" \| "fail" \| "skipped" \| "missing", "counts": {...}, "reason"?, "at", "has_report": bool}]}]}` | — |
| `GET /api/reviews/{review_id}/{persona}` | B1.5 | — | `{"review_id", "persona", "text"}` (redacted) | `404 unknown_review` (id must match `^[A-Za-z0-9._-]+-[0-9a-f]{16}$` and exist; persona must be a known persona id) |
| `GET /api/gates?doc=` | B1.5 | `doc` root-relative, matching `BLUEPRINT_PATTERNS` or a milestone artifact | `{"doc", "sha", "profile": "deep-review", "gate_passed": bool, "problems": [str], "rows": [{"gate": "persona:blind-reader" \| "artifact-critic" \| ..., "kind": "persona" \| "critic", "result", "mode": "review" \| "advisory" \| "blocking", "decision"?, "run_id"?, "at"}]}` | `404 unknown_doc`, `422 doc_out_of_scope` |
| `GET /api/artifacts?milestone=<epic>/<ms>` | B1.6 | — | `{"git": bool, "notice"?: str, "base": {"kind": "run" \| "head", "ref", "run_id"?, "at"?} \| null, "files": [{"path", "status": "added" \| "modified" \| "deleted" \| "untracked", "added": int, "removed": int, "binary": bool}]}` | `404 unknown_milestone` |
| `GET /api/artifacts/diff?milestone=&path=&base=` | B1.6 | `path` optional (one matched file; default all), `base` = `head` or `run:<id>` | `{"git": bool, "notice"?, "base", "files": [{"path", "status", "added", "removed", "binary", "truncated", "diff": str \| null}]}` (`diff` is unified text) | `404 unknown_milestone \| unknown_artifact \| unknown_run`, `504 git_timeout` |
| `GET /api/todos?status=&tag=&all=` | B3.1 | — | `{"todos": [TodoItem]}` | — |
| `POST /api/todos` | B3.1 | `{"title", "description"?, "tags"?}` | `201 {"todo"}` | `422 invalid_todo` |
| `PATCH /api/todos/{id}` | B3.1 | `If-Match: "<updated_at>"`; `{"title"?, "description"?, "status"?, "tags"?}` | `200 {"todo"}` | `404 unknown_todo`, `409 drift`, `422 invalid_status`, `428 if_match_required` |
| `DELETE /api/todos/{id}` | B3.1 | `If-Match` | `204` | as PATCH |
| `GET /api/memory/status` | B3.2 | — | `{"available": bool, "backend": "basic-memory" \| "kuzu" \| null, "project": str \| null, "reason": str \| null}` | — |
| `GET /api/memory/search?q=&limit=10` | B3.2 | `q` 1-200 chars, `limit` 1-25 | `{"results": [{"title", "permalink", "snippet"}]}` | `503 memory_unavailable`, `504 memory_timeout`, `422` |
| `POST /api/memory/notes` | B3.2 | `{"content", "note_type": "note" \| "decision" \| "gotcha" \| "milestone"}` | `201 {"title", "permalink" \| null, "path": "memory/<slug>.md"}` | `503`, `504`, `422 secret_detected \| empty_note` |

**New bus events** (e2): `chain.critic_gate` (payload enriched, DN-e2-5; now also from turn, artifact and swarm critics), `critic.decision {run_id, n, decision, note, decided_by}` (B1.3 and B1.4), `todo.updated {id, status}` (B3.1). The `critic.gate` interaction travels on the existing `interaction.requested` / `interaction.resolved` events with `key: "critic.gate"`.

### 4.3 Drift between the design and `main` (each needs a design §15 entry when its PR lands)

| # | Design says | Code says | Plan |
|---|---|---|---|
| 1 | Critic emit at `chain.py:711` (§4, §5.2, Appendix A) | :697 | Update the citations in the §15 entry for B1.2. |
| 2 | Verdict `PASS/WARN/BLOCK` (D-8, Appendix B) | Critic emits `APPROVE` (`critic.py:80`) | Normalise at the boundary (DN-e2-5). |
| 3 | `reviews/<doc>-<sha>/<persona>.md`, `review/blueprint.py:610` (§6) | `.open-maestro/reviews/<doc-stem>-<sha16>/` written at :651 | Use the code's path. |
| 4 | `run.completed` carries `critic_verdict` (Appendix A) | Null for every chained run (`_synthesize` drops it) | Fixed in B1.2. |
| 5 | Artifacts/Diff reads `git diff` over globs (§6) | No base defined | DN-e2-6. |
| 6 | Appendix B has no `critic_gates`, `git_head` | — | Added in B1.2/B1.6 (DN-e2-4). |
| 7 | Demo fixture has "sample persona reviews" (§9) | No `reviews/` in the fixture | B4.1. |

## 5. Frontend

### 5.1 File map additions (`ui/`)

```
ui/src/
  api/
    openapi.json  schema.d.ts         # generated, committed (B1.0)
    gateQueries.ts todoQueries.ts memoryQueries.ts
  screens/
    Gates.tsx  Todos.tsx
    gates/CriticPanel.tsx PersonaReviews.tsx GateLedgerTable.tsx ArtifactDiff.tsx
  components/CriticGateCard.tsx
  lib/diff.ts
  test/routesGates.ts                 # MockRoutes from docs/api/examples/e2/*.json
ui/e2e/demo-walkthrough.spec.ts       # steps 08-09 un-skipped
```

The preview (`docs/prototypes/operator-console-preview.html`, `vGates` at the "Gates & Review" view, `vDiff`, `vTodos`) is the fidelity target: the two tabs, the critic card with findings and **Acknowledge**, the persona list with report paths, the GateLedger table (Gate, Target, Verdict, Mode, Recorded), the diff header `git diff -- <path>` with `+N −M · view only, no Submit PR in v1`, and the existing `.diff` tokens (`--diff-add`, `--diff-add-ink`) in `ui/src/ds/tokens.css`. impl-000 lists each difference between the preview and this plan and rules on it; known ones: the preview's "Phase 2 preview" tags go; Override (not in the preview) is added; the pending `critic.gate` card is new.

### 5.2 Generated types and shared examples

`npm run gen:api` runs `uv run python scripts/dump_openapi.py ui/src/api/openapi.json` and `openapi-typescript` to `schema.d.ts`. e2 code imports types from `schema.d.ts` only; the hand-written e1 `types.ts`/`runTypes.ts` stay for e1 endpoints. `ui/src/test/routesGates.ts` imports `docs/api/examples/e2/*.json` (Vite JSON import; `server.fs.allow` widened to `../docs/api`), so the frontend's mock and the backend's contract test read the same bytes.

## 6. Test plan (design §12)

- **Characterization first.** B1.2 starts with `tests/test_chain.py::test_no_hook_output_identical` and `::test_critic_gate_event_payload_today`, written and green against `main` before any `chain.py`/`pm.py`/`swarm.py` change. B1.4 adds no golden edits: `tests/test_interactive_golden.py` and `tests/test_cli_golden.py` stay byte-identical (`tests/golden/` unchanged; MAE-145 CI guard).
- **Critic BLOCK fixtures (build-003).** `tests/fixtures/scripted/critic-block.yaml` (step 1 writes > 50 lines of `.py`; the critic turn answers `## Verdict: BLOCK` with a two-row Findings table; step 2 writes a marker file) and `critic-warn.yaml`; a `CriticAwareRuntime` already exists in `tests/test_chain.py:345` for unit cases.
- **API contract tests.** `tests/test_api_contract_e2.py` (DN-e2-10); every `tests/test_ui_*.py` keeps `pytest.importorskip("fastapi")` and the authed `httpx.AsyncClient(ASGITransport)` fixture from `tests/ui_console_support.py`.
- **Blocking end to end in pytest.** `tests/test_ui_critic_gate.py` runs `RunManager` with `WebIO`, the scripted runtime and `critic-block.yaml` (chain on: the test bypasses demo mode), polls `GET /api/interactions`, resolves, and asserts the record. The SSE half uses `EventFeed.stream()` directly (as in e1 §6: `ASGITransport` buffers whole responses).
- **git.** `tests/test_artifact_diff.py` builds a temp repo with `git init` under `tmp_path` (`GIT_CONFIG_GLOBAL=/dev/null`); skipped with a reason when `git` is absent.
- **Memory.** A fake `bm` executable script in `tmp_path` prepended to `PATH` (search JSON, write JSON, a sleep for the timeout case); no real Basic Memory in CI.
- **Frontend unit.** Vitest + Testing Library with the existing `MockRoutes` fetch stub (`ui/src/test/render.tsx`), fed from `docs/api/examples/e2/`.
- **E2E.** Playwright (Chromium) against `maestro --ui --demo --no-browser --ui-port 0`: walkthrough steps 01-10, smoke for `/gates` and `/todos`, layout at 400 px, no-egress.
- **Integration gate (retro §5 proposal 2).** Before B2 and B3.3 merge, the merged SPA is driven against the real backend (not the mock routes), and before B4.2 merges the full walkthrough runs; the PR cites counts and fix commits.
- **Manual (qa-003).** A real git project with claude-cli: `--critic-blocking` chain that trips the critic (after MAE-191), approve once and reject once; a REPL with `--critic-blocking` stops at the BLOCK without prompting; `maestro --review` on a doc and the Gates screen agree; todos edited from REPL and console concurrently.

Planned tests are listed per AC in `docs/traceability-e2-gates-review.md`.

## 7. Security notes

| Item | e2 handling |
|---|---|
| Diff endpoint path containment | Files come only from the milestone's artifact globs, expanded with `Path.glob` under the root; each result is `resolve()`d and must be `is_relative_to(root)`, must not be under `.git/` or `.open-maestro/`, and symlinks are skipped. `path=` must be one of the matched files (an allow-list, never a filesystem path). Globs containing `..` or absolute paths are ignored with a warning (`milestones.yaml` is agent-writable). git gets `--` before paths, `--no-ext-diff --no-textconv` (no external diff drivers or textconv commands), `--no-optional-locks` (no index refresh write), and runs with `GIT_TERMINAL_PROMPT=0`, a 10 s timeout and output capped per file. |
| Review report access | `review_id` and `persona` are validated by regex and against the listing; the file path is built from them and must resolve under `.open-maestro/reviews/`. Report text is model output: served through `redact_text`, rendered as text (no raw HTML). |
| Memory notes content | 64 KiB body cap (e1 CS-05); `redact_text` run on the content and a note whose redaction changes it is refused (`422 secret_detected`); `bm` is called with an argv list (no shell); notes are written to `<project>/memory/`, which clients may commit, and the UI says where. Search results are redacted before return. |
| Review runs cost | No console trigger in e2 (DN-e2-7); the copy command is shown with a cost note. If DN-e2-7 is overridden: confirm sheet with the cost warning, run lock held, disabled in demo, cancellable. |
| Blocking gate and the lock | A paused chain holds `run.lock` for up to 30 minutes; timeout or Esc rejects (fail-closed, DN-e2-2). The REPL never auto-approves: HeadlessIO's unseeded `confirm` is `False`. |
| Decision integrity | Decisions are appended, never edited; each carries `surface` and `decided_by`. Records are rewritten atomically (`_atomic_write`) under a per-run lock so a decision cannot race the run's own finalize. |
| Demo isolation | `MAESTRO_DEEP_REVIEW=off` added; the baseline commit uses an isolated git config and no hooks; `no-egress.spec.ts` must stay green. |
| Open from the e1 scan | MAE-179 (session cookie reaches other loopback ports) and MAE-180 (token in browser argv on Linux) are unchanged by e2; the new mutation endpoints inherit the same auth and Origin checks. impl-005 re-scans before e2 closes. |

## 8. Open questions register (e2)

| ID | Question | Owner (role) | Needed by | Status |
|---|---|---|---|---|
| OQ-e2-1 | Accept DN-e2-1..15 (several need a design §15 entry: DN-e2-4, DN-e2-5; AC edits: DN-e2-15) | Product owner (with user) | impl-000 | Open |
| OQ-e2-2 | Should a `rejected` critic gate also add a blocker to the run's milestone (so the board shows it)? Recommendation: no in e2; the Gates screen lists unresolved BLOCKs first | Product owner | B1.4 | Open |
| OQ-e2-3 | Which milestone does a free-form Ask run's critic gate belong to on the Gates screen (no `milestone_id` on the record)? Recommendation: listed under "Unassigned runs" | Product owner | B2.1 | Open |
| OQ-e2-4 | Is the persona report directory for a doc that has since changed (stale sha) shown, hidden, or shown greyed? Recommendation: shown greyed as `stale` | Product owner | B1.5 | Open |
| OQ-e2-5 | Should `git_head` capture also run for the one-shot CLI records (MAE-162 path)? Recommendation: yes, same `RunRecorder` | Tech lead | B1.6 | Open |
| OQ-e2-6 | Release version for e2 (programme plan §9 proposes 4.1.0) | Maintainer | release-001 | Open |
| OQ-e1-9 (carried) | A pending interaction holds the run lock for up to 30 minutes; `critic.gate` adds a second case | Product owner | B1.4 | Open |
