# e1 Console MVP: UAT playbook and paid-runtime run

- **Date:** 2026-12-01
- **Epic / milestone:** `e1-console-mvp` / `qa-integration` (playbook prompt `qa-003`)
- **Tested commit:** `main` at `800d030` (v4.0.0), SPA built locally with `npm ci && npm run build`
- **Environment:** macOS (Darwin 25.5.0), Python 3.12 via uv, `open-maestro[ui]` from the worktree; Claude Code CLI 2.1.292 logged in on the real `HOME`; Kimi CLI also logged in (this matters, see D-1); Node 26.4.0 with Playwright 1.65.1 headless Chromium at 1280×900
- **Runtime:** `claude-cli`, console pinned to `claude-haiku` (Claude Haiku 4.5, the cheapest Claude model `GET /api/models` lists: tier `fast`, `cost_level low`)
- **Closes:** the caveat in `docs/qa/e1-console-mvp-test-report.md` §2 X-1 ("no run against a paid runtime, and the qa-003 UAT playbook is not written")
- **Verdict:** X-1 "Operator completes intake→blueprint without a terminal" on a paid runtime is **PARTIAL** (§6)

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
