# Live demo: 10-minute rehearsal script (operator console)

- **Story:** MAE-238 (demo-prep slice e1.3, build plan `docs/build-plan-e2-gates-review.md` §3.0)
- **Audience:** a client, live, on a paid runtime (claude-cli, Claude Haiku 4.5)
- **Seeded project:** `~/dev/demo/acme-claims` ("Acme Claims Portal", fictional), created by `scripts/seed_demo_project.sh`
- **Rehearsed:** 2026-12-02, once by QA, from `feat/MAE-238-demo-seed-rehearsal` (base `main` at `e1a1b99`, `maestro 4.0.2`). See the [rehearsal log](#rehearsal-log-2026-12-02).
- **Rehearsal verdict:** **FAIL** as a repeatable client demo on the rehearsal machine. design-001 was reached and completed on Haiku with every §4-§9 cosmetic fix visible and correct. But the first live attempt's writer refused to write (D-31), and Design Blueprint cannot be marked complete live after design-001 (D-32). The script below works around both and says what to do on stage.

## 1. Shape of the 10 minutes

The seeded project sits at **Design Blueprint: in progress** (27% on the Dashboard; Intake and Execution Planning complete). The live run is `design-001` ("Draft data and API contract"). In rehearsal it took **2 min 32 s and 8 min 43 s**. When the deep-review personas run, they add about 6 minutes. A fixed "3 minutes scripted, then 6 minutes live" order would overrun, so **launch the live run first and give the scripted walkthrough while it works**:

| Clock | Part | What happens |
|---|---|---|
| 0:00-1:00 | **B, first half** (live) | Live console: Projects → Dashboard → Milestones → Launch `design-001` |
| 1:00-4:00 | **A** (scripted) | Second tab: `maestro --ui --demo`, steps 1-7 and 10; steps 8-9 narrated as Phase 2 |
| 4:00-9:00 | **B, second half** (live) | Back to the live tab: live log, Inbox, Run detail, Runs, milestone artifact check |
| 9:00-10:00 | **C** | What's next: e2 gates and review, client portal |

If design-001 finishes early (about 2.5 minutes when no personas run), the second half of Part B simply starts on a completed run.

## 2. Pre-flight checklist (T-30 minutes)

Run these in a terminal **before** the audience joins.

| # | Check | Command / how | Pass |
|---|---|---|---|
| 1 | Console version | `maestro --version` | ≥ 4.1.0 (the e1.3 release). A build of `main` at or after `e1a1b99` reports `4.0.2` and has the same behaviour; that is what was rehearsed. |
| 2 | SPA built (source checkout only) | `cd ui && npm ci && npm run build` | `/` shows the console, not the fallback page |
| 3 | Claude Code logged in, or `ANTHROPIC_API_KEY` set | `claude --version`; `claude -p hi` answers | A reply, no login prompt |
| 4 | **No delegation output style** (D-31) | `grep outputStyle ~/.claude/settings.json` | Absent or `default`. A style such as `claude_mpm` ("you are forbidden from doing work directly; delegate") reaches Maestro's writer calls, and Haiku may then refuse to save the document. Switch it with `/output-style default` in Claude Code before the demo, and switch it back afterwards. |
| 5 | Kimi present? | `which kimi` | Absent, **or** understood: the console is started with `--runtime claude-cli --model claude-haiku`, and the confirm sheet must read "claude-cli enforced for every step: claude-cli/claude-haiku" (MAE-191). The model drop-down still *lists* Kimi, Opus and Fable; do not pick one on stage. |
| 6 | Seeded project registered | `grep acme-claims ~/.open-maestro/projects.yaml` | One row with `path: …/dev/demo/acme-claims` |
| 7 | Seeded state | `ls ~/dev/demo/acme-claims/docs ~/dev/demo/acme-claims/docs/intake` | `execution-plan-*.md` and `intake/synthesis-*.md`, **no** `blueprint-*.md` (a rehearsal leftover means re-seed, §6) |
| 8 | No stale consoles | `cat ~/.open-maestro/ui-servers.yaml` | `servers: []` (or only consoles you know about). A stale row shows a "live" badge on the wrong project in Projects. |
| 9 | Browser | Chrome, window ≥ 1280 px wide, zoom 100%, notifications off | At 1280 px the Run detail Calls table scrolls sideways for the cost column (D-34): widen to about 1440 px if possible |
| 10 | Budget | Expect **$0.30-$0.75** for the live run (§5) | The Dashboard Usage card starts at the seed's spend (**$0.56** after the final re-seed; $0.89 after the first) |

Start the two consoles (two terminals, left running):

```bash
# Live console (Part B): pinned to Haiku, as in UAT playbook §2
cd ~/dev/demo/acme-claims
maestro --ui --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync

# Scripted console (Part A): no model calls, no tokens
maestro --ui --demo
```

Each prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` and opens a tab. The token works once; keep both tabs open and do not reload them from the address bar of a new window. Put the live tab first and the demo tab second.

## 3. The script

### Part B, first half: live (0:00-1:00)

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| B1 | 0:00 | Live tab → **Projects**. Point at the `acme-claims` row (Design Blueprint, 27%, "live" badge), click **Open**. | "Every engagement Maestro runs is on this list. This one is real: a fictional client brief, but intake and the execution plan were produced by Claude on this laptop earlier today." | Open opens a tab on the same console; close it and carry on in the first tab. |
| B2 | 0:10 | **Dashboard**. Point at the trust line under the project name, **27%**, Current: Design Blueprint, and the **Usage** card (Runs 2, Cost about **$0.56-$0.89**). | Read the trust line aloud: "*Prompts and files you select are sent to Anthropic under your own credentials.*" It is honest about where data goes. "Cost is real money, from the provider's own token counts: under a dollar so far." | If Usage reads "No run records yet", this is not the seeded project: check the header name. |
| B3 | 0:20 | **Milestones**. Show Intake and Execution Planning **completed**, and Design Blueprint **in progress** with its artifact check "3 required artifacts missing: docs/blueprint\*.md, docs/\*spec\*.md, docs/\*contract\*.md". | "Each milestone knows which documents prove it is done. Nothing is marked complete on someone's say-so." | |
| B4 | 0:30 | **Launch** → **Select design-001**. On the confirm sheet, point at **Runtime: "claude-cli enforced for every step: claude-cli/claude-haiku"**, then **untick Chain** ("off: one agent, one runtime"). Click **Launch**. | "This is the approval step: which agent, which model, which permissions, before anything is written. The pin is enforced on every sub-step, so no surprise model swaps." On Chain: "Today I run it as one analyst handing off to one writer, which is the path we have rehearsed." | Do **not** leave Chain on: in rehearsal the chain planner gave the write to a read-only analyst and nothing was saved (D-29). |
| B5 | 0:45 | Run detail opens: "Running design-001", the live log starts. Say you'll come back, switch to the demo tab. | "It's reading the brief, the intake synthesis and the execution plan now. While it works, let me show you the whole flow end to end on a scripted project." | A "Which repository should I analyze?" card should **not** appear for design-001 (its prompt names the epic, so the console skips the question). If one does, pick **Current directory** and Submit: "it double-checks where the code lives". |

### Part A: scripted walkthrough (1:00-4:00)

The demo tab carries the banner "Scripted runtime · no tokens used". Say so: it replays a recorded run at speed.

| # | Time | Do | Say |
|---|---|---|---|
| A1 | 1:00 | **Projects** → Acme row (Design Blueprint, 26%) → **Open** | "Same product, a project that is further along." |
| A2 | 1:15 | **Dashboard**: 26%, Current / Next, 1 active blocker on Build Planning, Inbox 0 | "One screen tells the client where we are and what is blocked." |
| A3 | 1:35 | **Milestones**: 8 columns, two complete, Design Blueprint current, the "staging DB access" blocker | "Blockers sit on the milestone they hold up, with an owner." |
| A4 | 1:55 | **Launch** → design-001: inputs remembered from last time, confirm sheet, **Launch** | "Inputs are remembered per project, so a re-run is one click." |
| A5 | 2:10 | Run detail streams; the critic returns **WARN** | "A second agent reviews the work before it's accepted. WARN means 'usable, with notes'." |
| A6 | 2:35 | Inbox badge lights: **2 pending** | "When the agent needs a decision, it asks, and the question waits here instead of blocking a chat window." |
| A7 | 2:50 | **Inbox**: **Rule** question 1 ("REST with OpenAPI 3.1; GraphQL is out of scope for v1."), **Defer** question 2, **Send as next turn** | "Decisions are recorded, and the follow-up continues the same session." |
| A8-A9 | 3:20 | *Narrate only:* Phase 2 sidebar items **Gates & Review** and the artifact diff | "Next phase: every critic verdict becomes a gate you acknowledge or override, persona reviews are listed, and you can see exactly which lines of each document changed." |
| A10 | 3:35 | **Milestones** → Design Blueprint → **Mark complete** → Dashboard **35%** | "When the evidence is there, completion is one click, and the client view moves." |

### Part B, second half: live (4:00-9:00)

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| B6 | 4:00 | Back to the live tab. If still running, scroll the **live log** (tool calls, the hand-off from `research` to the writer). | "The analyst can't write files; that's enforced. When it's ready it hands off to a writer agent." | Still running at 6:00 is normal when the review personas run: "it is now having two reviewer personas read its own draft". |
| B7 | any | If the **Inbox** badge lights, open the card, answer it (pick the default unless it is obviously wrong), **Submit**. | "Same Inbox as before, but this question is real." | None appeared in either rehearsal run. |
| B8 | on completion | **Run detail**: status **completed**, Cost, Duration, **Calls** table (research (handoff), the writer, and possibly `review.blind-reader` / `review.fidelity`), **Models seen: claude-haiku-4-5-20251001**, Permission denials. Scroll the **Result**. | "Every call, which model it actually used, and what it cost: 71 cents in rehearsal. Models seen is read from the provider, not from our settings." | If a row shows **≥** before tokens or cost, the figure is a lower bound (a cancelled or resumed call): "we never show a guessed number". |
| B9 | +0:30 | **Runs**: the new design-001 row above intake-001 and plan-001, all `claude-cli / claude-haiku` | "The whole engagement's spend, run by run." | |
| B10 | +0:50 | **Milestones** → Design Blueprint. The artifact check now shows **docs/blueprint\*.md ✓** and **docs/\*contract\*.md ✓**, one missing: **docs/\*spec\*.md**. **Mark complete** stays locked. | "Two of the three documents this milestone needs now exist, and the check found them on its own. The UX spec comes from the next prompt, design-003, and then the review gate. Mark complete unlocks only when all of them exist. That's the point: the dashboard can't be talked into 100%." Point back to Part A step 10 for the click itself. | **Do not** promise the Dashboard % will move here: it stays at 27% (D-32). If the Result says the agent "cannot write files" / "PM mode" and no document was created: "the writer declined to save, so the milestone check stays red. It doesn't pretend." Then re-launch design-001 once with Chain off (budget about $0.70), or move to Part C. |

### Part C: what's next (9:00-10:00)

- **Phase 2 (e2, Gates & Review):** critic gates you acknowledge or override, an optional blocking critic that pauses a chain for approval, persona reviews and the gate ledger in the console, and a per-milestone artifact diff (steps 8-9).
- **Later:** a client portal on the same milestone data (read-only progress, decisions, documents), and the hosted dashboard.
- Close: "What you saw live cost under a dollar and ran on your own credentials."

## 4. Things a presenter should know

| Situation | What it looks like | What to say or do |
|---|---|---|
| **Writer declines to write** (D-31) | design-001 completes in about 2.5 min; Result: "I'm operating in **PM mode** and cannot write files directly…"; artifact check unchanged | Cause: the laptop's Claude Code output style (pre-flight item 4). On stage: "the writer declined; the milestone check stays red, it doesn't pretend". Re-launch once (Chain off), or continue. |
| **Chain on** | Confirm sheet "Chain on: may plan several agent steps" | Untick it. With Chain on, the planner can give the write to the read-only `research` agent: the run completes with nothing written and no warning (D-29). |
| **Planner notice** | "chain planner failed: …; using default sequence" in the record's notices | Only with Chain on. "If planning fails, it says so and uses a safe default sequence." Not seen in rehearsal (Chain was off). |
| **Repository question** | Card "Which repository should I analyze?" | Not raised for design-001. intake-001 and plan-001 still ask on this docs-only project (D-30). The seed script answers it for you. If you launch those live, pick **Current directory**. |
| **PlanWarning banner** | "…could not be read…" or "…changed outside Maestro…", with **Restore last good plan** / **Keep current plan** | Not seen in rehearsal. If it appears: "the plan file was edited outside the console, and Maestro noticed". Choose **Keep current plan** if you edited it yourself, else **Restore last good plan**. |
| **≥ on a row** | "≥ 25 / ≥ 5", cost "n/a" with a tooltip | Partial usage (cancelled or resumed call). Not seen in rehearsal: no run was cancelled. |
| **Model drop-down** | Lists Fable, Opus, Sonnet, Kimi, Ollama… | Leave it on "console default (claude-cli/claude-haiku)". |
| **"[REDACTED]"** | Would appear inside agent names or headings | Fixed (MAE-209); not seen in rehearsal. |
| **Running over** | design-001 past 9:00 | Go to Part C while it runs. Come back to Run detail for questions at the end. |

## 5. Spend expectations (measured 2026-12-02, Claude Haiku 4.5)

| Item | Run records | Session logs (jsonl) | Duration |
|---|---|---|---|
| Seed: intake-001 (research → writer hand-off) | $0.2991 | $0.2991 | 1 min 56 s |
| Seed: plan-001 (research → writer hand-off) | $0.5894 | $0.5894 | 4 min 34 s |
| **Seed total** (2 runs) | **$0.8885** | **$0.8885** | **about 7.5 min wall clock** |
| Live design-001, attempt 1 (writer declined, no review) | $0.3020 | $0.3020 | 2 min 32 s |
| Live design-001, attempt 2 (wrote the contract + 2 review personas) | $0.7109 | $0.7109 | 8 min 43 s |
| Re-seed after the rehearsal (intake-001 + plan-001) | $0.5633 | $0.5633 | about 7.5 min |

**Expect $0.30-$0.75 for the live segment** and **$0.56-$0.89 per re-seed**. The scripted Part A costs nothing.

## 6. Reset procedure (before every demo)

The live run writes `docs/blueprint-*.md` and records; the demo wants it at "Design Blueprint: in progress" with no blueprint. Re-seed:

```bash
# Stop the live console first (Ctrl+C in its terminal), then:
rm -rf ~/dev/demo/acme-claims
MAESTRO="$(command -v maestro)" scripts/seed_demo_project.sh ~/dev/demo/acme-claims
```

About 7-8 minutes and **$0.56-$0.89** (§5). The script refuses a non-empty directory, answers the intake repository question itself, prints the spend and the launch command, and fails (exit 6) if any run left the claude-cli/claude-haiku pin or saw a non-Haiku model. The `projects.yaml` row is keyed by path, so re-seeding reuses it. Do not seed into a client repository.

## 7. Rehearsal log (2026-12-02)

Recorded verbatim by QA (MAE-238 AC). Times are local (UTC+10).

### 7.1 Setup

| Item | Value |
|---|---|
| Build | Worktree on `feat/MAE-238-demo-seed-rehearsal` (base `e1a1b99`), `uv sync --all-extras`, `cd ui && npm ci && npm run build`. `maestro 4.0.2`. |
| Machine | macOS (Darwin 25.5.0), Claude Code CLI 2.1.292 logged in on the real `HOME`. `~/.claude/settings.json` has `"outputStyle": "claude_mpm"` (a delegate-everything PM persona). Kimi CLI installed and logged in (`/Users/jj/.kimi-code/bin/kimi`). |
| Console | `maestro --ui --no-browser --ui-port 0 --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync`, started in `~/dev/demo/acme-claims` |
| Browser | Headless Playwright Chromium at 1280×900, one script driving Part B steps in order with timers. Screenshots in the session scratchpad `mae238/rehearsal*/shots/` (not committed). |
| Spend source | `run records` (`GET /api/runs`) and every assistant message in `~/.claude/projects/-Users-jj-dev-demo-acme-claims/*.jsonl` priced with `cost_fixed.py` (last line per `(message id, requestId)`, playbook §8.5) |

### 7.2 Seeding

1. **First seed attempt (aborted, $0.1681).** With Chain at the console default (on), intake-001's tool-less planner (MAE-233) returned a clean one-step plan: `research` only, with "write to docs/intake/synthesis-2026-12-02.md" in its purpose. `research` is read-only: its `mkdir` and heredoc writes were denied. The run **completed** with no synthesis, no `artifact_warning` and no notice. Mark complete then refused with 409 `artifact_check_failed`. → **D-29**. The seed script now launches both prompts with Chain off.
2. **Second seed (kept): `seed: done. runs 2 total 0.8885`.** intake-001: `research` (handoff) $0.1416 → `version-control` writer $0.1575, 1 min 56 s. plan-001: `research` (handoff) $0.2637 → `javascript-engineer` $0.3258, 4 min 34 s. Both asked "Which repository should I analyze?", answered by the script (D-30). Git history: only the seed's own commit (MAE-235 held). Registered in `projects.yaml` as `acme-claims`. Ends at Intake ✓, Execution Planning ✓, Design Blueprint in progress, Dashboard 27% ("20 of 100 weight done").

### 7.3 Part B, attempt 1 (17:14)

| Step | Automation time | Observation |
|---|---|---|
| B1 Projects | 1.3 s | Row: `acme-claims · live :62393 · Design Blueprint · 27%`. **Open** → popup on the same console. Header: "**Prompts and files you select are sent to Anthropic under your own credentials.**" (MAE-207 ✓) |
| B2 Dashboard | 1.3 s | OVERALL 27%, Current Design Blueprint / Next Build Planning, Usage: Runs 2, Tokens 25,200, **Cost $0.89**. No PlanWarning. |
| B3 Milestones | 0.9 s | Design Blueprint in progress, "3 required artifacts missing". |
| B4 Launch | 0.4 s | design-001: "This prompt takes no inputs." Confirm sheet: Agent `research` from agent_hint; Model "console default (claude-cli/claude-haiku)"; **Runtime "claude-cli enforced for every step: claude-cli/claude-haiku"**; Chain on → unticked ("off: one agent, one runtime"); Permission mode auto; Read-only no; Cost tier "—". |
| B5 Run | **2 min 32 s** | No Inbox question, no repository question. `research` (handoff) $0.1748 → `data-engineer` $0.1273. **completed, $0.30.** |
| B6 Run detail | 3.6 s | Calls: `1 research (handoff) … $0.17`, `2 data-engineer … $0.13`. Models seen `claude-haiku-4-5-20251001`. **Result: "I'm operating in PM mode and cannot write files directly without an explicit override phrase."** No file written. No `artifact_warning`. → **D-31** |
| B7 Milestones | 2.4 s | Still "3 required artifacts missing"; Mark complete disabled ("unlocks when every required artifact exists"); no Force offered. |

### 7.4 Part B, attempt 2 (17:20): the run that counts

| Step | Automation time | Observation |
|---|---|---|
| B1-B4 | 1.2 / 1.3 / 0.9 / 0.4 s | As attempt 1 (Usage now Runs 3, $1.19). |
| B5 Run | **8 min 43 s** | No Inbox question, no repository question, no PlanWarning. `research` (handoff) $0.1159 → `data-engineer` $0.2500 wrote `docs/blueprint-design-and-data-contract.md` (24.6 KB) → deep-review personas `review.blind-reader` $0.1219 and `review.fidelity` $0.2231. **completed, $0.71.** |
| B6 Run detail | 3.7 s | Header row: Tokens in 136, Tokens out 41,801, **Cost $0.71**, Duration 8m 43s. Calls table: four rows, all `claude-cli/claude-haiku`. **Models seen `claude-haiku-4-5-20251001`**. Permission denials none. No "[REDACTED]" anywhere (MAE-209 ✓). No "≥" (no partial usage). No notices. At 1280 px the Calls table's Tokens and Cost columns are clipped (horizontal scroll) (D-34). Result ends "Errored personas - blind-reader: ledger: report has no 'RESULT k=v …' line" (D-33). |
| B6b Runs | 1.1 s | Four rows, all `claude-cli / claude-haiku`: $0.71, $0.30, $0.59, $0.30. No "≥" (none partial; MAE-236 not exercised). |
| B7 Milestones | 2.4 s | **docs/blueprint\*.md ✓, docs/\*contract\*.md ✓, docs/\*spec\*.md ✕**. "Review gate (not passed): … blind-reader: not run on this version (583787b80aa57ca3)". **Mark complete disabled**; no Force offered. → **D-32** |
| B8 Dashboard | 1.3 s | Still **27%** ("20 of 100 weight done"); Usage Runs 4, Cost **$1.90**. No browser console errors in either attempt. |

### 7.5 Spend and pin

| Phase | Run records | jsonl (cumulative → delta) |
|---|---|---|
| Seed attempt 1 (aborted) | $0.1681 | $0.1681 |
| Seed | $0.8885 | $1.0566 → $0.8885 |
| Rehearsal attempt 1 | $0.3020 | $1.3586 → $0.3020 |
| Rehearsal attempt 2 | $0.7109 | $2.0695 → $0.7109 |
| Re-seed (project left ready for the demo) | $0.5633 (intake-001 $0.1552, plan-001 $0.4081) | $2.6328 → $0.5633 |
| **Total** | | **$2.6328** (cap $5; abort line $4; rehearsal $1.0129 of its $2) |

Every record equals its session-log spend. Every assistant message in the project's session logs is `claude-haiku-4-5-20251001`: 0 Opus, Sonnet or Fable messages. No `kimi` process was a child of the console. The `kimi` processes on the machine belonged to other sessions and were running before the console started. The two `--model claude-sonnet-5-5` processes the monitor saw were pytest stub scripts (`pytest-of-jj/…/bin/claude`) from another session's test run, not API calls.

### 7.6 Checks

| Check | Result |
|---|---|
| MAE-207 trust note names the paid runtime | ✓ "Prompts and files you select are sent to Anthropic under your own credentials." on every page |
| MAE-209 no "[REDACTED]" in headings | ✓ none on Dashboard, Milestones, Run detail, Runs |
| MAE-212 no repository question | ✓ for design-001 (skipped because its prompt names the epic, not through the MAE-212 auto-answer, so no notice is recorded). ✕ intake-001 and plan-001 still ask on this docs-only project (D-30) |
| MAE-233 planner notice | Not applicable: Chain off. With Chain on (seed attempt 1) the planner succeeded and produced a plan that could not write (D-29) |
| MAE-236 "≥" on partial rows | Not exercised: no partial row in this rehearsal |
| PlanWarning | ✓ none (MAE-234: no agent touched `.open-maestro/milestones.yaml`) |
| Cost visible | ✓ Dashboard Usage, Run detail, Runs |
| Models seen = Haiku only | ✓ `claude-haiku-4-5-20251001` on every run |
| design-001 completes | ✓ twice; the artifact was written on attempt 2 only |
| Mark Design Blueprint complete, Dashboard % moves | ✕ not possible live after design-001 (D-32); shown in Part A step 10 instead |
| Scripted demo e2e | ✓ `npm run e2e`: 21 passed, 2 skipped (steps 8-9) |

### 7.7 New defects (for the PM; the story CSV is not edited)

| ID | Severity | Defect | Proposed fix |
|---|---|---|---|
| D-29 | High | **A chain can complete with its deliverable unwritten.** The working planner (MAE-233) assigned intake-001's write to read-only `research` (one-step plan). The writes were denied, and the run completed with no artifact, no `artifact_warning` and no notice. | Validate the plan: a step whose purpose writes a file, or the last step of a prompt with required artifacts, must be a writer agent; otherwise append a writer or fall back to the default sequence with a notice. After any turn for a milestone prompt, set `artifact_warning` when the milestone's required globs are still missing. |
| D-30 | Medium | **MAE-212 does not cover Launch on a docs-only project.** `clarify_repo_path` skips the auto-answer when `from_playbook` is true; intake-001 and plan-001 mention "codebase/reuse/repo", the project has no source files, so the console still asks "Which repository should I analyze?". | Apply the auto-answer (with its notice) on `ui`/`headless` playbook turns too, when the root is the only candidate. |
| D-31 | High (demo) | **Writer calls load the operator's Claude Code output style.** `~/.claude/settings.json` `outputStyle: claude_mpm` reached the design-001 writer (`data-engineer`), which replied "I'm operating in PM mode and cannot write files". The run completed with nothing written. The same root cause as D-24, which MAE-233 fixed for the planner only. | Run every Maestro agent call with `--setting-sources project,local` (or an explicit `--settings` with `outputStyle: default`), keeping the operator's credentials; at minimum, warn at console start when a non-default output style is set. |
| D-32 | Medium | **Design Blueprint cannot be completed after design-001.** It requires `docs/blueprint*.md`, `docs/*spec*.md` and `docs/*contract*.md` plus the deep-review gate; design-001 writes only the contract/blueprint doc, and the UI offers no Force when a required artifact is missing. The live demo cannot show "% moves" at this milestone. | Either the live demo runs to design-003 (spec), or the UI offers **Force complete** (with a note) when artifacts are missing, as it does for a failed review gate. |
| D-33 | Low | **blind-reader review not recorded in the gate ledger.** The persona report exists (`.open-maestro/reviews/…/blind-reader.md`) but has no `RESULT k=v` line, so the ledger has only fidelity and quote-context, and the milestone shows "blind-reader: not run on this version". | Make the persona prompt's RESULT line mandatory (retry once without it), or record `errored` in the ledger so the gate reads "errored", not "not run". |
| D-34 | Low | **Run detail Calls table clips Tokens and Cost at 1280 px.** The record pane is half width; the cost column needs a horizontal scroll. | Let the Calls table span the full width below the record, or drop the Runtime/Model column to a tooltip. |

Observed but not new: the intake hand-off writer was `version-control` (an agent with `allow_git_write: true`); it did not commit. The Launch inputs region says "remembered in .open-maestro/prompt_inputs.yaml" above "This prompt takes no inputs" (cosmetic).

### 7.8 Final state

`~/dev/demo/acme-claims` was deleted after the rehearsal and re-seeded (§7.5): Intake ✓, Execution Planning ✓, Design Blueprint in progress, Dashboard 27%, no blueprint document. It is ready for the demo after pre-flight item 4. Registry row: `acme-claims` (`path: /Users/jj/dev/demo/acme-claims`). QA's scratch probe also added a row for a scratchpad project (`mae238-probe`), which is safe to remove.
