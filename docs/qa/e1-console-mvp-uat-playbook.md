# e1 Console MVP: UAT playbook and paid-runtime run

- **Date:** 2026-12-01
- **Epic / milestone:** `e1-console-mvp` / `qa-integration` (playbook prompt `qa-003`)
- **Tested commit:** `main` at `800d030` (v4.0.0), SPA built locally with `npm ci && npm run build`
- **Environment:** macOS (Darwin 25.5.0), Python 3.12 via uv, `open-maestro[ui]` from the worktree; Claude Code CLI 2.1.292 logged in on the real `HOME`; Kimi CLI also logged in (this matters, see D-1); Node 26.4.0 with Playwright 1.65.1 headless Chromium at 1280×900
- **Runtime:** `claude-cli`, console pinned to `claude-haiku` (Claude Haiku 4.5, the cheapest Claude model `GET /api/models` lists: tier `fast`, `cost_level low`)
- **Closes:** the caveat in `docs/qa/e1-console-mvp-test-report.md` §2 X-1 ("no run against a paid runtime, and the qa-003 UAT playbook is not written")
- **Verdict:** X-1 "Operator completes intake→blueprint without a terminal" on a paid runtime is **PARTIAL** (§6)
- **Round 2 (e1.1, `f53dd89`):** §7. D-1, D-2, D-3, D-5, D-6, D-7 and F-3 pass on the pinned runtime. The e1.1 exit criterion (design-001 on the pinned runtime, cost visible, ≤ $5) **FAILS**: Execution Planning cannot write its artifact (D-14), and Claude Code subagents ignore the pin (D-13). Spend: about $2.63.

## 1. Purpose

X-1 was met on the scripted runtime only. This playbook does two things:

1. It gives a repeatable UAT script for a less technical operator who drives a real project from the console on a paid runtime.
2. It records one real run of that script, with costs, durations, the friction points and the defects found.

The run stopped after Intake & Discovery and did not reach the design blueprint. §5.4 gives the reasons.

## 2. Preconditions

| Item | How to check | Note |
|---|---|---|
| `open-maestro[ui]` installed | `maestro --ui` prints a URL. Without the extra it prints the install hint and exits 1 (X-5). | In a source checkout, build the SPA first (`cd ui && npm ci && npm run build`), or `/` shows the fallback page. |
| Claude Code CLI logged in | `claude --version` works, and a `claude -p hi` turn answers | Runs use the operator's real `~/.claude`: their MCP servers, skills and `CLAUDE.md` load into every turn. This run showed the user's own skills being called (`Skill · mpm-organization`, then `Unknown skill`). |
| **Other runtimes logged out, or accepted as spend** | `GET /api/models`: any model with `available: true` on another runtime | **The Launch path can run chain steps on a different runtime from the one you pinned (D-1).** In this run, `kimi-cli` was available and did all three chain steps. |
| A throw-away project | `git init`, a `requirements/brief.md` | Use a copy, not a client repo. Marking Intake complete writes `docs/intake/epics.md` and `dashboard.html` into the project (D-5). |
| Cost expectations | The confirm sheet's **Cost tier** row | Haiku 4.5 costs about $0.15-$0.20 per short single-agent turn. **The console cannot show the cost of a chained Launch run** (`cost: null`, D-7). Read spend from the provider's own records. |
| Registry snapshot | `cp ~/.open-maestro/projects.yaml /tmp/projects.before.yaml` | The console registers the project (one row), and the row stays after the project is deleted. |

## 3. UAT script

Run every step as the operator in the browser. The terminal is used only for step 0 (start the console) and step 12 (stop it). **Any other terminal use fails X-1.**

| # | Step | Expected result |
|---|---|---|
| 0 | `maestro --discover-milestones`, then `maestro --ui --no-browser --ui-port 0 --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync` | The plan prints. One `Maestro console: http://127.0.0.1:<port>/#t=<token>` line. |
| 1 | Open the token URL | The Dashboard shows 0%, current milestone Intake & Discovery, Inbox 0. The token leaves the address bar. |
| 2 | Launch → Select `intake-001` | Inputs: "This prompt takes no inputs". The confirm sheet shows agent, model, runtime, permission mode, read-only, cost tier and estimate. |
| 3 | Confirm sheet → **Launch** | Run detail opens. The pill reads "Running intake-001". The live log streams. |
| 4 | Watch Run detail | Tool calls stream. Tokens and cost update, or appear at the end. Elapsed time ticks. |
| 5 | Answer any mid-turn question (Run detail or Inbox) | It resolves, and the run continues. |
| 6 | The run completes | The status is `completed`. The result is shown. `docs/intake/synthesis-<date>.md` exists. Tokens and cost are filled in. |
| 7 | If the agent asked kickoff questions, use the Inbox | The badge lights. Rule on one question and defer the other. The follow-up runs in the same session. |
| 8 | Milestones → Intake & Discovery | The artifact check shows the synthesis as detected. |
| 9 | **Mark complete** | The status is completed without Force. The Dashboard % rises by the milestone weight. |
| 10 | Launch the next milestone's prompts up to Design Blueprint (`design-001`) | Same as steps 2-9. The blueprint doc is written, and the design-blueprint artifact check passes. |
| 11 | Runs | Every run is listed with its model, tokens and cost. |
| 12 | Ctrl+C, then check the state dir | `/usr/bin/grep -rlE '(^|[^a-zA-Z])sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|Bearer [A-Za-z0-9._-]{16,}' .open-maestro/` finds nothing. |

Sign-off checklist (qa-003 template):

- [ ] Steps 1-11 done without a terminal
- [ ] Every run record has non-null `tokens` and `cost`, and the total is within budget
- [ ] Every run's `runtime` and `model` match the confirm sheet, including chain steps
- [ ] Every milestone was completed without Force, and its artifact check named the doc the run wrote
- [ ] The secret scan is empty
- [ ] Friction and defects are filed as stories

## 4. Observed run (2026-12-01)

Screenshots are in the session scratchpad and are not committed: `scratchpad/uat-{dashboard,launch,run-midrun,run-clarify,run,inbox,runs,ask-preview,ask-run,milestones-before,milestones,milestones-1280-after,milestones-after,dashboard-after}-1280.png`. The run records, event logs and generated docs were copied to `scratchpad/uat/evidence/` before the throw-away project was deleted.

### 4.1 Setup (step 0)

The brief was a 16-line `requirements/brief.md`: "Expense report export to CSV" for a fictional internal tool, Ledgerly. Output of `--discover-milestones`:

```
INFO: No milestone plan found; creating default template at …/acme-uat/.open-maestro/milestones.yaml
Project: acme-uat
Overall completion: 0%

Detected milestone suggestions:
  default/intake-discovery: completed (confidence 0.85) — All 1 required artifacts detected.
  default/execution-planning: not_started (confidence 0.9) — No artifacts detected.
    missing: docs/execution-plan*.md
  default/design-blueprint: not_started (confidence 0.9) — No artifacts detected.
    missing: docs/blueprint*.md
    missing: docs/*spec*.md
    missing: docs/*contract*.md
  …
```

Intake was reported "completed" before any work ran, because its only required artifact is `requirements/*`, the brief itself (D-6). The command also wrote `milestones.yaml` (D-12). The console printed its URL about 10-15 s after start, with no output in the meantime.

`GET /api/models` → `"default": {"runtime": "claude-cli", "model": "claude-haiku"}`, 21 models. `GET /api/project` → `registry_id: acme-uat-9fa1eaff`, `demo: false`.

### 4.2 Launch and confirm sheet (steps 1-3)

The Dashboard read 0%, "Intake & Discovery / Next: Execution Planning", Inbox 0, with no console errors. The Launch screen listed `intake-001`..`004`. The `intake-001` card reads "agent_hint research · read_only yes", then "Writes docs/intake/synthesis-{date}.md" (F-4).

Confirm sheet with the model left on "console default (claude-cli/claude-haiku)":

| Row | Value |
|---|---|
| Prompt | `intake-001` Read and summarize the PRD/RFP |
| Agent | research from agent_hint |
| Model | console default (claude-cli/claude-haiku) |
| Runtime | claude-cli |
| Permission mode | auto |
| Read-only | yes |
| Cost tier | **—** (F-4) |
| Estimate | no estimate before the first run |

With `claude-haiku` picked explicitly, Cost tier read `fast · cost_level low`. **Launch** was clicked at 19:50:09Z: `POST /api/runs` returned 202 `{"run_id":"01M8Q03X21P1J9WASS0V3PSSS1"}`, and Run detail opened in about 2 s. The sheet said nothing about a chain.

### 4.3 Run detail (steps 4-6): run `01M8Q03X21P1J9WASS0V3PSSS1`

The first 10 log lines, from the `.ndjson` (the UI shows the same lines):

```
19:50:09.731 run.started            prompt_id=intake-001 · claude-cli · claude-haiku
19:50:09.750 interaction.requested  Which repository should I analyze?          ← the run waits for the operator
19:51:20.740 interaction.resolved   id=391b96438a86e7a5 key=repo.clarify outcome=answered
19:51:20.810 task.received          prompt=Current task: Read the PRD/RFP … agent_id=research runtime=claude-cli
19:51:20.814 source.load            level=high artifacts=28 repos=0 memories=0
19:51:20.814 agent.selected         agent_id=research role=research model=smart
19:51:25.834 runtime.working        duration_ms=5003      (×4, every 5 s)
19:51:45.544 runtime.text           I need to delegate this research and documentation work to specialists. …
19:51:45.790 tool.call              Skill · {"skill": "mpm-organization"}
19:51:45.794 tool.result            Skill · error · <tool_use_error>Unknown skill: mpm-organization</tool_use_error>
```

What followed, from the same log:

```
19:51:46 chain.step_started  step=1 total=3 agent_id=research
19:51:46 agent.selected      agent_id=research model=kimi-code/kimi-for-coding
19:51:46 runtime.started     runtime=kimi-cli model=kimi-code/kimi-for-coding          ← D-1
19:53:44 chain.step_started  step=2 total=3 agent_id=visual-basic-engineer             ← D-9
19:53:44 runtime.started     runtime=kimi-cli …
19:55:05 chain.step_started  step=3 total=3 agent_id=code-critic
19:55:05 runtime.started     runtime=kimi-cli …
19:55:49 run.completed       status=completed tokens=null cost=null critic_verdict=null
```

- **The mid-turn question.** `repo.clarify` "Which repository should I analyze?" appeared on Run detail and in the Inbox (badge 1). On the Inbox card the question is printed twice, under raw `select` and `repo.clarify` chips (F-1). "Current directory" was already selected; **Submit** resolved it. The run had waited 71 s.
- **The kimi-cli steps.** Their tool calls show only as `tool · {}` (D-11), and most of the log is `runtime.working duration_ms=…` heartbeats.
- **Final state:** status `completed`, duration **5m 40s**. Tokens in and out showed "—", cost "n/a", Agent `code-critic`, Model `claude-haiku`, Runtime `claude-cli`, Critic verdict "none".
- **The result.** A good synthesis, repeated in the three step sections. Step 1 said: "I could not write it because this step is forbidden from using Write/Edit/Bash-for-writing" (D-2). Step 3, the critic, said **"VERDICT: BLOCK"**, with the finding "CRITICAL `docs/intake/synthesis-2026-12-01.md` — Required output artifact was never persisted" (D-4). The step 2 heading reads `## Visual Basic [REDACTED] (engineer)` (D-10).
- **`docs/` was never created.** The agent wrote no kickoff questions (`awaiting: 0`), so the Inbox stayed at 0 and step 7 did not apply.

### 4.4 Recovering the artifact (operator workaround)

Run detail has no follow-up box on a completed run (F-2). The operator used **Ask** with:

- Agent `documentation`, model `claude-haiku`
- chain **off** (it defaults to on) and swarm off
- the request: copy the synthesis from `.open-maestro/runs/01M8Q03X21P1J9WASS0V3PSSS1.md` to `docs/intake/synthesis-2026-12-01.md`

| Run | Settings | Result |
|---|---|---|
| `01M8Q0K499JC…` | Preview routing (dry run is on by default) | `completed`, "no model call, no session saved" |
| `01M8Q0KCKAN4…` | Send | **`failed` in 0.24 s: "runtime reported an error"** |
| `01M8Q0M0NQ6J…` | Send again | `failed` in the same way |

The server log shows the cause, which the operator cannot see:

```
INFO: Resuming session '401e2bea-1c0f-4920-921e-d8c3d0265376' via runtime 'claude-cli'
[claude] No conversation found with session ID: 401e2bea-1c0f-4920-921e-d8c3d0265376
```

The chained run left its session id in the console conversation, filed as a `claude-cli` session. Every later turn tries to resume it and fails, so the console is unusable until it restarts (D-3). **Recovery needed the terminal:** Ctrl+C, then `maestro --ui …` again, which gives a new URL and a fresh conversation. On the new console the same Ask, run `01M8Q0P18QZW27KR8XQTW1X0FC`, completed in **66 s**: 41 input and 4,682 output tokens, **$0.1599**. It wrote `docs/intake/synthesis-2026-12-01.md` (10,127 bytes).

### 4.5 Milestones and Mark complete (steps 8-9)

Before the Ask, the Intake card read: `requirements/* required (detected)`, `docs/intake/* (not detected)`, `docs/*synthesis*.md (not detected)`, "ARTIFACT CHECK: All required artifacts detected", with **Mark complete** enabled. It could have been completed with no synthesis on disk (D-6).

After the Ask, `docs/intake/*` read "detected". `docs/*synthesis*.md` still read "not detected", because the pattern does not look in subfolders. **Mark complete** sent `PATCH /api/milestones/default/intake-discovery` → 200, `status: completed`, with no gate prompt and no Force. Then:

- The board re-rendered with **3 epics · 24 milestones · overall 3%**. Marking Intake complete had run the epic auto-population. It wrote `docs/intake/epics.md` from the synthesis's "Scope IN / OUT" section: `### E1 — Constraints`, `### E2 — Not mentioned ≠ excluded`. It also added two work epics, `e1-constraints` and `e2-not-mentioned-excluded`, each with 8 milestones, intake and execution "skipped". And it wrote `dashboard.html` in the project root (D-5).
- The Dashboard read **"OVERALL 3%, 10 of 100 weight done"**, which contradicts itself (10% of the default track, 3% of all three epics). Current milestone: Execution Planning.

### 4.6 Design blueprint (step 10): not run

`GET /api/prompts` now offers only `plan-001` and `plan-002` (Execution Planning). §5.4 gives why `design-001` was not reached.

### 4.7 Shutdown and state checks (steps 11-12)

Each console was stopped with SIGINT to its own PID (31492, then 38890). The run records:

| Run | Kind | Status | Agent | Runtime / model (recorded) | Tokens | Cost |
|---|---|---|---|---|---|---|
| `01M8Q03X21P1J9WASS0V3PSSS1` | intake-001 (Launch) | completed | code-critic | claude-cli / claude-haiku (**actually kimi-cli** for all 3 steps) | null | null |
| `01M8Q0K499JCRHVVH7PRA86HM3` | Ask, dry run | completed | documentation | claude-cli / claude-haiku | null | null |
| `01M8Q0KCKAN40M4DMA6GWVCQ5J` | Ask | failed | documentation | claude-cli / claude-haiku | 0 / 0 | 0.0 |
| `01M8Q0M0NQ6J0JGP8NFZS98340` | Ask | failed | documentation | claude-cli / claude-haiku | 0 / 0 | 0.0 |
| `01M8Q0P18QZW27KR8XQTW1X0FC` | Ask (2nd console) | completed | documentation | claude-cli / claude-haiku | 41 / 4,682 | 0.1599 |

Excerpt of `.open-maestro/runs/01M8Q03X21P1J9WASS0V3PSSS1.yaml` (prompt body trimmed):

```yaml
id: 01M8Q03X21P1J9WASS0V3PSSS1
surface: ui
dry_run: false
status: completed
started: '2026-11-30T19:50:09.730258Z'
ended: '2026-11-30T19:55:49.640019Z'
prompt_id: intake-001
epic_id: default
milestone_id: intake-discovery
agent: code-critic
runtime: claude-cli
model: claude-haiku
session_id: 401e2bea-1c0f-4920-921e-d8c3d0265376
tokens: null
cost: null
critic_verdict: null
permission_denials: []
artifact_warning: null
awaiting: 0
error: null
result_excerpt: '# Chain result (3 step(s))

  ## Research (research)

  Runtime: kimi-cli | Model: kimi-code/kimi-for-coding
  …'
```

Secret scan of the state dir:

- `/usr/bin/grep -rl 'sk-\|AKIA\|Bearer ' .open-maestro/` matched 2 files. Both hits are the word "risk-" ("hedge the risk-5 rationale"), not a key.
- The anchored form from step 12 matched nothing (exit 1).
- No secret reached disk.

Registry:

- `diff` of `~/.open-maestro/projects.yaml` before and after shows exactly one added row: `id: acme-uat-9fa1eaff`, `name: acme-uat`, `path: /private/var/folders/…/tmp.9JIsm2N6lX/acme-uat`.
- The project directory was then deleted. The row stays, now pointing at a missing path.
- `~/.open-maestro/ui-servers.yaml` has no entry for either console.

### 4.8 Cost and durations

| Item | Duration | Cost |
|---|---|---|
| intake-001, the Claude orchestrator turn (1 Haiku message, then delegated) | about 25 s of model time | about $0.007. It is recorded nowhere in Maestro. The estimate is from `~/.claude/projects/…acme-uat/*.jsonl` at Haiku list price ($1/$5 per MTok, cache write 1.25×, cache read 0.1×). |
| intake-001, 3 chain steps on `kimi-cli` (kimi-for-coding) | 1m58s + 1m21s + 44s | **Not recorded** (`cost: null`). Billed to the operator's Kimi plan, outside this UAT's USD budget. |
| Ask save (`01M8Q0P18QZW…`) | 66 s | $0.1599 (run record) |
| Two failed Asks and one dry run | < 1 s each | $0 |
| **Total Claude spend** | | **about $0.17**: $0.1672 across 6 Haiku messages in the CLI session logs, $0.16 recorded by Maestro. The cap was $5. No single run passed $2. |

The $2-per-run guard could not be enforced from the console. Cost stays `n/a` while a run is live (MAE-195), and the Launch run never filled it in (D-7).

## 5. Findings

### 5.1 Defects

| ID | Severity | Defect | Repro | Story |
|---|---|---|---|---|
| D-1 | **Critical** | A Launch on a console pinned to `--runtime claude-cli --model claude-haiku` ran a 3-step chain entirely on `kimi-cli` / `kimi-code/kimi-for-coding`. The confirm sheet showed claude-cli / claude-haiku and never mentioned a chain. The run record still says `runtime: claude-cli, model: claude-haiku, agent: code-critic`. This is paid spend on a provider the operator did not choose, and it hides the second provider from a data-handling view. | Pin the console as in §3 step 0 with `kimi-cli` also logged in. Launch `intake-001`. In the `.ndjson`, `runtime.started runtime=kimi-cli`. | Confirms **MAE-191** on a paid runtime (raise it to Critical). Record part: **MAE-200**. Disclosure: **MAE-201**. |
| D-2 | High | `intake-001` (and 002, 003) are `read_only: true`, but the prompt ends "Write the output to docs/intake/synthesis-<date>.md". Every chain step refused to write it. The headline Intake artifact cannot be produced from Launch. | Launch `intake-001`. `docs/` does not exist afterwards. The result says the step "is forbidden from using Write/Edit". | **MAE-202** |
| D-3 | High | After a chained run, the console's conversation session id (`401e2bea…`) is saved as a `claude-cli` session. Every later turn resumes it, and claude answers "No conversation found". The run fails in 0.2 s with only "runtime reported an error". The console stays broken until it is restarted from a terminal. | D-1, then any Ask or Launch. | **MAE-203** |
| D-4 | High | The chain critic step returned "VERDICT: BLOCK" (missing artifact), but the run is `completed` with `critic_verdict: null`, and Run detail shows "Critic verdict none". | D-1. Read the result's "Code Critic (qa)" section against the record. | **MAE-204** |
| D-5 | High | Marking Intake complete auto-created `docs/intake/epics.md` from the synthesis's scope section, with the epics "Constraints" and "Not mentioned ≠ excluded". It added 2 junk work epics (16 milestones) and wrote `dashboard.html` to the project root, without asking. Overall % fell from 10 to 3. The Dashboard says "3%" beside "10 of 100 weight done". | Write a synthesis whose "Scope IN / OUT" heading has bold paragraphs under it, with no `docs/intake/epics.md`. Mark Intake complete. | **MAE-205** |
| D-6 | Medium | Intake's only required artifact is `requirements/*`, the input. The artifact check reads "All required artifacts detected", and Mark complete works before any synthesis exists. `--discover-milestones` reports Intake "completed (confidence 0.85)" on a fresh project. `docs/*synthesis*.md` never matches `docs/intake/synthesis-*.md`. | A fresh project with a brief. Open Milestones. | **MAE-206** |
| D-7 | Medium | The chained Launch run records `tokens: null, cost: null`. Run detail, Runs and the Dashboard show "n/a" or "$0.00" for a run that spent money on two providers. Spend cannot be verified from the console. | D-1 | **MAE-200** |
| D-8 | Medium | The header banner says "Runs locally with your credentials. Nothing leaves this machine." on a paid-runtime console. The brief and the prompts went to Anthropic and Moonshot. | Any console with `--runtime claude-cli` | **MAE-207** |
| D-9 | Medium | The chain planner added "Implement the requested changes" for a read-only discovery prompt and picked `visual-basic-engineer` for it, which suggests registry order (MAE-171). | D-1. `chain.step_started step=2 agent_id=visual-basic-engineer` | **MAE-208** (and MAE-171) |
| D-10 | Low | Redaction false positive: `_BEARER_RE` (`(bearer|basic)\s+\S{8,}`, `events/redact.py:67`) turns "Visual Basic Engineer" into "Visual Basic [REDACTED]". | D-9. The step heading in the result. | **MAE-209** |
| D-11 | Low | Tool calls in `kimi-cli` chain steps appear in the live log as `tool · {}`, with no tool name or input. | D-1 | **MAE-210** |
| D-12 | Low | The default milestone template lists client-specific paths `Core/` and `ProfitStrategyService/` under Implementation. `--discover-milestones` writes `milestones.yaml`, although design §6 says it "only prints suggestions". | `maestro --discover-milestones` in an empty repo | **MAE-211** |

### 5.2 Operator friction

| ID | Severity | Friction | Story |
|---|---|---|---|
| F-1 | Medium | Every Launch opens with "Which repository should I analyze?" (`repo.clarify`), although the console serves one project. Elapsed time ticks while the run waits. The Inbox card repeats the question twice under raw `select` / `repo.clarify` chips. | **MAE-212** |
| F-2 | Medium | A completed run has no follow-up box. To fix a missing artifact, the operator must write a free-form Ask that names a file under `.open-maestro/runs/`, and must know to turn chain off. | **MAE-213** |
| F-3 | Medium | Launch has no chain toggle. Ask defaults chain to on (dry run defaults to on, which is good). The operator cannot keep a Launch to one agent on one runtime. | **MAE-201** |
| F-4 | Low | The Launch card says "read_only yes" and "Writes docs/intake/synthesis-{date}.md" together, with the raw `{date}` and the `agent_hint` jargon. Cost tier reads "—" for "console default" and fills in only when the same model is picked by name. The model picker lists 21 raw ids, including 13 marked unavailable and models on other runtimes. | **MAE-214** |
| F-5 | Low | 5m40s with mostly `runtime.working duration_ms=…` heartbeats and no token or cost movement. Nothing on screen says which runtime is working right now. | MAE-195, MAE-201 |
| F-6 | Low | The console prints its URL 10-15 s after start, with no "starting…" line. The token is single-use, so a browser that fails before the cookie exchange needs a terminal restart. | none (README documents the token) |
| F-7 | Info | `design-001` is not offered until Execution Planning is current. An operator going "intake→blueprint" has to run `plan-001`/`plan-002`, or Start Design Blueprint on the board, first. | none (as designed) |

### 5.3 What worked

- Token hand-off and cookie: no console errors on any screen, on either console.
- Dry run on Ask: no model call and no session.
- SSE live log: the mid-turn question shown on both Run detail and the Inbox.
- The Inbox badge for a pending interaction.
- The run lock pill ("Running intake-001 · 00:21").
- The Ask path on `claude-cli` with chain off: correct model, real tokens and cost, artifact written.
- Mark complete without Force once a required artifact exists.
- The runs list across both consoles.
- No secret on disk.

### 5.4 Why the run stopped before `design-001`

The brief allowed `design-001` only while cumulative cost was below $2.5. Measured Claude spend was about $0.17, but the run stopped anyway:

1. The Launch path recorded `cost: null` and ran on an unbudgeted provider (D-1, D-7), so the $2.5 gate could not be checked from the records.
2. A `design-001` Launch would chain the same way, with no chain toggle on Launch (F-3), and spend on Kimi again with no way to stop it at $2.
3. `design-001` was not offered (F-7). Reaching it meant two more chained Launches (`plan-001`, `plan-002`) under the same risk.

The X-1 result would not change: the terminal restart for D-3 already fails "without a terminal".

## 6. Verdict on X-1 (paid runtime)

**PARTIAL.** On `claude-cli` (Haiku 4.5) the operator did the following from the browser:

- opened the console
- launched `intake-001` and answered its mid-turn question
- watched the live log, recovered the synthesis with an Ask
- marked Intake & Discovery complete without Force

But:

1. The run needed **one terminal action** beyond starting the console: a restart to clear the poisoned session (D-3).
2. The playbook's own Intake prompt **cannot write its artifact** (D-2).
3. The run **escaped the pinned runtime** to `kimi-cli`, unreported (D-1, D-7).
4. Completing Intake **corrupted the plan** with junk epics (D-5).
5. The blueprint was not reached (§5.4).

X-1 stays **MET on the scripted runtime** (PR #53, #56, CI walkthrough). On a paid runtime it is **not yet MET**.

To retest, fix D-1, D-2 and D-3 first, then D-5 (stories MAE-191, MAE-200..203, MAE-205), and re-run this script up to step 10.

## 7. Round 2 (e1.1, 2026-12-01)

The e1.1 hardening slice (build plan `docs/build-plan-e2-gates-review.md` §3.0) has this exit criterion: "A repeat of qa-003 reaches design-001 on the pinned runtime, with cost visible for chained runs, for a total spend ≤ $5". This round re-runs §2 and §3 against `main` at `f53dd89`, which includes #61 (MAE-191, MAE-200, MAE-201) and #62 (MAE-202, MAE-203, MAE-205, MAE-206).

**Verdict: FAIL. The exit criterion is not met.** The pin held everywhere Maestro controls it. No step ran on Kimi, and chained-run cost is visible per step. D-1, D-2, D-3, D-5, D-6, D-7 and F-3 pass. design-001 was not launched, for two reasons:

1. Execution Planning cannot produce its required artifact from Launch (D-14). design-001 was offered only after **Start Design Blueprint** on the board.
2. Spend ran far above round 1. The intake chain cost $1.17 on a Haiku pin, and the plan-001 attempt cost about $1.46. Most of the money went to Claude Code subagents on Opus 5.5 and Sonnet 5.5 that the pin does not reach (D-13). The run was stopped at about $2.63 to stay under the $4 abort line. A chained design-001 would likely have crossed it.

### 7.1 Setup

| Item | Value |
|---|---|
| Tested commit | `f53dd89` (branch `docs/e11-uat-round2`), SPA built with `npm ci && npm run build` |
| Environment | macOS (Darwin 25.5.0), Python 3.12 via uv, Claude Code CLI 2.1.292 on the real `HOME`, Kimi CLI logged in (`GET /api/models` listed `kimi-cli/kimi-coding-fast` and `kimi-cli/kimi-k3` as available), Chrome at 1280×900 through Claude in Chrome |
| Console | `maestro --ui --no-browser --ui-port 0 --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync`, the §3 step 0 command. The pin comes from flags, not config. `GET /api/models` → `"default": {"runtime": "claude-cli", "model": "claude-haiku", "chain": true}` |
| Project | Throw-away `acme-uat`: `git init`, a 17-line `requirements/brief.md` ("Expense report export to CSV", Ledgerly, the same scenario as round 1), one commit, then `maestro --discover-milestones` |
| Screenshots | Session scratchpad `shots/r2-*-1280.jpg`, not committed. Run records, event logs and the synthesis were copied to `scratchpad/uat2-evidence/` before the project was deleted. |

`--discover-milestones` on the fresh project (D-6 at the CLI) printed:

```
default/intake-discovery: in_progress (confidence 0.7) — 1/2 required artifacts detected.
    missing: docs/intake/synthesis*.md
```

### 7.2 Script as run

| # | Step | Result |
|---|---|---|
| 1 | Open the token URL | The Dashboard read 0%, "0 of 100 weight done", and Awaiting action listed "intake-discovery: 1 required artifact missing docs/intake/synthesis*.md". |
| 1a | Milestones, before any run (D-6) | Intake artifacts: `requirements/*` detected, `docs/intake/synthesis*.md` required, not detected. The artifact check read "1 required artifact missing". **Mark complete** was disabled (`disabled: true`), with the hint "Mark complete unlocks when every required artifact exists." |
| 2 | Launch → `intake-001` | The card read "read_only no" and "Writes docs/intake/synthesis-{date}.md". The confirm sheet showed Runtime `claude-cli` "**enforced for every step: claude-cli/claude-haiku**" and Chain "on: may plan several agent steps" (checked), with Read-only "no" and Cost tier "—". |
| 3-5 | Launch (chain on), answer `repo.clarify` | Run `01M8QKD6NYNWGP03CSCH5ZWNN6`. "Which repository should I analyze?" appeared again (F-1), and Submit resolved it in 4 s. The live log showed `step 1/3 · research · claude-cli/claude-haiku`, `step 2/3 · visual-basic-engineer · claude-cli/claude-haiku` and `step 3/3 · code-critic · claude-cli/claude-haiku · done · APPROVE`. |
| 6 | Run detail | `completed`, 3m 56s, tokens 72 / 6,872, cost **$1.17**. The steps table had 4 rows (research, visual-basic-engineer, code-critic, planner), each showing `claude-cli/claude-haiku`, tokens and cost. Critic verdict APPROVE. No `runtime_mismatch` alert, no `usage_partial` (`≥`) marker, no notices banner. Permission denials: Bash and Write (the planner turn, see D-13). |
| 6a | Disk (D-2) | `docs/intake/synthesis-2026-12-01.md` (5,429 bytes). Chain step 2 also committed it to the project's git (`33d9a51`). |
| 6b | Ask right after (D-3) | Chain off, dry run off, agent auto. Run `01M8QKRD1BQJ5QREYCSJD2RGG0` **completed in 11 s, $0.11**, answering "Intake Synthesis: Expense Report CSV Export". The console log shows `Resuming session '57890fdc-…' via runtime 'claude-cli'`. No restart was needed, and no recovery notice appeared, because none was needed. The keyword router picked `golang-engineer` for this question. |
| 8-9 | Milestones → Intake (D-6, D-5) | All three artifacts detected. "All required artifacts detected." **Mark complete** was enabled and was clicked once. Toast: "Intake & Discovery marked complete · overall 10%". The board still shows 1 epic. |
| 9a | Dashboard (D-5) | **OVERALL 10%, 10 of 100 weight done**. Current Execution Planning, next Design Blueprint. Project root: `.git .open-maestro docs requirements` (no `dashboard.html`). `docs/intake/` contains only `synthesis-2026-12-01.md` (no `epics.md`). |
| 10a | Launch → `plan-001` | The card read "**read_only yes**" and "Writes docs/execution-plan-{date}.md". On the confirm sheet, Chain defaulted to **off: one agent, one runtime** for this read-only prompt (F-3). The pin was shown as before. |
| 10b | plan-001 run `01M8QKV7VXCB58TW2JD44FNPGX` | `research` ran on `claude-cli/claude-haiku`. Then the read-only → writer handoff (`pm.py:788-811`) started `javascript-engineer` on `claude-cli/claude-haiku`. Both were held read-only and tried 5 Claude Code subagents (Opus 5.5) to get the file written. After 5m 35s, at about $3.1 cumulative by the then-current estimate, the operator pressed **Cancel run**. Status `cancelled`. Tokens "—", cost **n/a**. No `docs/execution-plan*.md` was written. |
| 10c | Board → **Start Design Blueprint** | Launch now lists `design-001` "Draft data and API contract", read_only no. The confirm sheet shows "enforced for every step: claude-cli/claude-haiku" and Chain on. **Not launched** (spend). |
| 11 | Runs | 4 rows: intake-001 $1.17, Ask $0.11, plan-001 cancelled n/a, kimi probe (dry run) n/a. The list has no runtime column, so the kimi-pinned row reads `claude-haiku`. |
| 12 | SIGINT to the console PID (49956), secret scan | The anchored scan from §3 step 12 matched nothing (exit 1). |

### 7.3 Per-defect results

| ID | Round 1 | Round 2 | Evidence |
|---|---|---|---|
| D-1 chain left the pin for `kimi-cli` | FAIL | **PASS** | Every `chain.step_*` and `runtime.started` in all runs reads `claude-cli` / `claude-haiku`. All 4 step rows and the planner row too. `grep runtime.started` across the run logs: 26 `claude-cli`, 0 `kimi-cli`. No console child process was ever `kimi`. Caveat: nested Claude Code subagents ran on Opus and Sonnet (D-13). |
| D-2 intake-001 could not write its synthesis | FAIL | **PASS** | `intake-001` is `read_only no`. The synthesis exists after Launch with no operator workaround. Caveat: the file was written by a background Claude Code `engineer` subagent (Opus 5.5) that chain step 1 spawned. The research agent's own Write was denied (D-13). The same defect remains in `plan-001` (D-14). |
| D-3 console dead after a chained run | FAIL | **PASS** | The Ask after the chain completed in 11 s by resuming `57890fdc` on `claude-cli`. The later `plan-001` also resumed it. |
| D-5 Mark complete created junk epics; 3% vs "10 of 100" | FAIL | **PASS** | 10% and "10 of 100 weight done". One epic. No `docs/intake/epics.md`, no `dashboard.html`. |
| D-6 Mark complete offered before the synthesis exists | FAIL | **PASS** | Before: disabled, 1 required artifact missing. After: enabled. The CLI discovery reports `in_progress`, not `completed`. |
| D-7 chained run had no tokens or cost | FAIL | **PASS** (completed runs) | Record `cost: 1.1653107`, `tokens: {input: 72, output: 6872}`, 4 `steps`. A **cancelled** run still records `null` (D-15). |
| F-3 no chain toggle on Launch | Open | **PASS** | Toggle present. Default on for `intake-001` and `design-001`, off for read-only `plan-001`. |
| #61 per-step runtime/model/tokens/cost rows | — | **PASS** | Run detail steps table (screenshot `r2-run-steps-table-1280.jpg`), and `steps[]` in the record (§7.4). |
| #61 `runtime_mismatch` / `usage_partial` / notices banner | — | **PASS** (negative only) | All three are false or empty on every run, which is correct: no mismatch occurred. **Could not verify** how the red mismatch alert, the `≥ $x` partial totals or the notices banner render, because nothing triggered them. |
| #61 422 `unknown_pin` | — | **PASS** | `POST /api/runs {"runtime":"nope-cli"}` → `422 {"error":"unknown_pin","detail":"Unknown runtime 'nope-cli'."}`. `{"model":"no-such-model"}` → `422 … "Unknown model 'no-such-model'."` |
| #61 explicit `runtime: "kimi-cli"` on a pinned console | — | **Accepted; record incoherent** | `POST /api/runs {"text":"pin probe: reply OK","runtime":"kimi-cli","dry_run":true,"chain":false}` → `202`. The dry-run record says `runtime: kimi-cli`, **`model: claude-haiku`** (D-16). No model call, no `runtime.started`, no child process. **Could not verify** what a non-dry run does with that pair. It was deliberately not run, to avoid Kimi spend. |
| #62 `POST /api/session/reset` | — | **PASS** (API) | Idle console → `200 {"reset":true,"session_id":"57890fdc-5f95-4ff9-8981-5fedb2ae3846"}`. **Could not verify** the **Reset session** button. It appears only on a failed console run, and no console run failed. |
| #62 session-not-found auto-recovery notice | — | **Could not verify** | Never triggered. The chained run's saved session was the critic step's `claude-cli` session, which resumes fine. |
| D-4 (B1.2) critic verdict lost | FAIL | Not in scope (improved) | `critic_verdict: APPROVE` was recorded and shown. A BLOCK verdict was not exercised. |

Still present and out of e1.1 scope: F-1 (`repo.clarify` on every Launch), D-8 (banner "Nothing leaves this machine."), D-9 (step 2 `visual-basic-engineer` for a discovery prompt), D-10 (result heading "Visual Basic [REDACTED] (engineer)"), F-4 (Cost tier "—").

### 7.4 Evidence

`.open-maestro/runs/01M8QKD6NYNWGP03CSCH5ZWNN6.yaml` (intake-001, `prompt` and `result_excerpt` trimmed):

```yaml
id: 01M8QKD6NYNWGP03CSCH5ZWNN6
surface: ui
dry_run: false
status: completed
started: '2026-12-01T01:27:17.438649Z'
ended: '2026-12-01T01:31:13.923951Z'
prompt: Read the PRD/RFP in the requirements/ folder and any linked documents. …(trimmed)
prompt_id: intake-001
epic_id: default
milestone_id: intake-discovery
agent: code-critic
runtime: claude-cli
model: claude-haiku
session_id: 57890fdc-5f95-4ff9-8981-5fedb2ae3846
tokens:
  input: 72
  output: 6872
cost: 1.1653107
critic_verdict: APPROVE
permission_denials:
- tool: Bash
  input_summary: command=mkdir -p /private/tmp/claude-501/-Users-jj-dev-open-maestro/44343988-79df-4989-b633-48d4656b59b2/scr
- tool: Write
  input_summary: file_path=/private/tmp/claude-501/-Users-jj-dev-open-maestro/44343988-79df-4989-b633-48d4656b59b2/scratchpad/u
artifact_warning: null
awaiting: 0
error: null
result_excerpt: '# Chain result (3 step(s))  ## Research (research) Runtime: claude-cli …(trimmed)'
steps:
- index: 1
  agent: research
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 753
  cost: 0.5913197
  verdict: null
  is_error: false
- index: 2
  agent: visual-basic-engineer
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 34
    output: 2497
  cost: 0.1273699
  verdict: null
  is_error: false
- index: 3
  agent: code-critic
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 18
    output: 2798
  cost: 0.0926497
  verdict: APPROVE
  is_error: false
- index: 4
  agent: planner
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 824
  cost: 0.3539714
  verdict: null
  is_error: false
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
```

First 10 live-log lines (from the `.ndjson`):

```
01:27:17.439 run.started prompt_id=intake-001 model=claude-haiku runtime=claude-cli surface=ui
01:27:17.465 interaction.requested id=40b90b6ab1c061c1 key=repo.clarify kind=select message=Which repository should I analyze? …
01:27:21.145 interaction.resolved id=40b90b6ab1c061c1 key=repo.clarify outcome=answered
01:27:21.228 task.received prompt=Current task: Read the PRD/RFP in the requirements/ folder and any linked documents. …
01:27:21.232 source.load level=high artifacts=28 repos=0 memories=0
01:27:21.232 agent.selected agent_id=research role=research model=smart
01:27:26.254 runtime.working duration_ms=5004
01:27:31.255 runtime.working duration_ms=10006
01:27:36.257 runtime.working duration_ms=15007
01:27:38.499 runtime.text delta=Understood. I'll delegate this requirements synthesis task to the Research agent …
```

The chain lines that follow, as the UI renders them:

```
11:28:36.266 chain.step_started    step 1/3 · research · claude-cli/claude-haiku
11:30:08.479 chain.step_completed  step 1/3 · research · claude-cli/claude-haiku · done
11:30:08.480 chain.step_started    step 2/3 · visual-basic-engineer · claude-cli/claude-haiku
11:30:39.856 chain.step_completed  step 2/3 · visual-basic-engineer · claude-cli/claude-haiku · done
11:30:39.856 chain.step_started    step 3/3 · code-critic · claude-cli/claude-haiku
11:31:13.891 chain.step_completed  step 3/3 · code-critic · claude-cli/claude-haiku · done · APPROVE
11:31:13.930 run.completed         status=completed · critic_verdict=APPROVE
```

**design-001 was not launched, so it has no run record.** In its place, `.open-maestro/runs/01M8QKV7VXCB58TW2JD44FNPGX.yaml` (plan-001, cancelled):

```yaml
id: 01M8QKV7VXCB58TW2JD44FNPGX
surface: ui
dry_run: false
status: cancelled
started: '2026-12-01T01:34:57.406950Z'
ended: '2026-12-01T01:40:32.588700Z'
prompt: First, re-verify the intake synthesis's load-bearing claims (reuse ass …(trimmed)
prompt_id: plan-001
epic_id: default
milestone_id: execution-planning
agent: null
runtime: claude-cli
model: claude-haiku
session_id: null
tokens: null
cost: null
critic_verdict: null
permission_denials: []
artifact_warning: null
awaiting: 0
error: null
result_excerpt: null
steps: []
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
```

First 10 live-log lines:

```
01:34:57.408 run.started prompt_id=plan-001 model=claude-haiku runtime=claude-cli surface=ui
01:34:57.436 interaction.requested id=e61da0a2773d0a44 key=repo.clarify kind=select message=Which repository should I analyze? …
01:35:02.526 interaction.resolved id=e61da0a2773d0a44 key=repo.clarify outcome=answered
01:35:02.560 task.received prompt=Current task: First, re-verify the intake synthesis's load-bearing claims …
01:35:02.567 source.load level=high artifacts=28 repos=0 memories=0
01:35:02.567 agent.selected agent_id=research role=research model=smart
01:35:02.607 runtime.started runtime=claude-cli agent_id=research model=claude-haiku session_id=57890fdc-5f95-4ff9-8981-5fedb2ae3846 resume=True fork=False
01:35:07.613 runtime.working duration_ms=5004
01:35:11.711 runtime.text delta=Understood. I'm conducting Phase 1 and Phase 2 verification of the intake synthesis's claims …
01:35:12.039 tool.call tool_name=Glob input_summary=path=/private/tmp/claude-501/… 
```

Later: `01:35:48.584 runtime.started runtime=claude-cli agent_id=javascript-engineer model=claude-haiku … resume=False` (the writer handoff), then `11:40:32.597 run.completed status=cancelled`.

Disk after Mark complete:

```
$ ls docs/intake/
synthesis-2026-12-01.md
$ ls -a        # project root
.  ..  .git  .open-maestro  docs  requirements
```

The project was a git repo, as in §2. Its log: `33d9a51 docs: add intake synthesis for Expense Report CSV Export` (made by chain step 2) on top of `e8342d3 brief`.

Registry: `diff` of `~/.open-maestro/projects.yaml` shows exactly one added row, `id: acme-uat-29d99a20`, `name: acme-uat`, `path: …/scratchpad/uat2/acme-uat`. It still points at the deleted path (MAE-215, open). `~/.open-maestro/ui-servers.yaml` has no entry for port 62724.

### 7.5 Spend

| Item | Duration | Maestro record | Claude CLI session logs (estimate) |
|---|---|---|---|
| intake-001 Launch, chain (planner, 3 steps, nested subagents) | 3m 56s | **$1.1653** | about $1.07 |
| Ask (D-3 check) | 11 s | **$0.1060** | about $0.11 |
| plan-001 Launch, single agent with writer handoff, cancelled | 5m 35s | **n/a** (`cost: null`, D-15) | about $1.46 |
| kimi-cli probe, dry run | 0 s | n/a | $0 (no model call) |
| **Total** | | **$1.27 recorded** | **about $2.63** |

Source: every assistant message in `~/.claude/projects/-private-tmp-…-scratchpad-uat2-acme-uat/*.jsonl` and `*/subagents/*.jsonl`, deduplicated by message id and request id, priced at list prices per MTok:

- Haiku 4.5: $1 input, $5 output
- Opus 5.5: $4 input, $20 output, cache read $0.20
- Sonnet 5.5: $2 input, $10 output, cache read $0.20
- Cache write: 1.25× input (5-minute TTL), 2× input (1-hour TTL)

By model: **Haiku 4.5 $1.29, Opus 5.5 $1.12, Sonnet 5.5 $0.22**. 51% of the spend was on models the operator did not pin. No Kimi spend: no `runtime.started runtime=kimi-cli`, and no console child process.

The cap was $5, with an abort at about $4. During the run, the stop decision was made at an estimate of $3.12, which used older and higher Opus and Sonnet prices. With current prices the cumulative spend was about $2.63. design-001 was still not launched. The intake chain cost $1.17, plan-001 about $1.46 with nothing produced, and a chained design-001 is the larger prompt, so it would likely have crossed $4.

### 7.6 New defects (for the PM; the story CSV is not edited)

| ID | Severity | Defect | Repro | Proposed story |
|---|---|---|---|---|
| D-13 | **High** | **The pin does not reach Claude Code subagents.** In a turn pinned to `claude-cli` / `claude-haiku`, the operator's own `~/.claude` agents start through the `Agent` tool (background, `requestNonInteractive`) and run on `claude-opus-5-5` and `claude-sonnet-5-5`. That was 51% of this run's spend, while every record and step row says `claude-haiku`. The same subagents bypass Maestro's read-only role guard. The research step's own Write and Bash were denied (`permission_denials`), yet a background `engineer` subagent wrote `docs/intake/synthesis-…md`. | Console pinned as in §3 step 0, with a `~/.claude/agents/*.md` that names a non-Haiku model. Launch `intake-001`. `~/.claude/projects/<cwd>/<session>/subagents/*.jsonl` shows `"model":"claude-opus-5-5"`. | "Pinned claude-cli turns keep nested subagents on the pin (or disable them), and the run record reports per-model usage." For example, run `claude` with the operator's agents and settings isolated, or with the subagent model forced to the pin. Mark `runtime_mismatch` or a notice when a different model shows up in the usage. Extends MAE-191. |
| D-14 | **High** | **`plan-001` is still `read_only: true` but must write `docs/execution-plan-{date}.md`**, the only required artifact of Execution Planning. This is the D-2 pattern; MAE-202 fixed only intake-001..003. The read-only → writer handoff runs the writer read-only too, so it spends money and writes nothing. Execution Planning cannot be completed from Launch, and design-001 is offered only through **Start Design Blueprint** on the board. | Complete Intake. Launch `plan-001` (chain off by default). After 5 min, no `docs/execution-plan*.md`, and the agents report "read-only mode". | "Audit every bundled playbook prompt whose text says 'Write …' and is `read_only: true` (plan-001 at least); drop `read_only` or move the write out. A test asserts no `read_only` prompt names an output file." MAE-202 follow-up. |
| D-15 | Medium | **A cancelled run records no tokens or cost.** plan-001 spent about $1.46 (estimate) and shows `tokens: null, cost: null`, "n/a" on Run detail and Runs, and no `steps`. Cancel is the operator's main way to stop runaway spend, and it also hides that spend. | Launch any prompt, then Cancel run after 1 min. | "Cancelled and failed runs record the usage that was spent before the stop (partial, with `usage_partial: true`)." MAE-200 follow-up. |
| D-16 | Low | **An explicit `runtime` without a `model` is recorded with the console's model from another runtime.** `{"runtime":"kimi-cli"}` on a `claude-cli/claude-haiku` console → 202, record `runtime: kimi-cli, model: claude-haiku`, `runtime_mismatch: false`. The Runs list has no runtime column, so the row reads `claude-haiku`. | §7.3 probe | "When a request pins only `runtime`, resolve the model on that runtime (or refuse a cross-runtime model with 422); add a runtime column to Runs." |
| D-17 | Medium | **The chain planner turn is a full agent turn.** Before step 1, the "planner" pass ran tools, hit two permission denials and spawned a subagent. It cost $0.35, 30% of the intake run. Per-step cost on Haiku was $0.09-$0.59, against round 1's $0.15-$0.20 per short turn, because the operator's large `~/.claude` context loads into every step. | Read the intake run's log between `agent.selected` (01:27:21) and `chain.step_started` (01:28:36). | "The chain planner runs as a planning-only call (no tools, no subagents, no operator config)." Related: MAE-171, D-9. |
| D-18 | Low | **Docs drift on the chain session.** CHANGELOG MAE-203 says chain results leave no resumable session id. The intake chain recorded and saved `session_id 57890fdc` (the critic step's `claude-cli` session), and the next Ask and plan-001 resumed it. This works because it is the same runtime, but the console conversation continues inside the critic's context. | §7.2 steps 6 and 6b | "Align the MAE-203 behaviour and CHANGELOG: either drop the chain session id, or document that a same-runtime step session is kept." |

### 7.7 Recommendation

e1.1 fixed the six defects it set out to fix (§7.3). The exit criterion still fails, on two new gaps on the same path:

1. **D-14** blocks intake → design-001 without a board bypass.
2. **D-13** makes a "Haiku-pinned" run cost like an Opus run and hides it.

Fix D-14 and D-13, plus D-15 so that cancel cannot hide spend. Then re-run this script with a $5 cap. For the re-run, consider an empty `~/.claude/agents` for the UAT user, or a pin that covers subagents, so the measured spend reflects Maestro's own calls.
