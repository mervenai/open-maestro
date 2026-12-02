# Blocking Critic Gate Specification

- **Date:** 2026-12-03
- **Version:** 0.2.4
- **Status:** Decided for build (behaviour from DN-e2-1..5 and DN-e2-16 in the build plan; refinements R1-R3 accepted and decisions D-A and D-B taken by the PM on 2026-12-02; two open items in §9, neither blocking)
- **Cited commit:** every `path:line` below was checked against `main` at **`8cb1c0a`**. Since `5d44ff0`, the commit v0.2.1 and v0.2.2 cited, only two cited files moved: `cli.py` (+75 lines from MAE-248, #88) and `turns/models.py` (+1); their cites are updated here. Cites name the symbol first and the line second (`chain.py::_run_critic_pass (:1200)`), so a reader on a later commit can still find the code.
- **Owner:** PM (Operator Console). Decision owner for open items: Product owner.
- **Story:** MAE-132 (blocking and gate record), with MAE-204 (chain verdict on the record); this document's review-gate PASS is MAE-161's evidence
- **Related:** `docs/build-plan-e2-gates-review.md` (DN-e2-1..5, DN-e2-16; §3.1 rows B1.2, B1.3, B1.4, B1.4a; §4.1, §4.2, §6), `docs/build-plan-e1-console-mvp.md` (§8: OQ-e1-9, the interaction timeout and the run lock), `docs/ui-operator-console-design-2026-11-26.md` (§7.4 TurnService, §7.5 OperatorIO, §7.9 run records, §13.1, §15), `docs/api/console-contract-e2.md`, `docs/maestro-user-stories.csv` (MAE-132, MAE-204)

### Document status (read this first)

1. **Verdict:** build `--critic-blocking` as specified here: on a BLOCK verdict from the per-step code critic, between two chain steps, the chain pauses on a `critic.gate` confirm; approve continues, reject or no answer stops the chain and fails the run with `critic_rejected`; with the flag off, terminal output and chain control flow do not change.
2. **Open items:** 2, both in §9. Critical 0, High 0, Medium 1 (OQ-e1-9, owner: Product owner), Low 1 (OQ-e2-2, owner: Product owner). **Decided in v0.2.3:** D-A (the live `critic.gate` card ships in B1.4 as the existing interaction card; the title count and toast are B2.3) and D-B (the gate counter restarts per run, not per `handle` call), both by the PM on 2026-12-02 (§9). **Resolved earlier:** CB-1 (live card data), CB-2 (bare `VERDICT: BLOCK`, folded into B1.2), and refinements R1-R3, accepted by the PM.
3. **Blocking items:** none. Neither open item blocks this spec or B1.4; each has a recommendation that stands unless the Product owner decides otherwise.
4. **First open blocker and its fix:** there is no open blocker.
5. **Changed since v0.2.3** (the version the third and fourth live reviews read; run 4's findings are in `docs/qa/mae-161-live-review-2026-12-02.md` §7), wording only: the §10 v0.2 row now says only that R3's counter lives on `ProjectManager`, not `ChainExecutor`, and points to v0.2.2 and D-B for its per-run scope; §5.3 says where a gate's `n` comes from (the recorder numbers the run's `chain.critic_gate` events) and §5.2 says the `ProjectManager` counter counts the same events; §1, §2, §5.1 and §5.3 gain clarifications on the advisory critics' timing, why `APPROVE` is normalised on read, which `critic` name each path sends, and why a post-hoc decision cannot race a live one. No behaviour, tag or cite changed; cites remain checked on `8cb1c0a`. Full list in §10.
6. **Owners:** document owner: PM. Open decisions: Product owner (both open §9 items). D-A and D-B: PM (decided).
7. **Final vs conditional:** §1-§8 are **final** (decided behaviour; each code statement tagged **[built]**, true at `8cb1c0a`, or **[planned: B1.x / B2.x]**, the slice that delivers it). §9 is **conditional** only in its two open items, which may change §1 (OQ-e2-2) or the §4.2 step 12 wording (OQ-e1-9); its CB-1, CB-2, D-A and D-B rows are decided and final. §10 is history.
8. **Excluded:** no pause on WARN, PASS, the last step, the advisory critics or a planner-chosen `code-critic` step; no prompt in the REPL or one-shot CLI; no auto-revert; no numeric critic confidence; no per-run console toggle; no milestone blocker from a rejected gate (recommended; OQ-e2-2 open). Detail in §1.
9. **External dependencies:** no external service or network contract. Two in-repo contracts: the `OperatorIO` protocol (`src/open_maestro/turns/io.py::OperatorIO (:72)`) and the console API contract (`docs/api/console-contract-e2.md`, models in `src/open_maestro/ui/contract.py`).
10. **Corrections:** open a pull request against this file, or comment on the MAE-132 ticket; the PM triages them.

---

## 1. Context, objective and scope

A chain runs agent steps one after another. After a step that changed source code, a code-critic pass reviews that step's diff and returns `APPROVE`, `WARN` or `BLOCK` **[built]** (`src/open_maestro/orchestrator/chain.py::ChainExecutor.execute (:899-920)`, verdict parsed in `::_run_critic_pass (:1268)`). Today every verdict is advisory: a BLOCK appends a banner to the step's text and the next step still runs **[built]** (`chain.py::_run_critic_pass (:1270-1275)`). The code-critic agent's own protocol says a BLOCK should halt and wait for direction (`agents/code-critic.md:96`), but nothing in the chain waits.

**Objective.** Give the operator an opt-in way to stop a chain at a BLOCK "before more code is written" (MAE-132), without changing any behaviour when the option is off.

**In scope: the blocking critic.** With `--critic-blocking` on, a BLOCK verdict from the per-step code critic after step *step* of *total* (*step* < *total*) pauses the chain before step *step*+1 starts and asks the operator to approve or reject **[planned: B1.4]**.

**Non-goals.**

- No pause on WARN or PASS, ever **[planned: B1.4]**.
- No pause after the last step: a BLOCK there is recorded with `mode: blocking` and no live decision **[planned: B1.4]**, and can be overridden later through the post-hoc decision endpoint (§5.3) **[planned: B1.3]** (DN-e2-1).
- No pause on the advisory critics: the single-agent code critic, the artifact critic and the swarm aggregate critic each run once, after the work they review is done (in chain mode the artifact critic runs after the chain's final step, §5.1); they are recorded and can be acknowledged post hoc, never paused **[planned: B1.2]**.
- A planner-chosen `code-critic` **step** is a step, not a critic pass: it gets no git baseline and no critic pass (`chain.py::ChainExecutor.execute (:863)`, `agent.id != "code-critic"`) **[built]**, emits no `chain.critic_gate`, creates no gate and never pauses. Its own verdict reaches the step row through `step_record` (`chain.py::step_record (:253-255)`) **[built]**.
- The REPL and the one-shot CLI never prompt: with the flag on they stop the chain at the first BLOCK, except after the last step, fail closed **[planned: B1.4]** (DN-e2-3).
- No auto-revert of the BLOCKed step's changes, no numeric critic confidence (design D-8), no per-run toggle in the console.
- No milestone blocker from a rejected gate (recommended; OQ-e2-2 open, §9).

## 2. Vocabulary

| Term | Meaning |
|---|---|
| **step / total** | A chain step's 1-based index and the plan's step count, as in `chain.step_started` and `chain.step_completed` (`chain.py::ChainExecutor.execute (:846-856, :948)`) **[built]**. |
| **Gate**, **gate number `n`** | One critic pass in one run. `n` is its 1-based position among the run's `chain.critic_gate` events, and is used only for gates. `step` and `n` are independent: a step whose agent cannot mutate, or whose diff `should_trigger` rejects, has no critic pass and no gate, so step 3 may carry gate 1. In Python structures the gate number is the field `gate`; in the record, the `critic.decision` event and the URL it is `n`. |
| **Verdict** | `PASS`, `WARN` or `BLOCK` at the API, event and record boundary. The critic writes `## Verdict: APPROVE` (`agents/code-critic.md:70`), which `parse_verdict` returns as `APPROVE` **[built]** (`src/open_maestro/orchestrator/critic.py::_VERDICT_RE (:80)`, `::parse_verdict (:372-375)`); it is normalised to `PASS` at the boundary, and stored records holding `APPROVE` are normalised on read, never rewritten **[planned: B1.2]** (DN-e2-5). Terminal text keeps `APPROVE`. Why: the API, events and record then use one vocabulary (D-8) while the terminal text and the goldens stay as they are (§7), and normalising on read keeps old records valid without a migration. |
| **approve / reject** | The two live answers to a paused gate, recorded as decisions `approved` / `rejected` **[planned: B1.4]**. |
| **acknowledge / override** | The two post-hoc decisions on an ended run's gate, recorded as `acknowledged` / `overridden` **[planned: B1.3]** (DN-e2-4). |
| **decided_by** | `operator` when a person answered; `auto` for a timeout, Esc, a null answer, a fail-closed REPL/CLI stop, or an unseeded `HeadlessIO`. Nothing finer is recorded, because a timeout and Esc both reach the caller as `None` (`src/open_maestro/ui/webio.py::WebIO._ask (:208-212)`) **[built]**. |
| **note** | Optional free text on acknowledge and override. A live decision has no note: the live card is a bool confirm (DN-e2-4), so `note` is `null`. |
| **mode** | `blocking` for a chain-step gate under `--critic-blocking`, else `advisory`. |

## 3. Flag and propagation

| Rule | Status |
|---|---|
| `--critic-blocking` is a process-wide CLI flag, copied into `TurnSettings.critic_blocking` | **[planned: B1.4]** |
| `--critic-blocking` together with `--no-critic-gate` is an argparse error | **[planned: B1.4]** |
| The flag is exported as `MAESTRO_CRITIC_BLOCKING=1`, as `--no-critic-gate` already exports `MAESTRO_CRITIC_GATE=off` (`src/open_maestro/cli.py:689-690`) | export **[planned: B1.4]**; the precedent **[built]** |
| Consoles spawned from the project switcher inherit it through the environment, because their argv is fixed (`src/open_maestro/ui/consoles.py:108`: `--ui --no-browser --ui-port 0`) | argv **[built]**; inheritance **[planned: B1.4]** |
| `GET /api/project` gains `critic_mode: "advisory" \| "blocking" \| "off"`; `ProjectInfo` forbids unknown keys, so the field is added to the model (`src/open_maestro/ui/contract.py::ProjectInfo (:222-232)`), then to `docs/api/openapi.json`, `ui/src/api/schema.d.ts` and the `tests/fixtures/api/project.json` example | **[planned: B1.4]** |
| The demo sets `MAESTRO_CRITIC_GATE=off` (`src/open_maestro/ui/demo/__init__.py:233`), so the demo reads `critic_mode: off` and never pauses | env **[built]**; field **[planned: B1.4]** |
| Swarm cannot pause: its aggregate critic runs once after every worker has finished (`src/open_maestro/orchestrator/swarm.py:848-869`) | **[built]** |
| A read-only console turn does not chain unless the request sets `chain` explicitly (`src/open_maestro/ui/routes/runs.py::default_chain (:83-94)`, `:170-174`), and a scripted pin forces chain and swarm off (`:176-177`), so neither pauses | **[built]** |

## 4. The pause

### 4.1 The hook

`ChainExecutor.__init__` gains `critic_gate_hook: CriticGateHook | None = None`; `ProjectManager` takes the same parameter and passes it to the `ChainExecutor` it builds (`src/open_maestro/orchestrator/pm.py::ProjectManager._execute_once (:838-846)`) **[planned: B1.4]**. `orchestrator/` never imports `turns.io`. Today `ChainExecutor.__init__` has no such parameter (`chain.py::ChainExecutor.__init__ (:795-815)`) and `TurnService` builds `ProjectManager` without one (`src/open_maestro/turns/service.py::TurnService._run (:537-546)`) **[built]**.

The hook is awaited with `CriticGateInfo(gate, step, total, agent_id, verdict, files, findings, critic)`, where `gate` is the gate number `n` (§5.2). **R1 (accepted):** it returns `CriticGateAnswer(decision: "approve" | "reject", decided_by: "operator" | "auto")` rather than the bare `"approve" | "reject"` of DN-e2-1, because the chain emits `critic.decision` (§5.2) and DN-e2-2 requires `decided_by` on it **[planned: B1.4]**.

**Who builds the hook** (DN-e2-3) **[planned: B1.4]**. `TurnService.__init__` gains an explicit `critic_gate_hook=` keyword. Precedence: **explicit hook > io-derived hook > `None`**.

- **io-derived**: built only when `critic_blocking` is on and no explicit hook was given, and only for an IO that can answer without owning the terminal: `WebIO` and `HeadlessIO`. It calls `esc_as_none(self.io.confirm("critic.gate", message, default=False))` (`src/open_maestro/turns/io.py::esc_as_none (:105-113)` **[built]**).
- **R2 (accepted):** on `HeadlessIO` with no seeded `critic.gate` answer the hook records `decided_by: auto`, since no person answers; the unseeded `confirm` returns `False` **[built]** (`io.py::HeadlessIO.confirm (:134-135)`), so an unattended headless chain rejects. A seeded answer is a caller's pre-supplied decision and is recorded `operator`.
- **Never from `TerminalIO`**: its `confirm` is a questionary prompt (`src/open_maestro/turns/terminal_io.py::TerminalIO.confirm (:89-93)`) **[built]**, and the REPL runs the agent under `TerminalRenderer`'s spinner and Esc-Esc reader (`src/open_maestro/interactive.py::TerminalRenderer (:961)`) **[built]**; a prompt there would fight both.
- **REPL**: `interactive.py` builds `TurnService` with a `TerminalIO` (`interactive.py:1424-1442`) **[built]**; with the flag set it also passes an explicit fail-closed hook that returns `reject` / `auto` and notifies "Chain stopped after step *step*/*total*: critic BLOCK (`--critic-blocking`)" **[planned: B1.4]**.
- **One-shot CLI**: it builds its own `ProjectManager` outside `TurnService` (`cli.py:1070-1079`) **[built]**; with the flag set it passes the same fail-closed hook to `ProjectManager(critic_gate_hook=...)` **[planned: B1.4]**.

### 4.2 Sequence

All of this is **[planned: B1.4]** unless tagged otherwise.

1. `ChainExecutor.execute` (`chain.py::ChainExecutor.execute (:817)`) runs step *step*. If the step's agent can mutate and is not `code-critic`, a git baseline is taken before it (`:863-865`) and, after it, the critic runs when `should_trigger` accepts the step's code changes (`:899-920`; `critic.py::should_trigger (:99-112)`) **[built]**.
2. `_run_critic_pass` (`chain.py::_run_critic_pass (:1200)`) parses the verdict, defaulting to `WARN` when none is found (`:1268`), and emits `chain.critic_gate` (`:1279-1286`) **[built]**; a failed critic pass returns before that and records no verdict (`:1264-1266`) **[built]**, so neither case pauses (fail open). From B1.2 the payload is the full one in §5.1 and the parser also accepts a bare `VERDICT: BLOCK` line (CB-2).
3. If the verdict is `BLOCK`, a hook is set and *step* < *total*, `execute` awaits the hook **before** emitting `chain.step_completed` for the step (`:948`) and before step *step*+1 starts. Otherwise the chain continues as today.
4. The io-derived hook asks `confirm(key="critic.gate", message=..., default=False)`. `OperatorIO.confirm` carries only a key, a message and a default (`io.py::OperatorIO.confirm (:78)`) **[built]**, so the message carries the details (CB-1): "Critic BLOCK (gate *n*) after step *step*/*total* (*agent*): *k* findings in *files*. Approve (Yes) to continue with step *step*+1; reject (No) stops the chain. No answer in *m* minutes = reject." *m* is the answering IO's configured timeout in minutes, read from `WebIO.timeout` (default `INTERACTION_TIMEOUT_SECONDS = 30 * 60`, `webio.py:38`, set in `WebIO.__init__ (:145)`) **[built]**, not hard-coded; an IO without a timeout omits the last sentence.
5. On `WebIO` the confirm becomes a pending interaction (`GET /api/interactions`, SSE `interaction.requested`) and waits up to that timeout; the console shows it as the existing interaction card (§6, D-A). A timeout and a `null` answer both return `None` with `outcome: "cancelled"` (`webio.py::WebIO._ask (:208-221)`) **[built]**.
6. Answer mapping (DN-e2-2): `True` = approve (`operator`); `False` = reject (`operator`, except the `False` an unseeded `HeadlessIO` returns, which is `auto` per R2); `None` or `OperatorCancelled` = reject (`auto`), fail closed.
7. The chain emits one `critic.decision` per decision (§5.2), then:
   - **approve**: emits `chain.step_completed` for the step and runs step *step*+1.
   - **reject**: emits `chain.step_completed` for the step, runs no further step, and returns the synthesized result of steps 1..*step* (their output is kept) with `is_error = True`, `metadata["error"] = "critic_rejected"` and `metadata["critic_rejected"] = {"step", "total", "gate"}`.
8. The recorder already turns an `is_error` result's `metadata["error"]` into status `failed` with that error text (`src/open_maestro/turns/records.py::RunRecorder._status (:658-665)`) **[built]**, so on every surface the run ends `failed` / `critic_rejected` with its `steps[]` intact.
9. **One-shot CLI:** it prints the result text (the kept steps and the BLOCK banner), then the session line, and exits `1` because the result `is_error` (`cli.py:1139-1142`, `return 1 if result.is_error else 0`) **[built]**; nothing is prompted. The REPL shows the result and returns to its prompt, as for any failed turn.
10. A rejected turn skips `PromptHistoryStore.record` and `advance_milestone_on_prompt`, so the prompt is not marked as run and the milestone does not advance **[planned: B1.4]**. Today both run after any result of a playbook prompt, an error result included (`service.py::TurnService._run (:654-674)`) **[built]**.
11. A **cancelled** run is not a reject: `WebIO._ask` catches only `TimeoutError` around its wait (`webio.py:208-211`) **[built]**, so a run cancellation propagates as `CancelledError` and the record ends `cancelled` as today.
12. The run lock stays held for the whole pause, up to the IO's timeout (30 minutes by default; OQ-e1-9, §9).

## 5. Events and the run record

### 5.1 `chain.critic_gate`

One event name for every critic pass (DN-e2-5); the name is kept for the existing log line (`ui/src/lib/events.ts:148-153`) **[built]** and the demo script.

| | Today **[built]** | From B1.2 **[planned: B1.2]** |
|---|---|---|
| Emitted by | the chain's per-step code critic (`chain.py::_run_critic_pass (:1279-1286)`), and the scripted runtime when its script lists the event (`src/open_maestro/runtime/scripted.py::EventType (:94)`), as the demo script does | also the single-agent code critic (`pm.py::ProjectManager._run_critic_pass (:1613)`), the artifact critic (`pm.py::ProjectManager._run_artifact_critic_pass (:1684)`) and the swarm aggregate critic (`swarm.py::_aggregate_critic (:949)`), none of which emits an event today |
| Payload | `{verdict, step_agent, files}` | the demo-script shape `{verdict, critic: code-critic \| artifact-critic, mode, step_agent, files, findings: [{loc?, text}]}` (`src/open_maestro/ui/demo/script.yaml:94-105`) **plus** `scope: chain \| turn \| swarm`, `step?`, `total?` and `review_path?` |
| Findings | none in the event; `extract_findings` keeps the first 6 non-blank lines after `## Findings`, table header and separator included (`critic.py::extract_findings (:378-396)`), for the terminal text | a new uncapped `parse_findings` that skips the header and separator; `extract_findings` stays for the terminal |

`critic` names the critic agent, not the path: the chain's per-step critic, the single-agent code critic and the swarm aggregate critic all run the `code-critic` agent and send `critic: code-critic`, told apart by `scope`; only the artifact critic sends `artifact-critic`.

**Artifact critic in chain mode** (DN-e2-16). Today both the single-agent code critic and the artifact critic sit under `not ctx.executed_as_chain` (`pm.py::ProjectManager._execute_once (:953-975)`, artifact pass at `:978-993`) **[built]**, and `TurnRequest.chain` defaults to `True` (`src/open_maestro/turns/models.py:88`) **[built]**, so a chained turn never gets an artifact verdict. From B1.2 the artifact critic runs once after the chain's final step, over the artifacts changed since the chain started, `scope: chain`, `mode: advisory`; it never pauses **[planned: B1.2]**.

### 5.2 `critic.decision`

`{run_id, n, decision: approved | rejected | acknowledged | overridden, note, decided_by: operator | auto}` on the bus and in the run's NDJSON log, one per decision. Live decisions come from `ChainExecutor` **[planned: B1.4]**; post-hoc ones from the decision endpoint **[planned: B1.3]**. `run_id` is added by the bus for events inside a run **[built]** (`src/open_maestro/events/bus.py::EventBus.emit (:61-62)`).

**R3 (accepted, with the critic's correction; per run, confirmed by D-B): the gate counter lives at run level.** `ProjectManager` keeps the count of `chain.critic_gate` events emitted in the current run, keyed on the bound run id (`turns/context.py::bound_run_id (:34)`, held by `TurnService.run` for the whole run); it restarts at 1 when the run id changes, not when `handle` starts. Both surfaces that run a turn bind one: `TurnService.run` (`service.py:257`) and the one-shot CLI (`cli.py:1130`, `with bound_run_id(rid), lock, recorder:`) **[built]**, so one CLI invocation is one run. It hands each `ChainExecutor` it builds a way to take the next number, which goes into `CriticGateInfo.gate` and the live `critic.decision`'s `n` **[planned: B1.4]**; it counts the same `chain.critic_gate` events that the recorder numbers (§5.3), so the two agree. It cannot live on `ChainExecutor`: after a quota fallback, `ProjectManager.handle` calls `_execute_once` again within the same run (`pm.py::ProjectManager.handle (:484-547)`), and `_execute_once` builds a new `ChainExecutor` (`:838`) **[built]**, so an executor-local count would restart at 1 while the recorder keeps counting the first attempt's gates. A per-`handle` count would fail the same way: on the MAE-203 dead-session retry `TurnService._run` calls `handle` a second time in the same run (`turns/service.py::TurnService._run (:584-600)`) **[built]**. Every critic path that emits `chain.critic_gate` from B1.2 takes its number from the same counter, so `n` equals the recorder's numbering.

### 5.3 `critic_gates[]` on the run record

Today `RunRecorder._on_event` keeps `agent.selected`, `notice`, usage events and permission denials in memory, and appends **every** event of the run, those included and `chain.critic_gate` among them, to the NDJSON log (`records.py::RunRecorder._on_event (:421-440)`) **[built]**. The record's `critic_verdict` is copied from the result's metadata (`:486`) **[built]**, and a chain already fills it: `step_record` takes each step's `critic_verdict` (`chain.py::step_record (:253-255)`) and `apply_step_totals` stores the worst one (`chain.py::apply_step_totals (:375-377)`, rank `_VERDICT_RANK (:187)`), called from `_synthesize` (`:1425`) **[built]**. The existing record fields `steps[]` (with per-step `verdict` and `handoff`), `notices[]`, `usage_partial` and `chained` (`records.py::RunStep (:89-121)`, `::RunRecord (:176-193)`) **[built]** are unchanged by this spec.

From B1.2 the recorder collects `chain.critic_gate` events in memory and writes them at finalize as `critic_gates: [CriticGate]` (models in `turns/critic_gates.py`, imported by `ui/contract.py`), each `{n, scope, step, total, step_agent, critic, mode, verdict, files, findings: [{loc?, text}], review_path?}` (DN-e2-4) **[planned: B1.2 (PR #86)]**. A gate's `n` is its 1-based order among the run's `chain.critic_gate` events, assigned by the recorder; the event payload carries no `n` (§5.1) **[planned: B1.2 (PR #86)]**. `critic_verdict` becomes the worst of the gates' verdicts **and** the result's own metadata verdict, so a BLOCK that had no gate event (for example from a planner-chosen `code-critic` step, §1) is never outranked by a milder gate **[planned: B1.2 (PR #86)]**. Each gate gains `decisions: [{decision, note, at, surface, decided_by}]` in B1.3 and B1.4, an additive field. From B1.4 the recorder collects live `critic.decision` events into the matching gate's `decisions` **[planned: B1.4]**: `at` is the recorder's clock when it receives the event (`records.py::_now (:124)`), and `surface` is the run's `RunRecord.surface` (`:151`). A post-hoc decision takes `at` from the endpoint's clock and `surface: ui`.

**Post-hoc decisions** **[planned: B1.3]**: `POST /api/runs/{id}/critic-gates/{n}/decision {decision: acknowledged | overridden, note?}` answers `409 run_in_progress` unless the record's status is terminal (anything but `queued` and `running`; `awaiting_input` is terminal here, because that record is already finalized: the turn ended with questions for the operator), `404 unknown_run | unknown_gate`, `422 invalid_decision`; otherwise it appends the decision, rewrites the record atomically through a new `RunRecordStore.amend`, and emits `critic.decision`. The reason for the terminal-only rule is **[built]**: `finalize` rewrites the YAML from the recorder's in-memory record (`records.py::RunRecordStore.finalize (:263-276)`), so an amend during the run would be lost, and REPL runs finalize in another process. Decisions are appended, never edited. A live gate pauses inside a run whose record is still `running` (the store writes `running` when the run opens) **[built]**, so the endpoint answers `409` for as long as a live confirm can be pending, and a post-hoc decision never races a live one.

**Retention.** Records are pruned to the newest 200 (`records.py::DEFAULT_KEEP (:48)`, `::RunRecordStore.prune (:313)`) **[built]**; a gate and its decisions age out with their run.

**Gates view merge** **[planned: B1.5]**. `GET /api/gates?doc=` merges, at read time, the review ledger's persona rows with critic rows from retained records whose gate `files` include the doc. The ledger is `GateLedger` in `src/open_maestro/review/gate.py`: append-only, keyed by the doc's sha256 prefix (`gate.py::sha (:91-92)`), gate names limited to `THRESHOLDS` (`:40-59`), `check(doc, "deep-review")` decides a pass (`::GateLedger.check (:208-221)`) **[built]**. Its records are read today only through the private `_records` (`:129`) **[built]**; B1.5 adds a public `GateLedger.history(doc)`, and rows written by `carry()` (`::GateLedger.carry (:231-266)`, which stores `carried_from` at `:260`) **[built]** show as `carried`, not `missing`. A critic row carries the doc's current `sha` and `current: bool` (true only when its run ended after the doc's last ledger record). Critic verdicts are never written to the ledger, because `check()` drives milestone completion (DN-e2-4).

## 6. Console surfaces

| Surface | Behaviour | Status |
|---|---|---|
| Live log | `chain.critic_gate` renders as one line, e.g. "WARN · artifact-critic · 2 findings · advisory" (`ui/src/lib/events.ts:148-153`) | **[built]** |
| Run detail | critic verdict badge (`ui/src/screens/RunDetail.tsx:150-154`) and a per-step Verdict column (`:52`) | **[built]**; the badge links to the run's gates on the Gates & Review panel **[planned: B2.1]** |
| Live `critic.gate` card (D-A) | the existing generic card (`ui/src/components/PendingInteractionCard.tsx::PendingInteractionCard (:28)`) renders any pending `confirm` as its message with Yes / No (`:49-55`), in the Inbox (`ui/src/screens/Inbox.tsx:171`) and on Run detail (`ui/src/screens/RunDetail.tsx:319`) **[built]**. The `critic.gate` confirm appears there with no UI change: the message carries verdict, gate, step, files, finding count and deadline (§4.2 step 4); Yes approves, No rejects; no note field | card **[built]**; `critic.gate` shown on it **[planned: B1.4]** |
| Dedicated `critic.gate` card | Approve / Reject labels and the full findings, joined from the run's `chain.critic_gate` events by `run_id` and gate number *n* (the *n*-th such event of the run, counted as the recorder counts). `Interaction.context` (`ui/contract.py::Interaction (:576-589)` has no such field today **[built]**) is added only if B2.3 finds the join insufficient (CB-1) | **[planned: B2.3]** |
| Inbox badge | counts pending interactions, so a pending `critic.gate` counts (`ui/src/state/store.ts:276`) | **[built]** |
| Title count and toast | a pending `critic.gate` prefixes `document.title` with "(1)" and shows a toast; no OS notification (OQ-2 closed, DN-e2-14); polish, not needed for B1.4 (D-A) | **[planned: B2.3]** |
| Gates & Review panel | lists gates by run, unresolved BLOCKs first; Acknowledge / Override with an optional note on ended runs; the nav item is a placeholder today (`ui/src/layout/Shell.tsx:99`) | placeholder **[built]**; panel **[planned: B2.1]** |
| Launch confirm sheet | shows "Critic: blocking", "advisory" or "off" read-only from `critic_mode` | UI **[planned: B2.3]**; B1.4 adds only the `critic_mode` field (§3) |

## 7. Golden-safety invariant: terminal text, chain control flow and golden output unchanged; the event stream and record gain additive fields from B1.2

**Flag off ⇒ no change in terminal text, chain control flow or golden output.** Without `--critic-blocking`, no hook is built, `critic_gate_hook` is `None`, and `ChainExecutor.execute` takes today's control path **[planned: B1.4]** (DN-e2-1). What does change from B1.2, flag on or off, is additive: the richer `chain.critic_gate` payload (§5.1), the new events from the advisory critics, `critic_gates[]` on the record (§5.3), and therefore more lines in `--stream` NDJSON output.

Code paths that must not print or prompt anything new:

- `TerminalIO.confirm` (`terminal_io.py::TerminalIO.confirm (:89-93)`): never reached from a critic gate, in any mode, because no hook is ever derived from `TerminalIO`.
- The terminal critic text: "Code review (code-critic): {verdict}" and the BLOCK banner in the chain (`chain.py::_run_critic_pass (:1270-1275)`), the single-agent critic (`pm.py::ProjectManager._run_critic_pass (:1675)`), and the swarm banner (`swarm.py::_aggregate_critic (:1017-1021)`) keep their wording and `APPROVE`; normalisation to `PASS` happens only at the event, record and API boundary.
- `TerminalRenderer` (`interactive.py::TerminalRenderer (:961)`): no prompt under the spinner.

Guards:

- `tests/test_interactive_golden.py` and `tests/test_cli_golden.py` stay byte-identical. B1.2's additive events cannot reach them, whether or not a case runs with `--no-chain` (`tests/test_interactive_golden.py:290`, `tests/test_cli_golden.py:313`): neither golden pins the event stream or the run's NDJSON log. The REPL golden pins the transcript, prompt history, milestone statuses, sessions and runtime calls (`tests/golden/interactive/README.md`), and the CLI golden excludes `.open-maestro/runs/` (`tests/test_cli_golden.py:7-8`) **[built]**. Their fake runtimes return fixed text and change no source file, so no critic pass runs in them. They guard the REPL and CLI output, not the chain.
- The chain is guarded by characterization tests written against `main` before any `chain.py` change: `tests/test_chain.py::test_no_hook_output_identical` (result text, step order and runtime calls identical with the hook absent) and `::test_critic_gate_event_payload_today` **[planned: B1.2]**. Neither exists on `main` today.
- `tests/test_turn_service.py`: a `TurnService` built with a `TerminalIO` and no explicit hook has no hook **[planned: B1.4]**.

## 8. Verification plan

**Unit proof, no console** **[planned: B1.4]**: `tests/test_critic_blocking.py` reuses `GateRuntime` (`tests/test_chain.py::GateRuntime (:371-403)`, which answers `## Verdict: BLOCK` to any prompt containing "Review the implementation") and the `_run_chain` helper (`tests/test_chain.py::_run_chain (:434-452)`, which patches `select_runtime_for_task`, `create_runtime` and `snapshot_head` and passes the `HandoffPlan` directly, so no planner call is made) **[built]**. Cases:

1. A 2-step chain whose critic returns BLOCK after step 1 awaits the hook exactly once, with `CriticGateInfo(gate=1, step=1, total=2, ...)`.
2. Approve → step 2 runs; one `critic.decision` `approved`.
3. Reject → step 2 never runs; the result `is_error` with `error: critic_rejected` and `critic_rejected = {step: 1, total: 2, gate: 1}`; step 1's output is kept.
4. `None` and `OperatorCancelled` → reject, `decided_by: auto`.
5. WARN (a `GateRuntime` variant) never calls the hook.
6. A BLOCK after the last step never calls the hook and is recorded `mode: blocking` with no decision.
7. Hook absent → identical to the characterization test.
8. A rejected playbook turn leaves prompt history and milestone status untouched.
9. Run-level numbering: a first `_execute_once` that emits one gate and then fails on quota, followed by a fallback attempt that BLOCKs, calls the hook with `gate=2`.
10. A planner-chosen `code-critic` step that writes `## Verdict: BLOCK` never calls the hook.

**Turn service and CLI** **[planned: B1.4]**: `tests/test_turn_service.py` (explicit hook wins over io; no io-derived hook for `TerminalIO`; an unseeded `HeadlessIO` rejects with `decided_by: auto`); `tests/test_cli.py` (`--critic-blocking --no-critic-gate` is an argparse error; a one-shot `maestro --critic-blocking "..."` over a patched BLOCK chain stops after step 1 without prompting, prints step 1's output and exits 1; `MAESTRO_CRITIC_BLOCKING` is exported).

**Console proof in pytest** **[planned: B1.4]**: `tests/test_ui_critic_gate.py` runs `RunManager` with `WebIO` and a non-scripted runtime name whose `create_runtime` is patched to `GateRuntime`: the `critic.gate` confirm appears in `GET /api/interactions` and as `interaction.requested`, its message names the gate, step and deadline, the run stays `running` until `POST /api/interactions/{id}`, and the decision lands in `critic_gates`.

**Post-hoc decisions** **[planned: B1.3]**: `tests/test_ui_gates.py` (acknowledge a WARN; override a BLOCK with and without a note; `409 run_in_progress` on a running record, including one with a pending `critic.gate`; `critic.decision` in the NDJSON log and on SSE).

**Console proof on a scripted runtime** **[planned: B1.4a]**. MAE-191 (chain steps honour the runtime pin) is Done (v4.0.1). B1.4a adds a `ScriptedRuntime` selector keyed by agent id and critic pass: a `turn_id` selector already exists (`scripted.py::ScriptedRuntime._selected_turn (:306-327)`) **[built]**, but chain steps pass no id, because each chain step and critic pass builds a fresh runtime (`chain.py::ChainExecutor._make_runtime (:1103-1114)`) that starts at turn 0 (`scripted.py:264`, `:340-341`) **[built]**; and scripted pins force chain off (`routes/runs.py:176-177`) **[built]**. Until B1.4a lands, `tests/test_ui_critic_gate.py::test_scripted_console_chain_pauses` is skipped; it is not required for the e2 exit (build plan X-3).

**qa-003 round N** (real runtime, after B1.4 merges): in a scratch git project with `maestro --ui --critic-blocking` and a chain whose critic returns BLOCK, the tester observes: the Inbox badge rises; the interaction card (D-A) shows the `critic.gate` message with its deadline; approving once continues to the next step; rejecting once ends the run `failed` / `critic_rejected` with no prompt-history entry and an unchanged milestone; a REPL started with `--critic-blocking` stops at the BLOCK without prompting; `GET /api/project` reads `critic_mode: blocking`. The title count and toast are checked in the B2.3 round.

## 9. Risks and open questions

| ID | Question or risk | Severity | Owner (role) | Needed by | Recommendation | Status |
|---|---|---|---|---|---|---|
| CB-1 | The live card needs the gate's findings and files, but `confirm` carries only a message (`io.py::OperatorIO.confirm (:78)`) and the `Interaction` model has no field for them (`contract.py::Interaction (:576-589)`). | Medium | Tech lead | B1.4 merge | Render the details into the confirm message; the B2.3 card joins the run's `chain.critic_gate` event by `run_id` and gate number; `Interaction.context` only if B2.3 needs it. | **Resolved** 2026-12-02 (PM): as recommended; §4.2 step 4, §6. Slices per D-A. |
| CB-2 | An unparsed verdict becomes `WARN` and a failed critic pass records none (§4.2 step 2), so neither pauses. MAE-204's text "VERDICT: BLOCK" (no `## Verdict:` heading) does not match `_VERDICT_RE` (`critic.py:80`). | Medium | Tech lead | B1.4 merge | Accept a bare `VERDICT: BLOCK` line in `parse_verdict`. | **Resolved** 2026-12-02 (PM): folded into B1.2, being implemented on `feat/e2-B1.2`. |
| OQ-e1-9 | A paused chain holds the run lock for up to the interaction timeout (30 minutes by default). Carried from `docs/build-plan-e1-console-mvp.md` §8 (needed by B9 there); re-targeted to B1.4 in `docs/build-plan-e2-gates-review.md` §8. | Medium | Product owner | B1.4 | Accept for local single-user use; from B1.4 the interaction card states the deadline in the `critic.gate` message (D-A). | Open (carried; not blocking) |
| D-A | Fidelity, live review run 2: §8's qa-003 check and OQ-e1-9's mitigation were due at B1.4, but the live card was B2.3. | Medium | PM | B1.4 | Show `critic.gate` in B1.4 on the existing interaction card; the title count, toast and dedicated card stay B2.3. | **Decided** 2026-12-02 (PM): as recommended; §4.2, §6, §8. |
| D-B | Does R3's gate counter restart per run or per `handle` call? A dead-session retry calls `handle` twice in one run (`turns/service.py::TurnService._run (:584-600)`). | Medium | PM | B1.4 | Per run (v0.2.2). | **Decided** 2026-12-02 (PM): per run; §5.2. |
| OQ-e2-2 | Should a `rejected` gate add a blocker to the run's milestone? A post-hoc override of a BLOCK changes nothing beyond the record (no milestone or ledger effect). | Low | Product owner | B1.4 | No in e2; the Gates panel lists unresolved BLOCKs first. | Open (not blocking) |

## 10. Change history

| Version | Date | Change |
|---|---|---|
| 0.1 | 2026-12-02 | First draft (DN-e2-12), written after the DN-e2-1..5 and DN-e2-16 decisions; code citations checked against `main` at `fc2cbb3`. |
| 0.2 | 2026-12-02 | After the fidelity critique (WARN) and PM decisions. **Re-cited on `main` at `db536e3`** (after #81, which shifted `chain.py`, `pm.py`, `turns/service.py` and `RunDetail.tsx`), symbol-first; every cite checked by script. R1 accepted (`CriticGateAnswer`; `CriticGateInfo` gains `gate`); R2 accepted (unseeded `HeadlessIO` → `decided_by: auto`); R3 accepted with the critic's correction: the gate counter lives on `ProjectManager`, not `ChainExecutor`, because a quota fallback re-runs `_execute_once` with a new `ChainExecutor` (§5.2; its per-run scope is v0.2.2 and D-B). CB-1 resolved (details in the confirm message; card joins by run and gate number); CB-2 folded into B1.2. Terminology: `step`/`total` for step indices, `n`/`gate` for the gate number only (§2). A reject result is `is_error` with `metadata["error"] = "critic_rejected"`, so the existing recorder path fails the run on every surface and the one-shot CLI exits 1 (§4.2 steps 7-9). Deadline derived from the IO's timeout. Fixes: the recorder appends every event to the NDJSON; the B1.2 payload is the demo shape plus `scope`, `step`, `total`, `review_path`; `at`/`surface` defined; B1.4a wording (the `turn_id` selector exists, chain steps pass no id); MAE-191 is Done. Re-tags: Launch confirm sheet UI → B2.3; Run detail badge link → B2.1. New non-goal: a planner-chosen `code-critic` step never pauses. §7 heading scoped. Status block rewritten; OQ-e1-9 source added to Related. |
| 0.2.1 | 2026-12-02 | v0.2.1 re-cited on 5d44ff0 for the live review: only lines in `cli.py` moved (+5 lines inside `_run_review_command`, from #80's `StagingError` handling, MAE-158), so three cites moved: `cli.py:609-610` → `:614-615` (`MAESTRO_CRITIC_GATE`), `:990-999` → `:995-1004` (one-shot `ProjectManager`), `:1059-1062` → `:1064-1067` (`return 1 if result.is_error`). No content change. |
| 0.2.2 | 2026-12-02 | Fixes from the first live `--review` run (MAE-161; blind-reader 10/10 with 2 blocking, fidelity 1 contradiction). §5.2 R3: the gate counter is keyed on the bound run id and restarts per run, not per `handle` call, because the MAE-203 dead-session retry calls `handle` twice in one run; this keeps R3's accepted run-level intent. §4.2 step 6: an unseeded `HeadlessIO`'s `False` is `auto`, matching R2. Status item 5 names the v0.2.1 re-cite. §9 OQ-e1-9 states its re-target from B9 to B1.4. |
| 0.2.3 | 2026-12-02 | Fixes from the second live `--review` run (MAE-161; blind-reader 9/10 with 1 blocking, fidelity 1 contradiction and 4 should-fix; `docs/qa/mae-161-live-review-2026-12-02.md` §3) and PM decisions D-A and D-B. D-A: the live `critic.gate` card is the existing interaction card from B1.4 (§4.2 steps 4-5, §6, §8, §9 CB-1 and OQ-e1-9); the title count, toast and dedicated card stay B2.3. D-B: per-run counter confirmed; the v0.2 row's counter wording annotated (0.2.4 rewrites that clause). R3 cites the one-shot CLI's bound run (`cli.py:1130`). §4.2 step 10 re-tagged planned. §7 golden argument restated. §1 last-step override → B1.3. §5.3 aligned with B1.2 (PR #86): `critic_verdict` includes the result's own verdict, gate rows carry `review_path?`, `decisions` arrive in B1.3/B1.4. Status item 5 now "Changed since v0.2.2". Re-cited on `8cb1c0a` (after MAE-248, #88): `cli.py:614-615` → `:689-690`, `:995-1004` → `:1070-1079`, `:1064-1067` → `:1139-1142`, `turns/models.py:87` → `:88`; every other cite unchanged since `5d44ff0`. |
| 0.2.4 | 2026-12-03 | Wording fixes from the fourth live `--review` run (MAE-161; blind-reader 10/10 with 8 confusions and 2 blocking, fidelity not run: account session limit; `docs/qa/mae-161-live-review-2026-12-02.md` §7). The v0.2 row's R3 clause now reads "the gate counter lives on `ProjectManager`, not `ChainExecutor`" with its per-run scope pointed to v0.2.2 and D-B, so the earlier per-handle wording no longer appears; status item 5's note on that row is dropped. §5.3: the recorder assigns a gate's `n` (its 1-based order among the run's `chain.critic_gate` events; B1.2, PR #86). §5.2: the `ProjectManager` counter counts the same events, so the two agree (R3). Minor clarifications: §1 advisory critics' timing; §2 why `APPROVE` is normalised on read; §5.1 `critic` names the agent, `scope` the path; §5.3 why `awaiting_input` is terminal and why a post-hoc decision cannot race a live one. Status item 5 now "Changed since v0.2.3". No cite changed (still `8cb1c0a`). |
