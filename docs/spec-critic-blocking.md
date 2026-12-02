# Blocking Critic Gate Specification

- **Date:** 2026-12-02
- **Version:** 0.1
- **Status:** Draft (behaviour decided by DN-e2-1..5 and DN-e2-16 in the build plan; open items in §9)
- **Owner:** PM (Operator Console)
- **Story:** MAE-132 (blocking and gate record), with MAE-204 (chain verdict on the record); this document's review-gate PASS is MAE-161's evidence
- **Related:** `docs/build-plan-e2-gates-review.md` (DN-e2-1..5, DN-e2-16; §3.1 rows B1.2, B1.3, B1.4, B1.4a; §4.1, §4.2, §6), `docs/ui-operator-console-design-2026-11-26.md` (§7.4 TurnService, §7.5 OperatorIO, §7.9 run records, §13.1, §15), `docs/api/console-contract-e2.md`, `docs/maestro-user-stories.csv` (MAE-132, MAE-204)

### Document status (read this first)

- **Verdict:** build `--critic-blocking` as specified here: on a BLOCK verdict between two chain steps the chain pauses on a `critic.gate` confirm; approve continues, reject or no answer stops the chain and fails the run with `critic_rejected`; with the flag off nothing changes.
- **Open items:** 4, all in §9: Medium 3 (CB-1, CB-2, OQ-e1-9), Low 1 (OQ-e2-2). Critical 0, High 0.
- **Blocking items:** none. No open item blocks this spec; each of the 4 needs a decision by B1.4 (the §9 "Needed by" column), and each has a recommendation.
- **First open blocker and its fix:** there is no open blocker, so there is no blocker fix to apply.
- **What changed since the previous round:** nothing; this is the first draft (v0.1, §10).
- **Owners:** each open item's owner role is in the §9 table (Product owner or Tech lead).
- **Final vs conditional:** **final**: every behaviour this spec attributes to a DN-e2 decision (§1-§7). **Conditional**: the three refinements marked "Refinement R1-R3" (§4, §5), which fill gaps in the decided text and stand unless the PM rejects them, and the §9 items. Each statement about code is tagged **[built]** (true on `main` at `fc2cbb3`) or **[planned: B1.x]** (the build-plan slice that delivers it).
- **Excluded:** see §1 "Non-goals".
- **External dependencies:** no external service or network contract. It depends on two in-repo contracts: the `OperatorIO` protocol (`src/open_maestro/turns/io.py:72`) and the console API contract (`docs/api/console-contract-e2.md`).
- **Corrections:** open a pull request against this file, or comment on MAE-132 in `docs/maestro-user-stories.csv`; the PM triages them.

---

## 1. Context, objective and scope

A chain runs agent steps one after another. After a step that changed source code, a code-critic pass reviews that step's diff and returns `APPROVE`, `WARN` or `BLOCK` **[built]** (`src/open_maestro/orchestrator/chain.py:763-784`, verdict parsed at `:1132`). Today every verdict is advisory: a BLOCK appends a banner to the step's text and the next step still runs **[built]** (`src/open_maestro/orchestrator/chain.py:1134-1141`). The code-critic agent's own protocol says a BLOCK should halt and wait for direction (`agents/code-critic.md:96`), but nothing in the chain waits.

**Objective.** Give the operator an opt-in way to stop a chain at a BLOCK "before more code is written" (MAE-132), without changing any behaviour when the option is off.

**In scope: the blocking critic.** With `--critic-blocking` on, a BLOCK verdict from the per-step code critic after step *n* of *N* (*n* < *N*) pauses the chain before step *n*+1 starts and asks the operator to approve or reject **[planned: B1.4]**.

**Non-goals.**

- No pause on WARN or PASS, ever **[planned: B1.4]**.
- No pause after the last step: a BLOCK there is recorded with `mode: blocking` and no live decision, and can be overridden later **[planned: B1.4]** (DN-e2-1).
- No pause on the advisory critics: the single-agent code critic, the artifact critic and the swarm aggregate critic run after all work is done; they are recorded and can be acknowledged post hoc, never paused **[planned: B1.2]**.
- The REPL and the one-shot CLI never prompt: with the flag on they stop the chain at the first BLOCK, fail closed **[planned: B1.4]** (DN-e2-3).
- No auto-revert of the BLOCKed step's changes, no numeric critic confidence (design D-8), no per-run toggle in the console, no milestone blocker from a rejected gate (OQ-e2-2).

## 2. Vocabulary

| Term | Meaning |
|---|---|
| **Verdict** | `PASS`, `WARN` or `BLOCK` at the API, event and record boundary. The critic writes `## Verdict: APPROVE` (`agents/code-critic.md:70`), which `parse_verdict` returns as `APPROVE` **[built]** (`src/open_maestro/orchestrator/critic.py:80`, `:372-375`); it is normalised to `PASS` at the boundary, and stored records holding `APPROVE` are normalised on read, never rewritten **[planned: B1.2]** (DN-e2-5). Terminal text keeps `APPROVE`. |
| **Gate** | One critic pass in one run, the `n`-th (1-based) `chain.critic_gate` event of that run. |
| **approve / reject** | The two live answers to a paused gate, recorded as decisions `approved` / `rejected` **[planned: B1.4]**. |
| **acknowledge / override** | The two post-hoc decisions on an ended run's gate, recorded as `acknowledged` / `overridden` **[planned: B1.3]** (DN-e2-4). |
| **decided_by** | `operator` when a person answered; `auto` for a timeout, Esc, a null answer, a fail-closed REPL/CLI stop, or a headless answer. Nothing finer is recorded, because a timeout and Esc cannot be told apart **[built]** (`src/open_maestro/ui/webio.py:208-212`). |
| **note** | Optional free text on acknowledge and override. A live decision has no note: the live card is a bool confirm (DN-e2-4), so `note` is `null`. |
| **mode** | `blocking` for a chain-step gate under `--critic-blocking`, else `advisory`. |

## 3. Flag and propagation

| Rule | Status |
|---|---|
| `--critic-blocking` is a process-wide CLI flag, copied into `TurnSettings.critic_blocking` | **[planned: B1.4]** |
| `--critic-blocking` together with `--no-critic-gate` is an argparse error | **[planned: B1.4]** |
| The flag is exported as `MAESTRO_CRITIC_BLOCKING=1`, as `--no-critic-gate` already exports `MAESTRO_CRITIC_GATE=off` (`src/open_maestro/cli.py:609-610`) | export **[planned: B1.4]**; the precedent **[built]** |
| Consoles spawned from the project switcher inherit it through the environment, because their argv is fixed (`src/open_maestro/ui/consoles.py:108`: `--ui --no-browser --ui-port 0`) | argv **[built]**; inheritance **[planned: B1.4]** |
| `GET /api/project` gains `critic_mode: "advisory" \| "blocking" \| "off"`; `ProjectInfo` forbids unknown keys, so the field is added to the model (`src/open_maestro/ui/contract.py:222-232`) | **[planned: B1.4]** |
| The demo sets `MAESTRO_CRITIC_GATE=off` (`src/open_maestro/ui/demo/__init__.py:233`), so the demo reads `critic_mode: off` and never pauses | env **[built]**; field **[planned: B1.4]** |
| Swarm cannot pause: its aggregate critic runs once after every worker has finished (`src/open_maestro/orchestrator/swarm.py:848-869`) | **[built]** |
| A read-only console turn does not chain unless the request sets `chain` explicitly (`src/open_maestro/ui/routes/runs.py:83-94`, `:170-174`), and a scripted pin forces chain and swarm off (`:176-177`), so neither pauses | **[built]** |

## 4. The pause

### 4.1 The hook

`ChainExecutor.__init__` gains `critic_gate_hook: CriticGateHook | None = None`; `ProjectManager` takes the same parameter and passes it to the `ChainExecutor` it builds (`src/open_maestro/orchestrator/pm.py:838-845`) **[planned: B1.4]**. `orchestrator/` never imports `turns.io`. Today `ChainExecutor.__init__` has no such parameter (`src/open_maestro/orchestrator/chain.py:665-683`) and `TurnService` builds `ProjectManager` without one (`src/open_maestro/turns/service.py:506-515`) **[built]**.

The hook is awaited with `CriticGateInfo(n, step, total, agent_id, verdict, files, findings, critic)` (DN-e2-1). **Refinement R1:** it returns `CriticGateAnswer(decision: "approve" | "reject", decided_by: "operator" | "auto")` rather than the bare `"approve" | "reject"` of DN-e2-1, because the chain emits `critic.decision` (§5) and DN-e2-2 requires `decided_by` on it **[planned: B1.4]**.

**Who builds the hook** (DN-e2-3) **[planned: B1.4]**. `TurnService.__init__` gains an explicit `critic_gate_hook=` keyword. Precedence: **explicit hook > io-derived hook > `None`**.

- **io-derived**: built only when `critic_blocking` is on and no explicit hook was given, and only for an IO that can answer without owning the terminal: `WebIO` and `HeadlessIO`. It calls `esc_as_none(self.io.confirm("critic.gate", message, default=False))` (`esc_as_none`: `src/open_maestro/turns/io.py:105-113` **[built]**). **Refinement R2:** a hook built on `HeadlessIO` always records `decided_by: auto`, since no person answers it; its unseeded `confirm` returns `False` **[built]** (`src/open_maestro/turns/io.py:134-135`), so an unattended headless chain rejects.
- **Never from `TerminalIO`**: its `confirm` is a questionary prompt (`src/open_maestro/turns/terminal_io.py:89-93`) **[built]**, and the REPL runs the agent under `TerminalRenderer`'s spinner and Esc-Esc reader (`src/open_maestro/interactive.py:961`) **[built]**; a prompt there would fight both.
- **REPL**: `interactive.py` builds `TurnService` with a `TerminalIO` (`src/open_maestro/interactive.py:1424-1441`) **[built]**; with the flag set it also passes an explicit fail-closed hook that returns `reject` / `auto` and notifies "Chain stopped at step n: critic BLOCK (`--critic-blocking`)" **[planned: B1.4]**.
- **One-shot CLI**: it builds its own `ProjectManager` outside `TurnService` (`src/open_maestro/cli.py:990-999`) **[built]**; with the flag set it passes the same fail-closed hook to `ProjectManager(critic_gate_hook=...)` **[planned: B1.4]**.

### 4.2 Sequence

All of this is **[planned: B1.4]** unless tagged otherwise.

1. `ChainExecutor.execute` (`src/open_maestro/orchestrator/chain.py:685`) runs step *n*. If the step's agent can mutate and is not `code-critic`, a git baseline is taken before it (`:727-729`) and, after it, the critic runs when `should_trigger` accepts the step's code changes (`:763-784`; `src/open_maestro/orchestrator/critic.py:99-112`) **[built]**.
2. `_run_critic_pass` (`src/open_maestro/orchestrator/chain.py:1064`) parses the verdict, defaulting to `WARN` when none is found (`:1132`), and emits `chain.critic_gate` (`:1143-1150`) **[built]**; from B1.2 the payload is the full one in §5.1.
3. If the verdict is `BLOCK`, a hook is set and *n* < *N*, `execute` awaits the hook **before** emitting `chain.step_completed` for step *n* (`:812`) and before step *n*+1 starts. Otherwise the chain continues as today.
4. The io-derived hook asks `confirm(key="critic.gate", message=..., default=False)`. The `OperatorIO.confirm` signature carries only a key, a message and a default (`src/open_maestro/turns/io.py:78`) **[built]**, so the structured payload (verdict, findings, files, step *n* of *N*, step agent) travels in the preceding `chain.critic_gate` event, and the message is rendered from it: "Critic BLOCK after step *n*/*N* (*agent*): *k* findings in *files*. Approve to continue with step *n*+1; reject stops the chain. No answer in 30 minutes = reject." (See CB-1 in §9.)
5. On `WebIO` the confirm becomes a pending interaction (`GET /api/interactions`, SSE `interaction.requested`) and waits up to `INTERACTION_TIMEOUT_SECONDS = 30 * 60` (`src/open_maestro/ui/webio.py:38`) **[built]**. A timeout and a `null` answer both return `None` with `outcome: "cancelled"` (`src/open_maestro/ui/webio.py:179-221`) **[built]**.
6. Answer mapping (DN-e2-2): `True` = approve (`operator`); `False` = reject (`operator`); `None` or `OperatorCancelled` = reject (`auto`), fail closed.
7. The chain emits one `critic.decision` per decision (§5.2), then:
   - **approve**: emits `chain.step_completed` for step *n* and runs step *n*+1.
   - **reject**: emits `chain.step_completed` for step *n*, runs no further step, and returns the synthesized result of steps 1..*n* (their output is kept) with `metadata["critic_rejected"] = {"n", "step", "total"}`.
8. `TurnService` maps `critic_rejected` to `outcome.error = "critic_rejected"`. The recorder already turns any `outcome.error` into status `failed` with that error text (`src/open_maestro/turns/records.py:652-657`) **[built]**, so the run ends `failed` / `critic_rejected` with its `steps[]` intact.
9. A rejected turn skips `PromptHistoryStore.record` and `advance_milestone_on_prompt`, which today run after any result of a playbook prompt (`src/open_maestro/turns/service.py:621-641`) **[built]**; the prompt is not marked as run and the milestone does not advance.
10. A **cancelled** run is not a reject: when the run is cancelled, `WebIO` re-raises `CancelledError` rather than returning `None` (`src/open_maestro/ui/webio.py:189-191`) **[built]**, and the record ends `cancelled` as today.
11. The run lock stays held for the whole pause, up to 30 minutes (OQ-e1-9, §9).

## 5. Events and the run record

### 5.1 `chain.critic_gate`

One event name for every critic pass (DN-e2-5); the name is kept for the existing log line (`ui/src/lib/events.ts:119`) **[built]** and the demo script.

| | Today **[built]** | From B1.2 **[planned: B1.2]** |
|---|---|---|
| Emitted by | the chain's per-step code critic (`src/open_maestro/orchestrator/chain.py:1143-1150`), and the scripted runtime when its script lists the event (`src/open_maestro/runtime/scripted.py:94`), as the demo script does | also the single-agent code critic (`src/open_maestro/orchestrator/pm.py:1612`), the artifact critic (`:1683`) and the swarm aggregate critic (`src/open_maestro/orchestrator/swarm.py:949`), none of which emits an event today |
| Payload | `{verdict, step_agent, files}` | `{verdict, critic: code-critic \| artifact-critic, scope: chain \| turn \| swarm, mode, step?, total?, step_agent, files, findings: [{loc?, text}], review_path?}`, the shape the demo script already emits (`src/open_maestro/ui/demo/script.yaml:94-105`) |
| Findings | none in the event; `extract_findings` keeps the first 6 non-blank lines after `## Findings`, table header and separator included (`src/open_maestro/orchestrator/critic.py:378-396`), for the terminal text | a new uncapped `parse_findings` that skips the header and separator; `extract_findings` stays for the terminal |

**Artifact critic in chain mode** (DN-e2-16). Today both the single-agent code critic and the artifact critic sit under `not ctx.executed_as_chain` (`src/open_maestro/orchestrator/pm.py:952-958`, artifact pass at `:977-992`) **[built]**, and `TurnRequest.chain` defaults to `True` (`src/open_maestro/turns/models.py:87`) **[built]**, so a chained turn never gets an artifact verdict. From B1.2 the artifact critic runs once after the chain's final step, over the artifacts changed since the chain started, `scope: chain`, `mode: advisory`; it never pauses **[planned: B1.2]**.

### 5.2 `critic.decision`

`{run_id, n, decision: approved | rejected | acknowledged | overridden, note, decided_by: operator | auto}` on the bus and in the run's NDJSON log, one per decision. Live decisions come from `ChainExecutor` **[planned: B1.4]**; post-hoc ones from the decision endpoint **[planned: B1.3]**. `run_id` is added by the bus for events inside a run **[built]** (`src/open_maestro/events/bus.py:61-62`). **Refinement R3:** for a live decision `ChainExecutor` sets `n` by counting the gates it has emitted in this run; that equals the recorder's numbering because a chained run's per-step gates are its first gates (the chain-mode artifact critic runs after the last step) **[planned: B1.4]**.

### 5.3 `critic_gates[]` on the run record

Today `RunRecorder._on_event` keeps `agent.selected`, `notice`, usage events and permission denials in memory and only appends every other event, `chain.critic_gate` included, to the NDJSON log (`src/open_maestro/turns/records.py:421-440`) **[built]**. The record's `critic_verdict` is copied from the result's metadata (`:486`) **[built]**, and a chain already fills it: `step_record` takes each step's `critic_verdict` (`src/open_maestro/orchestrator/chain.py:239-241`) and `apply_step_totals` stores the worst one (`:361-363`, rank at `:173`), called from `_synthesize` (`:1289`) **[built]**. The existing record fields `steps[]` (with per-step `verdict` and `handoff`), `notices[]`, `usage_partial` and `chained` (`src/open_maestro/turns/records.py:89-121`, `:176-193`) **[built]** are unchanged by this spec.

From B1.2 **[planned: B1.2]** the recorder collects `chain.critic_gate` events in memory and writes them at finalize as `critic_gates: [CriticGate]` (models in `turns/critic_gates.py`, imported by `ui/contract.py`), each `{n, scope, step, total, step_agent, critic, mode, verdict, files, findings: [{loc?, text}], decisions: [{decision, note, at, surface, decided_by}]}` (DN-e2-4). `critic_verdict` becomes the worst of `critic_gates`, falling back to the metadata value when no gate event was seen. From B1.4 the recorder also collects live `critic.decision` events into the matching gate's `decisions` **[planned: B1.4]**.

**Post-hoc decisions** **[planned: B1.3]**: `POST /api/runs/{id}/critic-gates/{n}/decision {decision: acknowledged | overridden, note?}` answers `409 run_in_progress` unless the record's status is terminal (anything but `queued` and `running`; `awaiting_input` is terminal here), `404 unknown_run | unknown_gate`, `422 invalid_decision`; otherwise it appends the decision, rewrites the record atomically through a new `RunRecordStore.amend`, and emits `critic.decision`. The reason for the terminal-only rule is **[built]**: `finalize` rewrites the YAML from the recorder's in-memory record (`src/open_maestro/turns/records.py:263-276`), so an amend during the run would be lost, and REPL runs finalize in another process. Decisions are appended, never edited.

**Retention.** Records are pruned to the newest 200 (`DEFAULT_KEEP`, `src/open_maestro/turns/records.py:48`, `prune` at `:313`) **[built]**; a gate and its decisions age out with their run.

**Gates view merge** **[planned: B1.5]**. `GET /api/gates?doc=` merges, at read time, the review ledger's persona rows with critic rows from retained records whose gate `files` include the doc. The ledger is `GateLedger` in `src/open_maestro/review/gate.py`: append-only, keyed by the doc's sha256 prefix (`sha`, `:91-92`), gate names limited to `THRESHOLDS` (`:40-59`), `check(doc, "deep-review")` decides a pass (`:208-221`) **[built]**. Its records are read today only through the private `_records` (`:129`) **[built]**; B1.5 adds a public `GateLedger.history(doc)`, and rows written by `carry()` (which stores `carried_from`, `:260`) **[built]** show as `carried`, not `missing`. A critic row carries the doc's current `sha` and `current: bool` (true only when its run ended after the doc's last ledger record). Critic verdicts are never written to the ledger, because `check()` drives milestone completion (DN-e2-4).

## 6. Console surfaces

| Surface | Behaviour | Status |
|---|---|---|
| Live log | `chain.critic_gate` renders as one line, e.g. "WARN · artifact-critic · 2 findings · advisory" (`ui/src/lib/events.ts:119`) | **[built]** |
| Run detail | critic verdict badge (`ui/src/screens/RunDetail.tsx:139-142`) and a per-step Verdict column (`:52`) | **[built]**; `critic_gates` rows with their decisions **[planned: B2.1]** |
| Live `critic.gate` card | bool confirm (Approve / Reject), the gate's findings and files from the run's `chain.critic_gate` event (CB-1), the 30-minute deadline stated; no note field | **[planned: B2.3]** |
| Inbox badge | counts pending interactions, so a pending `critic.gate` counts (`ui/src/state/store.ts:276`) | **[built]** |
| Title count and toast | a pending `critic.gate` prefixes `document.title` with "(1)" and shows a toast; no OS notification (OQ-2 closed, DN-e2-14) | **[planned: B2.3]** |
| Gates & Review panel | lists gates by run, unresolved BLOCKs first; Acknowledge / Override with an optional note on ended runs; the nav item is a placeholder today (`ui/src/layout/Shell.tsx:99`) | placeholder **[built]**; panel **[planned: B2.1]** |
| Launch confirm sheet | shows "Critic: blocking", "advisory" or "off" read-only from `critic_mode` | **[planned: B1.4]** |

## 7. Golden-safety invariant

**Flag off ⇒ no behaviour change.** Without `--critic-blocking`, no hook is built, `critic_gate_hook` is `None`, and `ChainExecutor.execute` follows today's code path byte for byte **[planned: B1.4]** (DN-e2-1).

Code paths that must not print or prompt anything new:

- `TerminalIO.confirm` (`src/open_maestro/turns/terminal_io.py:89-93`): never reached from a critic gate, in any mode, because no hook is ever derived from `TerminalIO`.
- The terminal critic text: "Code review (code-critic): {verdict}" and the BLOCK banner in the chain (`src/open_maestro/orchestrator/chain.py:1134-1138`), the single-agent critic (`src/open_maestro/orchestrator/pm.py:1674`), and the swarm banner (`src/open_maestro/orchestrator/swarm.py:1016-1021`) keep their wording and `APPROVE`; normalisation to `PASS` happens only at the event, record and API boundary.
- `TerminalRenderer` (`src/open_maestro/interactive.py:961`): no prompt under the spinner.

Guards:

- `tests/test_interactive_golden.py` and `tests/test_cli_golden.py` stay byte-identical. Both run with `--no-chain` (`tests/test_interactive_golden.py:290`, `tests/test_cli_golden.py:313`) **[built]**, so they guard the REPL and CLI output, not the chain.
- The chain is guarded by characterization tests written against `main` before any `chain.py` change: `tests/test_chain.py::test_no_hook_output_identical` (result text, step order and runtime calls identical with the hook absent) and `::test_critic_gate_event_payload_today` **[planned: B1.2]**. Neither exists on `main` today.
- `tests/test_turn_service.py`: a `TurnService` built with a `TerminalIO` and no explicit hook has no hook **[planned: B1.4]**.

## 8. Verification plan

**Unit proof, no console** **[planned: B1.4]**: `tests/test_critic_blocking.py` reuses `GateRuntime` (`tests/test_chain.py:371-403`, which answers `## Verdict: BLOCK` to any prompt containing "Review the implementation") and the `_run_chain` helper (`tests/test_chain.py:434-452`, which patches `select_runtime_for_task`, `create_runtime` and `snapshot_head` and passes the `HandoffPlan` directly, so no planner call is made) **[built]**. Cases:

1. A 2-step chain whose critic returns BLOCK after step 1 awaits the hook exactly once.
2. Approve → step 2 runs; one `critic.decision` `approved`.
3. Reject → step 2 never runs; the result carries `critic_rejected`; step 1's output is kept.
4. `None` and `OperatorCancelled` → reject, `decided_by: auto`.
5. WARN (a `GateRuntime` variant) never calls the hook.
6. A BLOCK after the last step never calls the hook and is recorded `mode: blocking` with no decision.
7. Hook absent → identical to the characterization test.
8. A rejected playbook turn leaves prompt history and milestone status untouched.

**Turn service and CLI** **[planned: B1.4]**: `tests/test_turn_service.py` (explicit hook wins over io; no io-derived hook for `TerminalIO`); `tests/test_cli.py` (`--critic-blocking --no-critic-gate` is an argparse error; a one-shot `maestro --critic-blocking "..."` over a patched BLOCK chain stops after step 1 without prompting; `MAESTRO_CRITIC_BLOCKING` is exported).

**Console proof in pytest** **[planned: B1.4]**: `tests/test_ui_critic_gate.py` runs `RunManager` with `WebIO` and a non-scripted runtime name whose `create_runtime` is patched to `GateRuntime`: the `critic.gate` confirm appears in `GET /api/interactions` and as `interaction.requested`, the run stays `running` until `POST /api/interactions/{id}`, and the decision lands in `critic_gates`.

**Post-hoc decisions** **[planned: B1.3]**: `tests/test_ui_gates.py` (acknowledge a WARN; override a BLOCK with and without a note; `409 run_in_progress` on a running record, including one with a pending `critic.gate`; `critic.decision` in the NDJSON log and on SSE).

**Console proof on a scripted runtime** **[planned: B1.4a]**. Prerequisites: MAE-191 (chain steps honour the runtime pin) is Done in `docs/maestro-user-stories.csv`; B1.4a adds a `ScriptedRuntime` turn selector keyed by agent id and critic pass, because each chain step and critic pass builds a fresh runtime that starts at turn 0 (`src/open_maestro/runtime/scripted.py:264`, `:340-341`) **[built]**, and scripted pins force chain off (`src/open_maestro/ui/routes/runs.py:176-177`) **[built]**. Until both land, `tests/test_ui_critic_gate.py::test_scripted_console_chain_pauses` is skipped; it is not required for the e2 exit (build plan X-3).

**qa-003 round N** (real runtime, after B1.4 merges): in a scratch git project with `maestro --ui --critic-blocking` and a chain whose critic returns BLOCK, the tester observes: the Inbox badge and title count rise; the card states the deadline; approving once continues to the next step; rejecting once ends the run `failed` / `critic_rejected` with no prompt-history entry and an unchanged milestone; a REPL started with `--critic-blocking` stops at the BLOCK without prompting; `GET /api/project` reads `critic_mode: blocking`.

## 9. Risks and open questions

| ID | Question or risk | Severity | Owner (role) | Needed by | Recommendation | Status |
|---|---|---|---|---|---|---|
| CB-1 | The live card needs the gate's findings and files, but `confirm` carries only a message (`src/open_maestro/turns/io.py:78`) and the `Interaction` model has no field for them (`src/open_maestro/ui/contract.py:576-589`). | Medium | Tech lead | B1.4 merge | Join the card to the run's latest `mode: blocking` `chain.critic_gate` event by `run_id`; no protocol or contract change. | Open |
| CB-2 | The pause fails open on critic output it cannot read: an unparsed verdict becomes `WARN` (`src/open_maestro/orchestrator/chain.py:1132`), and a failed critic pass records no verdict (`:1128-1130`); neither pauses. MAE-204's text "VERDICT: BLOCK" (no `## Verdict:` heading) does not match the parser (`src/open_maestro/orchestrator/critic.py:80`). | Medium | Tech lead | B1.4 merge | Keep the parser strict and fail open (the critic agent is told the exact heading, `agents/code-critic.md:70`), but emit a `notice` when a blocking-mode critic pass yields no verdict, so the operator sees it. | Open |
| OQ-e1-9 | A paused chain holds the run lock for up to 30 minutes. | Medium | Product owner | B1.4 | Accept for local single-user use; the card states the deadline. | Open (carried) |
| OQ-e2-2 | Should a `rejected` gate add a blocker to the run's milestone? A post-hoc override of a BLOCK changes nothing beyond the record (no milestone or ledger effect). | Low | Product owner | B1.4 | No in e2; the Gates panel lists unresolved BLOCKs first. | Open |

## 10. Change history

| Version | Date | Change |
|---|---|---|
| 0.1 | 2026-12-02 | First draft (DN-e2-12), written after the DN-e2-1..5 and DN-e2-16 decisions; code citations checked against `main` at `fc2cbb3`. |
