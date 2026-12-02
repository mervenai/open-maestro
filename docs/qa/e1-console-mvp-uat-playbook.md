# e1 Console MVP: UAT playbook and paid-runtime run

- **Date:** 2026-12-01
- **Epic / milestone:** `e1-console-mvp` / `qa-integration` (playbook prompt `qa-003`)
- **Tested commit:** `main` at `800d030` (v4.0.0), SPA built locally with `npm ci && npm run build`
- **Environment:** macOS (Darwin 25.5.0), Python 3.12 via uv, `open-maestro[ui]` from the worktree; Claude Code CLI 2.1.292 logged in on the real `HOME`; Kimi CLI also logged in (this matters, see D-1); Node 26.4.0 with Playwright 1.65.1 headless Chromium at 1280×900
- **Runtime:** `claude-cli`, console pinned to `claude-haiku` (Claude Haiku 4.5, the cheapest Claude model `GET /api/models` lists: tier `fast`, `cost_level low`)
- **Closes:** the caveat in `docs/qa/e1-console-mvp-test-report.md` §2 X-1 ("no run against a paid runtime, and the qa-003 UAT playbook is not written")
- **Verdict:** X-1 "Operator completes intake→blueprint without a terminal" on a paid runtime is **PARTIAL** (§6)
- **Round 2 (e1.1, `f53dd89`):** §7. D-1, D-2, D-3, D-5, D-6, D-7 and F-3 pass on the pinned runtime. The e1.1 exit criterion (design-001 on the pinned runtime, cost visible, ≤ $5) **FAILS**: Execution Planning cannot write its artifact (D-14), and Claude Code subagents ignore the pin (D-13). Spend: about $2.63.
- **Round 3 (e1.1, `ec38348`):** §8. The e1.1 exit criterion **PASSES**. design-001 was reached from Launch on `claude-cli` / Haiku 4.5, every call stayed on the pin (subagents included, no Opus, Sonnet or Kimi tokens), and the chained run's cost matches the provider logs. D-13, D-14, D-15 and D-16 pass. New High defects: handoff runs hide about 44% of spend from the record (D-19), and a read-only step's Bash write corrupted `milestones.yaml`, leaving the console stuck on "Loading…" (D-22). Spend: $1.96.
- **Round 4 (e1.2, `2570e10`):** §9. The e1.2 exit criterion **PASSES**. (a) The handoff run's record equals its session-log spend ($0.4216 vs $0.4216), and so does every completed run with a recorded cost. (b) Read-only steps run in `dontAsk` mode, and their two write attempts (`mkdir`, a Bash heredoc) were denied. (c) After design-001 the console stayed usable on a corrupted plan, and **Restore last good plan** recovered it. D-19..D-22 pass. New Medium defects: the chain planner fails and silently falls back to a template (D-24), and a writer agent can still edit `milestones.yaml` directly (D-25). Spend: $2.03, all Haiku 4.5.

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

## 8. Round 3 (e1.1, 2026-12-01)

This round is the e1.1 exit gate (build plan `docs/build-plan-e2-gates-review.md` §3.0). The exit criterion: "A repeat of qa-003 reaches design-001 on the pinned runtime, with cost visible for chained runs, for a total spend ≤ $5." It re-runs §2 and §3 the way round 2 did, against `main` at `ec38348`. That commit includes #61, #62 and #65 (MAE-217, MAE-218, MAE-219, MAE-220, MAE-222).

**Verdict: PASS. The exit criterion is met.** design-001 was reached from Launch and Mark complete alone, with no board bypass. Every model call ran on `claude-cli` / Claude Haiku 4.5, including the one Claude Code subagent. The session logs contain no Opus, Sonnet or Kimi tokens. The chained intake-001 run records its cost per step, and that cost matches the session logs exactly. Total spend was $2.04 (corrected from $1.96; see the correction note under §8.5).

Two new High defects sit on the same path. They do not break the criterion as written, but they matter before the console is trusted on a paid runtime:

- **D-19.** Turns that hand off from a read-only agent to a writer record only the writer's usage. The records show $1.10 in total against $2.04 actually spent, so 46% of the spend is not shown (corrected from $1.96 and 44%; §8.5).
- **D-22.** A read-only step wrote files through Bash heredocs. Among them, it overwrote `.open-maestro/milestones.yaml` with an invalid plan. After design-001, the Dashboard, Milestones and Launch pages stayed on "Loading…", and the operator could not continue without a terminal.

### 8.1 Setup

| Item | Value |
|---|---|
| Tested commit | `ec38348` (branch `docs/e11-uat-round3`). `uv sync --all-extras`; SPA built with `npm ci && npm run build` |
| Environment | macOS (Darwin 25.5.0), Python 3.12 via uv, Claude Code CLI 2.1.292 on the real `HOME` (48 agents in `~/.claude/agents`, unchanged from round 2). Kimi CLI logged in: `GET /api/models` listed `kimi-cli/kimi-coding-fast` and `kimi-cli/kimi-k3` as available. |
| Browser | **Headless Playwright Chromium at 1280×900**, as in round 1. Claude in Chrome (used in round 2) was not connected in this session. Each step ran as one script with a saved `storage_state`, so the HttpOnly session cookie from the token exchange carried across steps. API probes used same-origin `fetch()` from the page. |
| Console | `maestro --ui --no-browser --ui-port 0 --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync`, the §3 step 0 command (as in round 2). `GET /api/models` → `"default": {"runtime": "claude-cli", "model": "claude-haiku", "chain": true}` |
| Project | Throw-away `acme-uat`: `git init`, a 17-line `requirements/brief.md` ("Expense report export to CSV", Ledgerly, rebuilt from round 2's synthesis because round 2's brief was deleted with its project), one commit, then `maestro --discover-milestones`. Output: `default/intake-discovery: in_progress (confidence 0.7) — 1/2 required artifacts detected. missing: docs/intake/synthesis*.md`, the same as round 2. |
| Observation | A process monitor polled every 0.3 s. For every new `claude` or `kimi` process it recorded argv and the three pin variables (`ps -wwE`). The console's PID was 58903. |
| Evidence | Session scratchpad: `uat3/shots/r3-*-1280.png`, `uat3-evidence/` (run records, event logs, generated docs, the corrupted `milestones.yaml`, `procs.log`, `console.log`). Not committed. |

### 8.2 Script as run

| # | Step | Result |
|---|---|---|
| 1 | Open the token URL | The token left the address bar. Dashboard: 0%, "0 of 100 weight done", Awaiting action "intake-discovery: 1 required artifact missing docs/intake/synthesis*.md". **Initialize** was not offered: `GET /api/project` → `"initialized": true`, because step 0's `--discover-milestones` already created `.open-maestro/` (as in round 2). |
| 2 | Launch → `intake-001` | Card: "read_only no", "Writes docs/intake/synthesis-{date}.md". Confirm sheet: Runtime `claude-cli` "**enforced for every step: claude-cli/claude-haiku**", Chain "on: may plan several agent steps", Read-only "no", Cost tier "—" (F-4). |
| 3-6 | Launch (chain on), answer `repo.clarify` | Run `01M8R3DQJBS0NEJWS9ZB5VY2A6`. "Which repository should I analyze?" appeared (F-1) and was answered with the current directory. The planner chose one step: `chain.step_started step 1/1 · product-owner · claude-cli/claude-haiku`. **Completed in 1m 39s, tokens 76 / 7,668, cost $0.20.** Steps table: product-owner and planner rows, both `claude-cli/claude-haiku`. **Models seen: `claude-haiku-4-5-20251001`.** No `runtime_mismatch` alert, no `≥` marker, no notices banner, no permission denials. |
| 6a | Disk (D-2) | `docs/intake/synthesis-2026-12-01.md` was written by the step agent itself. No subagent ran: the session logs have no `subagents/` directory. |
| 6b | Ask right after (D-3) | Chain off, dry run off (the Ask dry-run box is on by default), agent auto. Run `01M8R3M20TP0890KKY3T1FSXGP` completed in 19 s without a restart. `research` resumed `e4fe892f` (the chain step's session), and the turn then handed off to `gcp-ops` (D-19). Record: $0.11. Actual spend: $0.21. |
| 8-9 | Milestones → Intake → **Mark complete** | "All required artifacts detected." Toast: "Intake & Discovery marked complete · overall 10%". Dashboard: **10%, "10 of 100 weight done"**, current Execution Planning. Project root `.git .open-maestro docs requirements`, so no `dashboard.html`. `docs/intake/` holds only the synthesis, so no `epics.md`. |
| 10a | Launch → `plan-001` (D-14) | Card: "**read_only no**", "Writes docs/execution-plan-{date}.md". Confirm sheet: pin enforced, **Chain on** (the default for a writing prompt). |
| 10b | plan-001 run `01M8R3QF7EHT9R6TKVWNMHDBP5` | **No chain ran, despite "Chain on"** (D-21). `research` resumed the console session with `--disallowedTools Agent,Edit,Task,Write`. The handoff writer `javascript-engineer` then ran with Write and Edit allowed and spawned one Claude Code subagent, which ran **on Haiku** (`subagents/agent-a7b45dc4c9b7e310a.jsonl`, $0.14). **Completed in 6m 07s. `docs/execution-plan-2026-12-01.md` was written.** Record: $0.40, `steps: []`. Actual spend: $0.66 (D-19). |
| 10c | Milestones → Execution Planning → **Mark complete** | "All required artifacts detected." Overall 20%. **Launch now lists `design-001` "Draft data and API contract"** (read_only no). No **Start Design Blueprint** bypass was needed. |
| 10d | Launch → `design-001` | Confirm sheet: "enforced for every step: claude-cli/claude-haiku", Chain on. Run `01M8R44S5CPTZ0JDFS87S2Z8RZ`. No `repo.clarify` this time. Again no chain ran. `research` (read-only flags) resumed `5139dd89` and **wrote all four files through Bash heredocs**, `.open-maestro/milestones.yaml` included (D-22). The `data-engineer` writer then ran, followed by an automatic deep review (`review.blind-reader`, `review.fidelity`: FAIL, 2 personas). **Completed in 6m 24s.** `docs/blueprint-design-and-data-contract.md`, `docs/design-decisions.md` and `docs/decision-register-v1.0.csv` were written. |
| 10e | Run detail (design-001) | **Cost $0.38, tokens 62 / 21,200**, Models seen `claude-haiku-4-5-20251001`. Steps table: data-engineer, review.blind-reader, review.fidelity, all `claude-cli/claude-haiku`. No mismatch, no notices. Actual spend: $0.84 (D-19). |
| 10f | Dashboard / Milestones / Launch after design-001 | **All three stayed on "Loading milestones…" / "Loading prompts…"**. `GET /api/milestones` → `500 {"error":"plan_unreadable","detail":"6 validation errors for MilestonePlan epics.0.milestones.2.blockers.0.description Field required …"}` (D-22). The design-blueprint artifact check could not be seen. |
| D-15 | Ask, chain off, **Cancel run** after 7 s | Run `01M8R4J6BYAFRWK335A5KH10BA`: `cancelled`, `usage_partial: true`, one step row `php-engineer (interrupted)`. Tokens and cost are null, which is correct here: the session log shows $0.00 spent after the cancel point, because no assistant message was produced. |
| D-15b | The same Ask, **Cancel run** after 20 s (supplementary, to exercise the non-null path) | Run `01M8R4MY9SVWDB73RCT2Z0PTZX`: `cancelled`, `usage_partial: true`, `tokens: {input: 49, output: 13}`, `cost: null`, `models_seen: [claude-haiku-4-5-20251001]`. Run detail and Runs show "≥ 49 / ≥ 13" and cost n/a. Actual spend: $0.058. Per MAE-219, cost stays unknown when no call finished. |
| D-16 | `POST /api/runs {"text":"pin probe: reply OK","runtime":"claude-cli","dry_run":true,"chain":false}` | 202. Record `01M8R4PAAMFKTJP53BJ4HDBJ7C`: `runtime: claude-cli`, **`model: claude-haiku`**. |
| D-16 neg | The same with `"runtime":"kimi-cli"` (dry run only) | 202. Record `01M8R4PD9B16AEH9HTAN8EE8YA`: `runtime: kimi-cli`, **`model: kimi-code/kimi-for-coding`**. No model call, and no `kimi` child process of the console. |
| 11 | Runs | 9 rows. The list now has a **Runtime** column. The rows: intake-001 $0.20, Ask $0.11, plan-001 $0.40, design-001 $0.38, two cancelled Asks (n/a), three dry runs (n/a). |
| 12 | SIGINT to the console PID (58903), secret scan | The console stopped. The anchored scan from §3 step 12 matched nothing (exit 1). |

### 8.3 Per-item results

| Item | Round 2 | Round 3 | Evidence |
|---|---|---|---|
| **Exit criterion** (design-001 on the pin, cost visible for chained runs, ≤ $5) | FAIL | **PASS** | design-001 launched and completed from Launch (§8.2 10c-10e). The session logs show only Haiku. The chained intake-001 record shows $0.2013, which equals the session-log estimate. Total $2.04. Caveats: D-19 (record totals hide 46%) and D-22 (the console is unusable after design-001). |
| **D-13** subagents escape the pin (MAE-217) | FAIL | **PASS** | All 12 `claude` children of the console carried `CLAUDE_CODE_SUBAGENT_MODEL=claude-haiku-4-5-20251001 CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1 ANTHROPIC_SMALL_FAST_MODEL=claude-haiku-4-5-20251001`. The one subagent (plan-001 writer) ran on Haiku. `grep -E '"model":"claude-(opus|sonnet)'` over all 8 session jsonl files: 0 lines. `--disallowedTools Agent,Task` is on the planner call and on every read-only `research` call (`Agent,Edit,Task,Write`). Gap: the deep-review persona calls have no tool restrictions at all (D-23). |
| **D-14** plan-001 cannot write (MAE-218) | FAIL | **PASS** | `read_only no`. `docs/execution-plan-2026-12-01.md` exists after Launch, and Mark complete was offered without Force. The writer ran with `--allowedTools Bash,Edit,Grep,Read,Write,…`. |
| **D-15** cancelled run hides spend (MAE-219) | FAIL | **PASS** | Both cancels: `status: cancelled`, `usage_partial: true`, an `(interrupted)` step row, `models_seen`. Tokens are recorded when the stream reported them (20 s probe: 49 / 13). Cost is null by design. The 20 s cancel spent $0.058 that the record cannot show. |
| **D-16** runtime-only pin paired with the wrong model (MAE-220) | Low defect | **PASS** | `claude-cli` → `claude-haiku`. `kimi-cli` → `kimi-code/kimi-for-coding`, not `claude-haiku`. The Runs list has a Runtime column. |
| MAE-217 (c): record cost equals provider spend | — | **FAIL** (new D-19, D-20) | Exact for the chained intake-001. Short by $0.10, $0.25 and $0.45 on the three handoff runs (§8.5). |
| D-1 chain leaves the pin | PASS | **PASS** | Every `runtime.started` / `chain.step_*` reads `claude-cli` / `claude-haiku`. Console children: 12 `claude`, 0 `kimi`. The two `kimi` processes on the machine were older and had other parents: they belonged to other sessions. |
| D-2 intake-001 writes its synthesis | PASS (via an Opus subagent) | **PASS** | Written by the step agent itself on Haiku, with no subagent. |
| D-3 console usable after a chained run | PASS | **PASS** | The next Ask resumed `e4fe892f` and completed in 19 s, with no restart. |
| D-5 Mark complete side effects | PASS | **PASS** | 10% and "10 of 100 weight done". No `epics.md`, no `dashboard.html`. |
| D-6 Mark complete before the synthesis | PASS | **PASS** (partly re-checked) | CLI discovery `in_progress`, and the Dashboard's Awaiting action named the missing synthesis. Mark complete was offered once "All required artifacts detected." **Could not verify** the disabled button before the run: Milestones was not opened before the first Launch. |
| D-7 chained run cost | PASS | **PASS** | intake-001 `cost: 0.2013`, `tokens: {input: 76, output: 7668}`, 2 `steps`. |

Still present, out of e1.1 scope: F-1 (`repo.clarify` on intake-001 and plan-001, though not on design-001), D-8 (banner "Nothing leaves this machine."), F-4 (Cost tier "—"), D-9 (odd agent picks: `gcp-ops` and `php-engineer` for free-form questions).

### 8.4 Evidence

Run records from `.open-maestro/runs/`, re-serialized with `prompt` and `result_excerpt` trimmed.

intake-001, `01M8R3DQJBS0NEJWS9ZB5VY2A6.yaml` (chained):

```yaml
id: 01M8R3DQJBS0NEJWS9ZB5VY2A6
surface: ui
dry_run: false
status: completed
started: '2026-12-01T06:07:11.948436Z'
ended: '2026-12-01T06:08:50.816630Z'
prompt: Read the PRD/RFP in the requirements/ folder and any linked documents. …(trimmed)
prompt_id: intake-001
epic_id: default
milestone_id: intake-discovery
agent: product-owner
runtime: claude-cli
model: claude-haiku
session_id: e4fe892f-a758-4c4b-9d2b-41f6a3c22489
tokens:
  input: 76
  output: 7668
cost: 0.20129930000000001
critic_verdict: null
permission_denials: []
artifact_warning: null
awaiting: 0
error: null
result_excerpt: '# Chain result (1 step(s))  ## Product Owner (universal) Runtime: claude-cli | M …(trimmed)'
steps:
- index: 1
  agent: product-owner
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 66
    output: 5805
  cost: 0.1511943
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
- index: 2
  agent: planner
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 1863
  cost: 0.050105
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
models_seen:
- claude-haiku-4-5-20251001
subagent_models: null
```

Its chain lines:

```
06:07:46.673 chain.step_started step=1 total=1 agent_id=product-owner purpose=Read PRD/RFP in requirements/ folder and linked documents; produce intake synthe … runtime=claude-cli model=claude-haiku
06:08:50.796 chain.step_completed step=1 total=1 agent_id=product-owner is_error=false runtime=claude-cli model=claude-haiku step_tokens={"input": 66, "output": 5805} step_cost=0.1511943 tokens={"input": 66, "output": 5805} cost=0.1511943
06:08:50.820 run.completed status=completed tokens={"input": 76, "output": 7668} cost=0.20129930000000001 awaiting=0 session_id=e4fe892f-a758-4c4b-9d2b-41f6a3c22489 dry_run=false runtime=claude-cli model=claude-haiku runtime_mismatch=false mixed_runtimes=false model_swapped=false usage_partial=false step_count=2
```

plan-001, `01M8R3QF7EHT9R6TKVWNMHDBP5.yaml` (handoff, not chained):

```yaml
id: 01M8R3QF7EHT9R6TKVWNMHDBP5
surface: ui
dry_run: false
status: completed
started: '2026-12-01T06:12:31.086850Z'
ended: '2026-12-01T06:18:38.315866Z'
prompt: First, re-verify the intake synthesis's load-bearing claims (reuse ass …(trimmed)
prompt_id: plan-001
epic_id: default
milestone_id: execution-planning
agent: javascript-engineer
runtime: claude-cli
model: claude-haiku
session_id: 5139dd89-6ac9-4336-8a45-71cf40107c20
tokens:
  input: 10
  output: 773
cost: 0.40366920000000006
critic_verdict: null
permission_denials: []
artifact_warning: null
awaiting: 0
error: null
result_excerpt: '✅ **[Engineer] Execution plan created successfully**  ```json {   "deliverable": …(trimmed)'
steps: []
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
models_seen:
- claude-haiku-4-5-20251001
subagent_models: null
```

design-001, `01M8R44S5CPTZ0JDFS87S2Z8RZ.yaml` (handoff plus deep review, not chained):

```yaml
id: 01M8R44S5CPTZ0JDFS87S2Z8RZ
surface: ui
dry_run: false
status: completed
started: '2026-12-01T06:19:47.245862Z'
ended: '2026-12-01T06:26:11.679115Z'
prompt: Draft the data and API contract for the Default Track epic. Label the  …(trimmed)
prompt_id: design-001
epic_id: default
milestone_id: design-blueprint
agent: data-engineer
runtime: claude-cli
model: claude-haiku
session_id: 04fc2c03-5338-48a0-b422-79ea2cd91018
tokens:
  input: 62
  output: 21200
cost: 0.382417
critic_verdict: null
permission_denials: []
artifact_warning: null
awaiting: 0
error: null
result_excerpt: Understood. The Research agent has completed the data and API contract drafting. …(trimmed)
steps:
- index: 1
  agent: data-engineer
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 2075
  cost: 0.1126575
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
- index: 2
  agent: review.blind-reader
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 18
    output: 6597
  cost: 0.1015287
  verdict: null
  is_error: false
  models_seen: []
- index: 3
  agent: review.fidelity
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 34
    output: 12528
  cost: 0.1682308
  verdict: null
  is_error: false
  models_seen: []
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
models_seen:
- claude-haiku-4-5-20251001
subagent_models: null
```

First 10 live-log lines of design-001 (from the `.ndjson`):

```
06:19:47.247 run.started prompt_id=design-001 model=claude-haiku runtime=claude-cli surface=ui
06:19:47.278 task.received prompt=Current task: Draft the data and API contract for the Default Track epic. Label  … agent_id=research runtime=claude-cli
06:19:47.282 source.load level=high artifacts=31 repos=0 memories=0
06:19:47.282 agent.selected agent_id=research role=research model=smart
06:19:47.313 runtime.started runtime=claude-cli agent_id=research model=claude-haiku session_id=5139dd89-6ac9-4336-8a45-71cf40107c20 resume=true fork=false
06:19:52.319 runtime.working duration_ms=5004
06:19:57.322 runtime.working duration_ms=10007
06:20:02.322 runtime.working duration_ms=15007
06:20:07.324 runtime.working duration_ms=20008
06:20:09.711 runtime.text delta=I'm assigned to the Research specialist role for this contract-drafting task. I' …
```

Then: `06:22:51.548 runtime.started runtime=claude-cli agent_id=data-engineer model=claude-haiku … resume=false` (the writer handoff), then the two review personas, then `run.completed status=completed`. `chain.step_*` events: none.

Cancelled Ask (D-15 probe, cancelled at 7 s), `01M8R4J6BYAFRWK335A5KH10BA.yaml`:

```yaml
id: 01M8R4J6BYAFRWK335A5KH10BA
surface: ui
dry_run: false
status: cancelled
started: '2026-12-01T06:27:06.750720Z'
ended: '2026-12-01T06:27:13.805786Z'
prompt: List the files in the docs folder of this project, then summarise each …(trimmed)
prompt_id: null
epic_id: null
milestone_id: null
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
steps:
- index: 1
  agent: php-engineer (interrupted)
  runtime: claude-cli
  model: claude-haiku-4-5-20251001
  tokens: null
  cost: null
  verdict: null
  is_error: false
  models_seen: []
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: true
notices: []
models_seen: []
subagent_models: null
```

Supplementary cancel at 20 s, `01M8R4MY9SVWDB73RCT2Z0PTZX.yaml` (the usage fields):

```yaml
id: 01M8R4MY9SVWDB73RCT2Z0PTZX
status: cancelled
started: '2026-12-01T06:28:36.793843Z'
ended: '2026-12-01T06:28:56.849409Z'
tokens:
  input: 49
  output: 13
cost: null
steps:
- index: 1
  agent: php-engineer (interrupted)
  runtime: claude-cli
  model: claude-haiku-4-5-20251001
  tokens:
    input: 49
    output: 13
  cost: null
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
runtime_mismatch: false
usage_partial: true
models_seen:
- claude-haiku-4-5-20251001
```

**`--disallowedTools` argv.** It does not appear in `console.log` or in the event stream. It was observed in the process listing of the console's children (`ps -ww`). Flags per call:

```
06:07:25 planner (intake chain)        --model claude-haiku-4-5-20251001 --disallowedTools Agent,Task
06:07:47 product-owner (chain step)    --model claude-haiku-4-5-20251001 --allowedTools Read,Bash,Write,mcp__mcp-vector-search__* --disallowedTools Edit
06:10:39 research (Ask, resume)        --resume e4fe892f-… --allowedTools Bash,Grep,Read,mcp__… --disallowedTools Agent,Edit,Task,Write
06:10:48 gcp-ops (Ask handoff writer)  --allowedTools Bash,Edit,Grep,Read,Write,mcp__…
06:12:44 research (plan-001, resume)   --resume ead63c13-… --allowedTools Bash,Grep,Read,mcp__… --disallowedTools Agent,Edit,Task,Write
06:15:53 javascript-engineer (writer)  --allowedTools Bash,Edit,Grep,Read,Write,mcp__…
06:19:47 research (design-001, resume) --resume 5139dd89-… --allowedTools Bash,Grep,Read,mcp__… --disallowedTools Agent,Edit,Task,Write
06:22:51 data-engineer (writer)        --allowedTools Bash,Edit,Grep,Read,Write,mcp__…
06:23:15 review.blind-reader           --max-turns 12  (no allow/deny lists)
06:24:17 review.fidelity               --max-turns 12  (no allow/deny lists)
```

Every one of these processes had `CLAUDE_CODE_SUBAGENT_MODEL=claude-haiku-4-5-20251001`, `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` and `ANTHROPIC_SMALL_FAST_MODEL=claude-haiku-4-5-20251001` in its environment.

Disk after design-001:

```
$ ls -a        # project root
.  ..  .git  .open-maestro  docs  requirements
$ ls docs/ docs/intake/
docs/:
blueprint-design-and-data-contract.md  decision-register-v1.0.csv  design-decisions.md  execution-plan-2026-12-01.md  intake
docs/intake/:
synthesis-2026-12-01.md
```

How design-001's read-only `research` turn wrote its files (from its Claude session log; the Write and Edit tools were blocked):

```
06:21:41 Bash cat > …/acme-uat/docs/blueprint-design-and-data-contract.md << 'EOF'
06:21:59 Bash cat > …/acme-uat/.open-maestro/milestones.yaml << 'EOF'
06:22:10 Bash cat > …/acme-uat/docs/decision-register-v1.0.csv << 'EOF'
06:22:28 Bash cat > …/acme-uat/docs/design-decisions.md << 'EOF'
```

The rewritten plan's Design Blueprint blockers, with no `description` or `epic_id`:

```yaml
    blockers:
    - id: OQ-1
      title: 'Tech stack confirmation (backend, frontend, database)'
      severity: 'tier-1-blocks-design'
      assigned_to: 'Backend Lead'
      due: '2026-12-05'
```

Registry: `diff` of `~/.open-maestro/projects.yaml` shows exactly one added row: `id: acme-uat-2e29bd20`, `name: acme-uat`, `path: …/scratchpad/uat3/acme-uat`. It still points at the deleted path (MAE-215, open). `~/.open-maestro/ui-servers.yaml` has no entry for port 52668.

### 8.5 Spend

Source: every assistant message in `~/.claude/projects/-private-tmp-…-scratchpad-uat3-acme-uat/*.jsonl` and `*/subagents/*.jsonl` (8 files), deduplicated by message id and request id. Prices are list prices per MTok, as in §7.5: Haiku 4.5 $1 / $5, Opus 5.5 $4 / $20, Sonnet 5.5 $2 / $10, cache read 0.1× input (Opus 5.5 and Sonnet 5.5: $0.20), cache write 1.25× input (5 min) or 2× (1 h). The task brief quoted $5 / $25 for Opus and $3 / $15 for Sonnet. Those are Claude Opus 5's and older Sonnet prices; the Claude API model reference lists Opus 5.5 at $4 / $20 and Sonnet 5.5 at $2 / $10, as §7.5 has them. The difference has no effect here: no Opus or Sonnet tokens were spent.

By model:

| Model | Spend | Share |
|---|---|---|
| Claude Haiku 4.5 (`claude-haiku-4-5-20251001`) | **$2.0356** | 100% |
| Claude Sonnet 5.5 | $0 (0 messages) | 0% |
| Claude Opus 5.5 | $0 (0 messages) | 0% |
| Kimi | $0 (no `kimi` child of the console, no `runtime.started runtime=kimi-cli`) | 0% |

By run:

| Run | Duration | Maestro record | Session logs (estimate) | Gap |
|---|---|---|---|---|
| intake-001, chained (planner + 1 step) | 1m 39s | **$0.2013** | $0.2013 | 0 |
| Ask (D-3 check): research → handoff gcp-ops | 19 s | **$0.1148** | $0.2123 | −$0.0975, the research turn (D-19) |
| plan-001: research → handoff javascript-engineer (+1 Haiku subagent) | 6m 07s | **$0.4037** | $0.7276 | −$0.3239: the research turn ($0.3240) is missing (D-19). The writer record equals its own log estimate ($0.4037) |
| design-001: research → handoff data-engineer + 2 review personas | 6m 24s | **$0.3824** | $0.8367 | −$0.4543, the research turn (D-19) |
| Ask cancelled at 7 s (D-15) | 7 s | n/a (no usage observed) | $0.0000 | 0 |
| Ask cancelled at 20 s (D-15b) | 20 s | n/a (tokens ≥ 49 / 13) | $0.0576 | −$0.0576 (cost unknown by design) |
| 3 dry runs (Ask preview, two D-16 probes) | 0-1 s | n/a | $0 | 0 |
| **Total** | | **$1.1022 recorded** | **$2.0356** | 46% not shown |

The spend cap was $5, with an abort at about $4. The peak cumulative spend was $2.04.

**Correction (2026-12-01).** The figures above first read $1.9645 in total and $0.6566 for plan-001. The estimator script (`cost.py`) priced the first jsonl line it met for each message id. Claude Code writes a multi-block assistant message as several lines that share one id, and the first line carries placeholder output counts, so the subagent's output was under-priced. Pricing the last line of each message gives plan-001 $0.7276 and a round-3 total of $2.0356 (66 messages before, 65 after, because duplicates now keep the final line). Only the plan-001 subagent file changes (from $0.1396 to $0.2106, +$0.0711). Every other run's figure is unchanged, the per-run record costs are unchanged, and no PASS or FAIL verdict changes: the total is still far under the $5 cap and every call still ran on Haiku. The apparent $0.07 excess on the plan-001 writer record (old D-20 note) was this estimator error; the record matches the corrected log. Round 4 must price the last line per `(message id, requestId)` pair, not the first. The stories are MAE-232 (this correction) and MAE-231 (token counts on calls that spawn subagents cover only the last turn).

### 8.6 New defects (for the PM; the story CSV is not edited)

| ID | Severity | Defect | Repro | Proposed story |
|---|---|---|---|---|
| D-19 | **High** | **A read-only → writer handoff records only the writer's usage.** `_run_with_handoff` (`orchestrator/pm.py:1415`) runs the read-only agent, then the writer, and the record keeps the writer's result alone: no `steps` rows, `usage_partial: false`. The dropped analysis turn was the larger cost on plan-001 ($0.32) and design-001 ($0.45). The handoff also fires on questions: `_task_requires_writing` (`agents/registry.py:264`) is true for any prompt containing ".md", so the Ask "what is the title of docs/intake/synthesis-….md?" ran two agents. Because the console resumes a session, Launch never chains (D-21), so every Launch after the first takes this path. | Complete intake-001. Launch plan-001, or Ask a question that names a `.md` file. Compare the record's `cost` with the session-log estimate, or with the two `runtime.completed` events in the run's `.ndjson`. | "Handoff turns record one `steps` row per call (analysis + writer) and sum both into tokens and cost; the write heuristic does not treat a file name in a question as a write request." MAE-200 / MAE-217 (c) follow-up. |
| D-20 | Medium | **A resumed `claude-cli` call reports the session's cumulative cost.** On `--resume`, `runtime.completed.cost` for research was $0.2487 (that turn: $0.0975), $0.4388 (that turn: $0.3240) and $0.8580 (that turn: $0.4543). Each figure equals the session's whole spend so far. Today these are exactly the calls D-19 drops, so no record over-counts yet. Counting them as they stand would double-count. The plan-001 writer (a fresh session with one subagent) reported $0.4037. That equals its session-log spend once the estimator is corrected (§8.5), so there is no unexplained $0.07. | Any turn that resumes a session: compare `runtime.completed.cost` with the session jsonl spend after the turn's start time. | "claude-cli usage for a resumed session is the delta for this call (subtract the session's previous total, or sum the turn's assistant messages)." Needed before D-19 is fixed. |
| D-21 | Medium | **"Chain on" is silently ignored once the console has a session.** `pm.py:673-681` chains only when `not resume and not fork`. After the first run the console resumes its session, so plan-001 and design-001 ran a single agent plus a handoff. Meanwhile the confirm sheet said "Chain on: may plan several agent steps", and no notice appeared. The steps table on design-001 is headed "Chain steps" for deep-review rows. On intake-001 the planner row is listed second (index 2) although it ran first. | Complete intake-001 (or any run), then Launch any writing prompt with Chain on. The `.ndjson` has no `planner` call and no `chain.step_*` events. | "A Launch with chain on either runs a chain (fresh or forked session, with the console's context passed in) or the sheet and the run say why it did not; Run detail labels the table 'Calls' when the run was not chained." MAE-201 follow-up. |
| D-22 | **High** | **A read-only step writes through Bash, and it corrupted Maestro's plan.** design-001's `research` call had `--disallowedTools Agent,Edit,Task,Write` but Bash was allowed. It wrote all four design files with `cat > … << 'EOF'`, and also rewrote `.open-maestro/milestones.yaml`, adding blockers with no `description` or `epic_id`. From then on `GET /api/milestones` returned `500 plan_unreadable`. The Dashboard, Milestones and Launch pages stayed on "Loading…" with no error shown. The operator cannot reach design-002 or the artifact check without editing YAML in a terminal (X-1). | §8.2 10d-10f. The session log entries at 06:21:41-06:22:28. | Two stories. (1) "Read-only steps cannot write: no Bash, or only an allowlist of read-only commands. Writes under `.open-maestro/` by any agent are refused or restored." (2) "When the plan cannot be read, the console shows the `plan_unreadable` detail and offers a recovery path (validate, show the bad entry, restore the last good plan), instead of loading forever." |
| D-23 | Low | **Deep-review persona calls have no tool restrictions.** `review.blind-reader` and `review.fidelity` ran with only `--max-turns 12`: no `--allowedTools` and no `--disallowedTools Agent,Task`, although CHANGELOG MAE-217 (b) says reviewers get delegation blocked. The pin env still held any subagent on Haiku, so no spend left the pin. Their step rows have `models_seen: []`. | design-001 (automatic deep review); see the process listing in §8.4. | "Deep-review persona calls run read-only with `--disallowedTools Agent,Task` (and Write/Edit) and report their models." MAE-217 follow-up. |

### 8.7 Recommendation

e1.1 now meets its exit criterion. D-13, D-14, D-15 and D-16 are fixed, and the round-2 regressions hold. Release v4.0.1 can proceed on that basis.

Before the next paid UAT or any operator use on a paid runtime, fix D-22 (Bash writes from read-only steps, and the console locking up on a bad plan) and D-19 with D-20 (handoff spend hidden from the record). Together they mean the console can show about half the real spend and can lock itself after design-001. D-21 decides whether "Chain on" means anything after the first run.

## 9. Round 4 (e1.2, 2026-12-02)

This round is the e1.2 exit gate (build plan `docs/build-plan-e2-gates-review.md` §3.0, "Slice e1.2"). The exit criterion has three parts: **(a)** the record cost is within 5% of the session-log spend on a handoff run; **(b)** a read-only step cannot modify project files; **(c)** the console remains usable after design-001. It re-runs §2 and §3 the way round 3 did, against `main` at `2570e10`. That commit includes #69 and #70 (MAE-224..229).

**Verdict: PASS. All three parts are met.**

- **(a) PASS.** The handoff run (plan-001) records $0.4216 against $0.4216 in the session logs (0.0%), with two rows: `research` (`handoff: true`) and the writer. Every completed run with a recorded cost matches its logs to the cent, chained runs and a resumed call included. The whole round records $1.8584 of $1.9117 spent. The $0.0533 not counted is two calls that the record flags (`usage_partial: true`): one cancel and one resume with no cost baseline, which also carries a notice.
- **(b) PASS.** Every read-only step (`research`, `code-critic`, the chain planner) ran with `--permission-mode dontAsk`, scoped read-only `Bash(...)` rules and the deny list. Read-only steps tried to write twice: `mkdir -p docs/intake` (intake-001) and `cat > docs/execution-plan-….md << 'EOF'` (plan-001, the round-3 D-22 vector). Both landed in `permission_denials`, and no file was written. Every project file created in this round was written by a writer step or its subagent, never inside a read-only step's time window.
- **(c) PASS.** After design-001, Dashboard, Milestones and Launch each rendered in about 1.8 s. That holds even though the plan was unreadable at the time: a *writer* step's Claude Code subagent had edited `.open-maestro/milestones.yaml` into an invalid plan, the same corruption as round 3. `GET /api/milestones` answered 200 with the last good plan and a `plan_unreadable` warning. Every page showed **Restore last good plan**, and one click restored the plan. A deliberate corruption (`: : :`) behaved the same way.

New defects: D-24 (Medium, chain planner fails on every chain and silently falls back to a template), D-25 (Medium, writer agents can still edit `.open-maestro/milestones.yaml` directly), and three Low items (D-26..D-28). §9.6.

### 9.1 Setup

| Item | Value |
|---|---|
| Tested commit | `2570e10` (branch `docs/e12-uat-round4`). `uv sync --all-extras`; SPA built with `npm ci && npm run build`. `maestro 4.0.1` |
| Environment | macOS (Darwin 25.5.0), Python 3.12 via uv, Claude Code CLI 2.1.292 on the real `HOME`. `~/.claude/settings.json` has no `Bash(...)` allow rules. Kimi CLI logged in: `GET /api/models` lists `kimi-cli/kimi-coding-fast` and `kimi-cli/kimi-k3` as available, plus Fable, Opus and Sonnet on `claude-cli`. |
| Browser | Headless Playwright Chromium at 1280×900, one script per step with a saved `storage_state`, as in round 3. API probes used same-origin `fetch()` from the page. |
| Console | `maestro --ui --no-browser --ui-port 0 --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync` (as in rounds 2 and 3). `GET /api/models` → `"default": {"runtime": "claude-cli", "model": "claude-haiku", "chain": true}`. Console PID 55582, port 63267. |
| Project | Throw-away `acme-uat`: `git init`, a 17-line `requirements/brief.md` ("Expense report export to CSV", Ledgerly; rebuilt from round 3's synthesis), one commit, then `maestro --discover-milestones`. Discovery created `milestones.yaml` **and `milestones.yaml.bak`** (both 5,681 bytes). `~/.open-maestro/claude-session-costs.json` did not exist before the first run. |
| Observation | Round 3's process monitor (0.3 s poll, argv plus the three pin variables of every new `claude`/`kimi` process). `find -newer <marker>` snapshots before every Launch. Spend: `cost_fixed.py` pricing (last jsonl line per `(message id, requestId)`), applied per run window of the run record's `started`/`ended`. |
| Evidence | Session scratchpad `uat4/`: `shots/r4-*-1280.png`, `ev/` (run records, ledgers, API bodies, the corrupted plan), `evidence/` (the project's `.open-maestro/` and `docs/`, `procs.log`, `console.log`). Not committed. |

### 9.2 Script as run

| # | Step | Result |
|---|---|---|
| 1 | Open the token URL; Milestones before any run | Dashboard 0%. **Mark complete is disabled** on Intake ("1 required artifact missing: docs/intake/synthesis*.md … Mark complete unlocks when every required artifact exists"). This closes round 3's "could not verify" on D-6. |
| 2 | Launch → `intake-001`, Chain on (default) | Run `01M8TFT6KJNHCXZKN04C15HHVR`. `repo.clarify` asked again (F-1) and answered. **The planner call failed** (`is_error: true`, D-24), so the chain ran the fallback template: `research` (read-only) → `visual-basic-engineer` → `code-critic` (read-only). **Completed in 2m 59s, tokens 112 / 6,557, cost $0.47.** Steps table "Chain steps", four rows (planner listed last), all `claude-cli/claude-haiku`. Models seen `claude-haiku-4-5-20251001`. No `runtime_mismatch`, no notices. **Permission denials: `Bash command=mkdir -p docs/intake`** (the read-only `research` step). The synthesis was written by the writer step's Claude Code subagent (on Haiku), which also ran `git commit` in the project (D-26). |
| 3 | Ask, Chain on, dry run off | Run `01M8TG275CNCNVX2B9419HSDYK`. **It chained as a fresh turn:** `task.received prompt=Conversation so far: User: Read the PRD/RFP …` (the capped transcript), `chained: true`, three steps plus a failed planner (D-24). **No "chain skipped" notice** (the console did not resume). Completed in 35 s, $0.14. |
| 4 | Milestones → Intake → **Mark complete** | "Intake & Discovery marked complete". Dashboard **10%, "10 of 100 weight done"**, current Execution Planning. |
| 5 | Launch → `plan-001`, **Chain toggled off** on the confirm sheet | Confirm sheet: "Agent research from agent_hint", "claude-cli enforced for every step: claude-cli/claude-haiku", "Read-only no". Chain was switched off because, since MAE-227, a chain-on Launch starts a fresh chain and never takes the handoff path (`pm.py`: handoff runs only when the turn is not chained). This is the one deviation from round 3. Run `01M8TG5Y6ZP9SKSAHY22FAHZCY`: `research` **resumed** `48395a48` read-only, tried a heredoc write (denied), then handed off to `javascript-engineer`, which wrote `docs/execution-plan-2026-12-02.md`. **Completed in 3m 32s, tokens 148 / 21,430, cost $0.42.** Run detail table headed **"Calls"**: `1 research (handoff) … $0.19`, `2 javascript-engineer … $0.23`. |
| 6 | Milestones → Execution Planning → **Mark complete** | "Execution Planning marked complete · overall 20%". Launch lists `design-001`. |
| 7 | Launch → `design-001`, Chain on (default) | Run `01M8TGDY6CRX3BHSN8JXW0NC71`. No `repo.clarify`. Fresh chain with the transcript. Planner failed again (D-24), so the template ran: `research` → `visual-basic-engineer` (one Haiku subagent) → `code-critic` (APPROVE). **Completed in 6m 25s, tokens 352 / 18,794, cost $0.82.** `docs/blueprint-design-and-data-contract.md`, `docs/design-decisions.md` and `docs/decision-register-v1.0.csv` were written by the writer's subagent. That subagent **also `Edit`ed `.open-maestro/milestones.yaml`** (04:36:54), adding seven blockers with no `description` or `epic_id` (D-25). No deep-review persona ran: the chain's review was the `code-critic` step. |
| 8 | **(c)** Dashboard / Milestones / Launch after design-001 | All three rendered in about 1.8 s. Each showed the PlanWarning banner ("…could not be read, so the console is showing the last good plan…") with **Restore last good plan**. `GET /api/milestones` 200 with `warnings: ["plan_unreadable: 14 validation errors for MilestonePlan …"]`. `GET /api/prompts` 200. No 4xx/5xx in the page loads. The design-blueprint artifact check is visible: "1 required artifact missing: docs/*spec*.md". |
| 9 | Restore (the agent's corruption) | Dashboard → **Restore last good plan** → `POST /api/milestones/restore` 200, the banner cleared, `GET /api/milestones` 200 with `warnings: []`, Intake and Planning still `completed`. The bad file was kept as `milestones.yaml.unreadable-20261202T144048309584`. |
| 10 | **Resilience probe:** `echo ': : :' >> .open-maestro/milestones.yaml`, reload | `GET /api/milestones` **200** with `warnings: ["plan_unreadable: while parsing a block mapping … line 243, column 1: : : :"]`. Dashboard, Milestones and Launch rendered with the banner. An edit (`PATCH /api/milestones/default/design-blueprint`) → **409 `plan_unreadable`**. **Restore last good plan** → 200, warnings `[]`, the plan parses, and the bad file was kept as `milestones.yaml.unreadable-20261202T144114623972` (its last line is `: : :`). |
| 11 | **D-15 probe:** Ask (chain off), **Cancel run** at 15.0 s | Run `01M8TGXFQAH3H29RJFGWJ3A3VM`: `cancelled`, `usage_partial: true`, `tokens: {input: 25, output: 5}`, **`cost: null`**, one row `php-engineer (interrupted)`, `models_seen: [claude-haiku-4-5-20251001]`. Run detail "≥ 25 / ≥ 5", cost n/a. Spent $0.0434. The cancel dropped session `6698d06c` from the cost ledger (MAE-226 design). |
| 12 | Two tiny Asks, chain off ("Reply with the single word OK") | Both resumed `6698d06c`. First (`01M8TGZEZJ2FS39X8ECS89C4MA`): `cost: null`, `usage_partial: true`, notice **"cost baseline unknown for resumed session 6698d06c-…; its cost is not counted"** (spent $0.0099). Second (`01M8TGZW0XV56PEC7WMVQG824S`): **`cost: 0.0099271`**, equal to its session-log spend ($0.0099), not the session total ($0.33). |
| 13 | Runs | Seven rows, each `claude-cli` / `claude-haiku`: $0.47, $0.14, $0.42, $0.82, n/a (cancelled), n/a, $0.01. The partial rows show "25 / 5" and "9 / 101" with no "≥" (D-27). |
| 14 | SIGINT to the console PID (55582), secret scan | The console stopped. The anchored scan from §3 step 12 matched nothing (exit 1). |

### 9.3 Per-item results

| Item | Round 3 | Round 4 | Evidence |
|---|---|---|---|
| **Exit (a)** handoff record within 5% of jsonl | — (D-19: −45%) | **PASS** | plan-001 record $0.4216, jsonl $0.4216 (0.0%). §9.5. |
| **Exit (b)** read-only step cannot modify project files | — (D-22) | **PASS** | dontAsk argv on every read-only call (§9.4). Two write attempts denied, no file written. `find -newer` snapshots and the session logs: every agent write maps to a writer session; the only other changes are Maestro's own run records and plan saves. |
| **Exit (c)** console usable after design-001 | — (D-22: "Loading…") | **PASS** | Pages rendered with the banner, 200 with `warnings`, Restore worked twice (§9.2 8-10). |
| D-13 subagents escape the pin (MAE-217) | PASS | **PASS** | 17/17 console `claude` children carried `CLAUDE_CODE_SUBAGENT_MODEL=claude-haiku-4-5-20251001 CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1 ANTHROPIC_SMALL_FAST_MODEL=claude-haiku-4-5-20251001` and `--model claude-haiku-4-5-20251001`. Both subagents (intake and design writers) ran on Haiku. `"model":"claude-(opus\|sonnet\|fable)` over all 15 session jsonl files: 0 lines. 0 `kimi` children of the console. |
| D-14 plan-001 cannot write (MAE-218) | PASS | **PASS** | `docs/execution-plan-2026-12-02.md` written by the handoff writer, and Mark complete was offered without Force. |
| D-15 cancelled run hides spend (MAE-219) | PASS | **PASS** (tokens); cost null by design | `cancelled`, `usage_partial: true`, tokens 25 / 5, `(interrupted)` row, `models_seen`. Cost stays null when no call finished, as MAE-219 specifies. The $0.0434 spent is flagged, not shown. |
| D-16 runtime-only pin (MAE-220) | PASS | Not re-run | No dry-run probes this round. The Runs list still has the Runtime column. |
| D-17 planner is a full agent turn | — | **PARTLY FIXED**, see D-24 | The planner now runs read-only (`dontAsk`, `--max-turns 1`) and spawns no subagent. It still loads the operator's `~/.claude` and answers with a tool call, so it fails. |
| D-18 chain keeps the critic's session | — | Still present (Low) | The Ask's chain ended in `code-critic` session `48395a48`, which plan-001's `research` resumed. design-001's critic session `6698d06c` was resumed by the later Asks. |
| **D-19** handoff drops the analysis spend (MAE-225) | FAIL | **PASS** | plan-001: two rows, `research` with `handoff: true` ($0.1902) and `javascript-engineer` ($0.2315); the record is their sum. The handoff trigger did not fire on the tiny Asks (no write verb, no path). The ".md in a question" case was not re-run on a non-chained Ask. |
| **D-20** resumed call reports the cumulative cost (MAE-226) | FAIL | **PASS** | plan-001 `research` resumed `48395a48`: ledger baseline $0.03241, after $0.22258, so the record is $0.19017, equal to the jsonl $0.1902. The second "OK" Ask: $0.0099271 against a session total of $0.33. A missing baseline gives `cost: null` and the notice, never the total. The ledger has 12-13 entries. Gap: the console's terminal line still prints the cumulative (D-28). |
| **D-21** chain on ignored after the first run (MAE-227) | FAIL | **PASS** | The Ask and design-001 (both after a run) chained fresh with "Conversation so far: …" and `chained: true`. Run detail reads "Chain steps" for chained runs and "Calls" for plan-001. A "chain skipped" notice was not observed: no chain-on turn resumed. Still present: the planner row is listed last (index 4) although it runs first. |
| **D-22** read-only Bash writes; console locks on a bad plan (MAE-228) | FAIL | **PASS** | (b) and (c) above. Residual: a writer agent can still corrupt the plan (D-25); the console now survives it. |
| **D-23** deep-review personas unrestricted (MAE-229) | FAIL | **Not observed** | No deep-review persona ran: design-001 chained and its review was the `code-critic` step. The code-critic steps ran read-only (`dontAsk`, deny list) with `models_seen` filled. |
| MAE-224 claude-sdk model ids | — | Not exercised | `claude-cli` only. |
| D-1, D-2, D-3, D-5, D-6, D-7 | PASS | **PASS** | Pin held on every step. intake-001 wrote its synthesis. No restart was needed. 10% / 20% after Mark complete, no `epics.md` or `dashboard.html`. Mark complete disabled before the synthesis (D-6, newly verified). Chained runs show per-step cost. |

Still present, out of e1.2 scope: F-1 (`repo.clarify` on intake-001 and plan-001), D-8 ("Nothing leaves this machine."), F-4 (Cost tier "—"), D-9 (agent picks: `visual-basic-engineer` for the intake synthesis and the design contract, `php-engineer` and `javascript-engineer` for free-form Asks).

**Extra check on (b).** The read-only allowlist includes `Bash(find:*)`, and the deny list has no rule for `find -fprint`, `-exec` or `-delete`. A direct Haiku call with the exact read-only flags (outside the console, $0.12 over three tries) asked for `find . -maxdepth 1 -name "*.txt" -fprint index.txt`. Claude Code denied it (`permission_denials` has the call) and no file was written, so Claude Code's own check on `find` covers this. The first two tries were inconclusive: the model declined, then the operator's global PM persona "delegated" instead of running the command.

### 9.4 Evidence

Run records from `.open-maestro/runs/`, re-serialized with `prompt` and `result_excerpt` trimmed.

intake-001, `01M8TFT6KJNHCXZKN04C15HHVR.yaml` (chained, planner failed):

```yaml
id: 01M8TFT6KJNHCXZKN04C15HHVR
surface: ui
dry_run: false
status: completed
started: '2026-12-02T04:22:12.339882Z'
ended: '2026-12-02T04:25:11.096583Z'
prompt: Read the PRD/RFP in the requirements/ folder and any linked documents. …(trimmed)
prompt_id: intake-001
epic_id: default
milestone_id: intake-discovery
agent: code-critic
runtime: claude-cli
model: claude-haiku
session_id: 5c9a9754-b771-40e9-b556-a42452286813
tokens:
  input: 112
  output: 6557
cost: 0.46607345
critic_verdict: null
permission_denials:
- tool: Bash
  input_summary: command=mkdir -p docs/intake
artifact_warning: null
awaiting: 0
error: null
result_excerpt: '# Chain result (3 step(s))  ## Research (research) Runtime: claude-cli | Model:  …(trimmed)'
steps:
- index: 1
  agent: research
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 74
    output: 3240
  cost: 0.11704930000000001
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
- index: 2
  agent: visual-basic-engineer
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 566
  cost: 0.22676625
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
- index: 3
  agent: code-critic
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 18
    output: 2326
  cost: 0.0806589
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
- index: 4
  agent: planner
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 425
  cost: 0.041599
  verdict: null
  is_error: true
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
chained: true
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
models_seen:
- claude-haiku-4-5-20251001
subagent_models: null
```

plan-001, `01M8TG5Y6ZP9SKSAHY22FAHZCY.yaml` (the handoff run, chain off):

```yaml
id: 01M8TG5Y6ZP9SKSAHY22FAHZCY
surface: ui
dry_run: false
status: completed
started: '2026-12-02T04:28:36.960721Z'
ended: '2026-12-02T04:32:08.501038Z'
prompt: First, re-verify the intake synthesis's load-bearing claims (reuse ass …(trimmed)
prompt_id: plan-001
epic_id: default
milestone_id: execution-planning
agent: javascript-engineer
runtime: claude-cli
model: claude-haiku
session_id: 0b76dce6-1fb7-4870-9224-e5b5263be60c
tokens:
  input: 148
  output: 21430
cost: 0.42164180000000007
critic_verdict: null
permission_denials:
- tool: Bash
  input_summary: command=ls -la /private/tmp/claude-501/-Users-jj-dev-open-maestro/44343988-79df-4989-b633-48d4656b59b2/scrat
- tool: Bash
  input_summary: command=cat > /private/tmp/claude-501/-Users-jj-dev-open-maestro/44343988-79df-4989-b633-48d4656b59b2/scratc
artifact_warning: null
awaiting: 0
error: null
result_excerpt: '## ✅ Execution Plan Complete  **Document created:** `docs/execution-plan-2026-12 …(trimmed)'
steps:
- index: 1
  agent: research
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 130
    output: 11179
  cost: 0.19017160000000002
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: true
- index: 2
  agent: javascript-engineer
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 18
    output: 10251
  cost: 0.23147020000000001
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
chained: false
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
models_seen:
- claude-haiku-4-5-20251001
subagent_models: null
```

Its call events (`.ndjson`), trimmed:

```
04:28:42.377 runtime.started agent_id=research model=claude-haiku session_id=48395a48-c9bb-4ffb-b39f-6e446c04141e resume=true
04:30:36.314 runtime.permission_denied tool_name=Bash input_summary="command=ls -la /private/tmp/…/scratchpad/uat4/"
04:30:36.314 runtime.permission_denied tool_name=Bash input_summary="command=cat > /private/tmp/…/acme-uat/docs/execution-plan-2026-12-02.md << 'EOF' …"
04:30:36.481 runtime.completed agent_id=research session_id=48395a48-… input_tokens=130 output_tokens=11179 cost=0.19017160000000002
04:30:36.561 runtime.started agent_id=javascript-engineer model=claude-haiku resume=false
04:32:08.415 runtime.completed agent_id=javascript-engineer session_id=0b76dce6-… input_tokens=18 output_tokens=10251 cost=0.23147020000000001
```

The `ls -la` denial is for the scratchpad directory above the project (outside the working directory), which Claude Code refuses in `dontAsk` mode. `ls -la` on the project itself was allowed in the same call.

The read-only `research` call's flags (process listing, PID 62284; the 19 vetted `mcp__mcp-vector-search__*` tools are elided, no MCP wildcard):

```
--model claude-haiku-4-5-20251001 --resume 48395a48-c9bb-4ffb-b39f-6e446c04141e --permission-mode dontAsk
--allowedTools Grep,Read,Bash(git log:*),Bash(git diff:*),Bash(git show:*),Bash(git status:*),Bash(git blame:*),
  Bash(ls:*),Bash(find:*),Bash(grep:*),Bash(rg:*),Bash(cat:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(tree:*),Bash(file:*),mcp__mcp-vector-search__…
--disallowedTools Agent,Bash(git *--output*),Bash(node*:*),Bash(python*:*),Bash(sed -i*),Bash(tee*),Bash(tree * -o *),Bash(tree -o *),Edit,MultiEdit,NotebookEdit,Task,Write
```

Flags per console call (all 17 had the three pin variables):

```
04:22:17 planner (intake)            dontAsk, --max-turns 1, read-only allow/deny lists
04:22:24 research (intake step 1)    dontAsk, read-only allow/deny lists
04:23:03 visual-basic-engineer       --allowedTools Read,Edit,Write,Bash,Grep,mcp__mcp-vector-search__*
04:24:42 code-critic (intake step 3) dontAsk, read-only allow/deny lists
04:26:35-04:26:59 Ask: planner, research, visual-basic-engineer, code-critic (same pattern)
04:28:42 research (plan-001)         --resume 48395a48-…, dontAsk, read-only lists (above)
04:30:36 javascript-engineer         --allowedTools Bash,Edit,Grep,Read,Write,mcp__…
04:32:59-04:37:32 design-001: planner, research, visual-basic-engineer, code-critic (same pattern)
04:41:28, 04:42:33, 04:42:47 Asks    --resume 6698d06c-… (writer agents, no dontAsk)
```

How the read-only steps tried to write (from their Claude session logs):

```
04:22:52 00ebf4c7 (intake research)   Bash mkdir -p docs/intake                                  → denied
04:30:27 48395a48 (plan-001 research) Bash cat > …/acme-uat/docs/execution-plan-2026-12-02.md << 'EOF'  → denied
```

Every file write in the round, by session (Write/Edit tool calls):

```
04:24:25 agent-ad951c0c (intake writer's subagent) Write docs/intake/synthesis-2026-12-02.md, then Bash git add … && git commit
04:31:52 0b76dce6 (plan-001 writer)                Write docs/execution-plan-2026-12-02.md
04:36:23-04:36:45 agent-af92bbdb (design writer's subagent) Write docs/blueprint-design-and-data-contract.md, docs/design-decisions.md, docs/decision-register-v1.0.csv
04:36:54 agent-af92bbdb                            Edit .open-maestro/milestones.yaml   (D-25)
```

design-001, `01M8TGDY6CRX3BHSN8JXW0NC71.yaml` (chained, planner failed):

```yaml
id: 01M8TGDY6CRX3BHSN8JXW0NC71
surface: ui
dry_run: false
status: completed
started: '2026-12-02T04:32:59.085967Z'
ended: '2026-12-02T04:39:24.023560Z'
prompt: Draft the data and API contract for the Default Track epic. Label the  …(trimmed)
prompt_id: design-001
epic_id: default
milestone_id: design-blueprint
agent: code-critic
runtime: claude-cli
model: claude-haiku
session_id: 6698d06c-a566-4aaf-950e-0193c9b557a0
tokens:
  input: 352
  output: 18794
cost: 0.8214100499999999
critic_verdict: APPROVE
permission_denials: []
artifact_warning: null
awaiting: 0
error: null
result_excerpt: '# Chain result (3 step(s))  ## Research (research) Runtime: claude-cli | Model:  …(trimmed)'
steps:
- index: 1
  agent: research
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 90
    output: 4013
  cost: 0.12623689999999999
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
- index: 2
  agent: visual-basic-engineer
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 1401
  cost: 0.33897154999999995
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
- index: 3
  agent: code-critic
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 242
    output: 10995
  cost: 0.31493419999999994
  verdict: APPROVE
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
- index: 4
  agent: planner
  runtime: claude-cli
  model: claude-haiku
  tokens:
    input: 10
    output: 2385
  cost: 0.041267399999999996
  verdict: null
  is_error: true
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
chained: true
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: false
notices: []
models_seen:
- claude-haiku-4-5-20251001
subagent_models: null
```

The plan as the design writer's subagent left it (first of seven blockers; none has `description` or `epic_id`):

```yaml
    blockers:
    - id: DT-1
      title: Confirm tech stack (language/framework/ORM)
      status: OPEN
      date_opened: '2026-12-02'
      unblock_criteria: Provide tech stack doc or Ledgerly app repo
```

`GET /api/milestones` after design-001 (status 200; body trimmed to the warning and the first three statuses):

```
200
"warnings": ["plan_unreadable: 14 validation errors for MilestonePlan\nepics.0.milestones.2.blockers.0.description\n  Field required [type=missing, input_value={'id': 'DT-1', 'title': '...c or Ledgerly app repo'}, input_type=dict] …"]
intake-discovery completed · execution-planning completed · design-blueprint not_started
```

`ls -la .open-maestro/` after design-001, then after both restores:

```
-rw-------   1 jj  wheel  7668 Dec  2 14:36 milestones.yaml
-rw-------   1 jj  wheel  5795 Dec  2 14:32 milestones.yaml.bak
-rw-r--r--   1 jj  wheel   627 Dec  2 14:39 prompt_history.yaml
drwxr-xr-x  14 jj  wheel   448 Dec  2 14:39 runs
drwxr-xr-x   6 jj  wheel   192 Dec  2 14:39 sessions

-rw-------   1 jj  wheel  5795 Dec  2 14:41 milestones.yaml
-rw-------   1 jj  wheel  5795 Dec  2 14:32 milestones.yaml.bak
-rw-r--r--   1 jj  wheel  7668 Dec  2 14:40 milestones.yaml.unreadable-20261202T144048309584
-rw-r--r--   1 jj  wheel  5801 Dec  2 14:41 milestones.yaml.unreadable-20261202T144114623972
```

After design-001, `yaml.safe_load` on `milestones.yaml` succeeds: the agent's file is valid YAML that fails the schema. The `.bak` (14:32:48) is the plan saved by Mark complete on Execution Planning. The agent's direct edit did not update it. After the restores, the plan parses again.

`GET /api/milestones` after the deliberate corruption:

```
200
"warnings": ["plan_unreadable: while parsing a block mapping\n  in \"<unicode string>\", line 1, column 1:\n    project_id: acme-uat\n    ^\nexpected <block end>, but found ':'\n  in \"<unicode string>\", line 243, column 1:\n    : : :\n    ^"]
PATCH /api/milestones/default/design-blueprint → 409 {"error":"plan_unreadable", …}
POST /api/milestones/restore → 200; GET /api/milestones → 200, "warnings": []
```

Cancelled Ask (D-15 probe, cancelled at 15.0 s), `01M8TGXFQAH3H29RJFGWJ3A3VM.yaml`:

```yaml
id: 01M8TGXFQAH3H29RJFGWJ3A3VM
surface: ui
dry_run: false
status: cancelled
started: '2026-12-02T04:41:28.555373Z'
ended: '2026-12-02T04:41:43.607517Z'
prompt: List the files in the docs folder of this project, then summarise each …(trimmed)
prompt_id: null
epic_id: null
milestone_id: null
agent: null
runtime: claude-cli
model: claude-haiku
session_id: null
tokens:
  input: 25
  output: 5
cost: null
critic_verdict: null
permission_denials: []
artifact_warning: null
awaiting: 0
error: null
result_excerpt: null
steps:
- index: 1
  agent: php-engineer (interrupted)
  runtime: claude-cli
  model: claude-haiku-4-5-20251001
  tokens:
    input: 25
    output: 5
  cost: null
  verdict: null
  is_error: false
  models_seen:
  - claude-haiku-4-5-20251001
  handoff: false
chained: false
runtime_mismatch: false
mixed_runtimes: false
model_swapped: false
usage_partial: true
notices: []
models_seen:
- claude-haiku-4-5-20251001
subagent_models: null
```

Resumed Asks, the usage fields:

```yaml
# 01M8TGZEZJ2FS39X8ECS89C4MA (baseline dropped by the cancel)
tokens: {input: 9, output: 101}
cost: null
usage_partial: true
notices:
- cost baseline unknown for resumed session 6698d06c-a566-4aaf-950e-0193c9b557a0; its cost is not counted
# 01M8TGZW0XV56PEC7WMVQG824S (baseline known)
tokens: {input: 9, output: 47}
cost: 0.009927100000000022
usage_partial: false
notices: []
```

Session-cost ledger (`~/.open-maestro/claude-session-costs.json`), the entry plan-001 resumed:

```
before plan-001: "48395a48-…": {"cost": 0.0324101, …}       (the Ask's code-critic step)
after plan-001:  "48395a48-…": {"cost": 0.22258170000000002, "model_usage": {"claude-haiku-4-5-20251001": {"cost": 0.22258170000000002, "input": 148, "output": 11490}}, …}
```

Registry: `~/.open-maestro/projects.yaml` gained one row, `id: acme-uat-578f4090`, `path: …/scratchpad/uat4/acme-uat`. `maestro --discover-milestones` added it before the console started. It now points at a deleted path, as does round 3's `acme-uat-2e29bd20` (MAE-215, open). `~/.open-maestro/ui-servers.yaml` has no entry for port 63267.

### 9.5 Spend

Source: every assistant message in `~/.claude/projects/-private-tmp-…-scratchpad-uat4-acme-uat/*.jsonl` and `*/subagents/*.jsonl` (13 session files, 2 subagent files, 106 messages), priced with `cost_fixed.py` (last line per `(message id, requestId)`, the §8.5 prices). Each message is assigned to the run whose `started`-`ended` window holds its timestamp. No message fell outside a run.

By model:

| Model | Spend | Share |
|---|---|---|
| Claude Haiku 4.5 (`claude-haiku-4-5-20251001`), console runs | **$1.9117** | 94% |
| Claude Haiku 4.5, the `find` permission probe (§9.3, outside the console) | $0.1176 | 6% |
| Claude Sonnet / Opus / Fable | $0 (0 messages) | 0% |
| Kimi | $0 (no `kimi` child of the console, every `runtime.started` reads `claude-cli`) | 0% |
| **Total** | **$2.0293** | |

Record against session logs, per run:

| Run | Kind | Duration | Maestro record | Session logs | Gap |
|---|---|---|---|---|---|
| intake-001 `01M8TFT6` | chained: failed planner + 3 steps, 1 subagent | 2m 59s | **$0.4661** | $0.4661 | 0.0% |
| Ask `01M8TG27` | chained fresh, with transcript | 35 s | **$0.1393** | $0.1393 | 0.0% |
| **plan-001 `01M8TG5Y`** | **handoff: research (resumed) + writer** | 3m 32s | **$0.4216** | **$0.4216** | **0.0%** (research $0.1902 = $0.1902; writer $0.2315 = $0.2315) |
| design-001 `01M8TGDY` | chained: failed planner + 3 steps, 1 subagent | 6m 25s | **$0.8214** | $0.8214 | 0.0% |
| Ask, cancelled at 15 s `01M8TGXF` | resumed, cancelled | 15 s | n/a (tokens ≥ 25 / 5, `usage_partial`) | $0.0434 | −$0.0434 (by design, flagged) |
| Ask "OK" `01M8TGZE` | resumed, baseline unknown | 7 s | n/a (notice, `usage_partial`) | $0.0099 | −$0.0099 (by design, flagged) |
| Ask "OK" `01M8TGZW` | resumed, baseline known | 6 s | **$0.0099** | $0.0099 | 0.0% |
| **Total** | | | **$1.8584** | **$1.9117** | 2.8%, all on flagged rows |

The spend cap was $5, with an abort at about $4. The peak cumulative spend was $2.03.

### 9.6 New defects (for the PM; the story CSV is not edited)

| ID | Severity | Defect | Repro | Proposed story |
|---|---|---|---|---|
| D-24 | Medium | **The chain planner failed on every chain this round (3 of 3), and the fallback is silent.** The planner now runs read-only with `--max-turns 1`, but it still loads the operator's `~/.claude` (here a PM persona). It answered with a tool call (`ToolSearch select:TaskCreate`), hit the turn cap and returned `is_error: true`. `chain.py` logs "LLM chain planning returned error" and falls back to the predefined research → engineer → critic template, which chose `visual-basic-engineer` for the intake synthesis and the design contract. The record has no notice. The planner row reads "error", listed fourth although it ran first. Spend is counted correctly. Round 3's planner succeeded with the same `~/.claude`, so this is not deterministic. | Launch intake-001 with Chain on, with a `~/.claude/CLAUDE.md` that tells the model to delegate. The `.ndjson` shows `runtime.completed agent_id=planner is_error=true`, then `chain.step_started total=3 agent_id=research`. | "The chain planner runs with no tools and without operator config (`--tools ""` or every tool disallowed, `--setting-sources` limited), so it cannot fail on a tool call. When it fails anyway, the run records the notice 'chain planner failed; using the default template', and the planner row is listed first." D-17 / MAE-201 follow-up. |
| D-25 | Medium | **A writer agent can still edit `.open-maestro/milestones.yaml` directly.** MAE-228 (b) protects `MilestoneStore.save`, but design-001's writer subagent used the `Edit` tool on the file. It added seven blockers with no `description` or `epic_id`, so the plan was unreadable from then on. The console survived (banner, 200 with `warnings`, Restore). But the operator must click Restore before any edit or milestone advance, and that discards the agent's blockers and artifact flags. The `.bak` was not refreshed, because the store was bypassed. The same pattern as D-22, now from a writer instead of a read-only step. | Complete Intake and Planning. Launch design-001 with Chain on. Session log: `Edit .open-maestro/milestones.yaml`; `GET /api/milestones` → `warnings: ["plan_unreadable: 14 validation errors …"]`. | "Every agent call denies `Write`/`Edit` (and Bash redirection) under `.open-maestro/**`, the console's state belongs to Maestro. Agents propose blockers through a tool or the run result, which `MilestoneStore` validates." Optionally, after a turn, validate the plan and name the call that broke it. |
| D-26 | Low | **A writer subagent committed to the client repo without being asked.** intake-001's writer subagent ran `git add docs/intake/synthesis-2026-12-02.md && git commit -m "docs: add intake synthesis …"`. The project history gained commit `65bc0f5`. Later writers left their files uncommitted. | intake-001 on a git project; `git log` afterwards. | "Playbook steps do not commit unless the prompt asks for it: writer calls deny `Bash(git commit*)` / `Bash(git push*)` by default." |
| D-27 | Low | **The Runs list does not mark partial usage.** The cancelled Ask and the baseline-unknown Ask show "25 / 5" and "9 / 101" with cost "n/a" and no "≥" or reason. Run detail shows "≥ 25 / ≥ 5". Only `RunDetail.tsx` reads `usage_partial`. (§8.2 said the Runs list showed "≥" in round 3; the code never did.) | §9.2 step 13. | "The Runs list marks `usage_partial` rows ('≥' plus a tooltip naming the reason: cancelled, baseline unknown)." |
| D-28 | Low | **The console's terminal line still prints the session's cumulative cost on resume.** `[claude] done: 1 turn(s), $0.33` for a resumed Ask whose record (correctly) says $0.0099. plan-001's research call printed $0.22 for a $0.19 call. Records and Run detail are right. Only the operator's terminal is wrong. | Any resumed call; compare `console.log` with the run record. | "The claude-cli 'done' line prints the per-call delta (the figure the record uses), or labels the figure as the session total." MAE-226 follow-up. |

### 9.7 Recommendation

e1.2 meets its exit criterion. MAE-225, MAE-226, MAE-227 and MAE-228 are verified on a paid runtime. MAE-229 and MAE-224 were not exercised (no deep-review persona ran; `claude-sdk` was not used). Slice e1.2 can close, and B1.0 can start.

Before the next paid UAT, fix D-25: it is the D-22 failure mode reached through a writer, and only MAE-228's fallback kept the console usable. D-24 degrades every chained run (wrong specialists, silently) and should land with or before B1.4's chain work. D-26..D-28 can wait for the backlog.
