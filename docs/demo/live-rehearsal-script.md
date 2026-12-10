# Live demo: 10-minute rehearsal script (operator console)

- **Story:** MAE-238 (demo-prep slice e1.3, build plan `docs/build-plan-e2-gates-review.md` §3.0)
- **Audience:** a client, live, on a paid runtime (claude-cli, Claude Haiku 4.5)
- **Seeded project:** `~/dev/demo/acme-claims` ("Acme Claims Portal", fictional), created by `scripts/seed_demo_project.sh`. The seed stops at **Intake & Discovery complete, Execution Planning in progress**.
- **Rehearsed:** twice on 2026-12-02. Rehearsal 1 (old shape, live design-001): FAIL, see [§7](#7-rehearsal-log-2026-12-02). Rehearsal 2 (this shape, live plan-001): PASS at a 1440 px window, see [§8](#8-rehearsal-2-2026-12-02). Rehearsal 2 ran from `docs/demo-rehearsal-2`, base `main` at `db536e3`, `maestro 4.0.2`. Rehearsal 3 (2026-12-06, e2.1 candidate, `main` at `e52e07e`): PASS WITH NOTES, $1.91 notional, see [§9](#9-rehearsal-3-2026-12-06-e21-candidate).
- **Why this shape (PM decision, build plan §3.0 e1.3):** the live segment must not depend on completing Design Blueprint (D-32). plan-001 writes the one required Execution Planning artifact, so the live run ends with a milestone the audience sees marked complete and a Dashboard percentage that moves.

## 1. Shape of the 10 minutes

The seeded project sits at **Execution Planning: in progress** (15% on the Dashboard; Intake & Discovery complete). The live run is `plan-001` ("Verify architecture against real repos"), Chain **on**. In rehearsal 2 it took **1 min 58 s** and cost **$0.20**. Rehearsal 1 ran it with Chain off at 4 min 34 s and $0.41-$0.59. Launch it first and give the scripted walkthrough while it works, so the room never watches a spinner:

| Clock | Part | What happens |
|---|---|---|
| 0:00-1:00 | **B, first half** (live) | Live console: Projects → Dashboard → Milestones → Launch `plan-001` (Chain on) |
| 1:00-4:00 | **A** (scripted) | Second tab: `maestro --ui --demo`, steps 1-7 and 10; steps 8-9 narrated as Phase 2 |
| 4:00-9:00 | **B, second half** (live) | Live log or Run detail, `docs/execution-plan-*.md` found, Mark **Execution Planning** complete, Dashboard 15% → 20%, Launch `design-001` and narrate its live log for about 60 s |
| 9:00-10:00 | **C** | What's next: e2 gates and review, client portal (design-001 keeps running) |

**Order decision (rehearsal 2):** keep "launch first, then Part A while it runs", applied to plan-001 instead of design-001. A 2-minute run does not need it, but plan-001 has taken up to 4.5 minutes, and a 10-minute slot cannot absorb that as dead air. If plan-001 has not finished when Part A ends, narrate the live log (B6) until it does. design-001 is only started, never waited for: it is the "what happens next" beat, and it keeps running through Part C.

## 2. Pre-flight checklist (T-30 minutes)

Run these in a terminal **before** the audience joins.

| # | Check | Command / how | Pass |
|---|---|---|---|
| 1 | Console version | `maestro --version` | `maestro 4.4.0` (or later). |
| 2 | SPA built (source checkout only) | `cd ui && npm ci && npm run build` | `/` shows the console, not the fallback page |
| 3 | Claude Code logged in, or `ANTHROPIC_API_KEY` set | `claude --version`; `claude -p hi` answers | A reply, no login prompt |
| 4 | Operator settings | none | **No longer matters** (MAE-241): every Maestro agent runs with `--setting-sources=`, so `~/.claude/settings.json` (output style, hooks, permissions) does not reach it. Rehearsal 2 ran with `outputStyle: claude_mpm` still set and no agent refused to write. |
| 5 | Kimi present? | `which kimi` | Absent, **or** understood: the console is started with `--runtime claude-cli --model claude-haiku`, and the confirm sheet must read "claude-cli enforced for every step: claude-cli/claude-haiku" (MAE-191). The model drop-down still *lists* Kimi, Opus and Fable; do not pick one on stage. |
| 6 | Seeded project registered | `grep acme-claims ~/.open-maestro/projects.yaml` | One row with `path: …/dev/demo/acme-claims` |
| 7 | Seeded state | `ls ~/dev/demo/acme-claims/docs ~/dev/demo/acme-claims/docs/intake` | `intake/synthesis-*.md`, and **no** `execution-plan-*.md` or `blueprint-*.md` (a rehearsal leftover means re-seed, §6) |
| 8 | No stale consoles | `cat ~/.open-maestro/ui-servers.yaml` | `servers: []` (or only consoles you know about). A stale row shows a "live" badge on the wrong project in Projects. |
| 9 | Browser | Chrome, window **≥ 1440 px** wide, zoom 100%, notifications off | At 1280 px the Run detail Calls / Chain steps table still scrolls sideways: the Verdict column is cut off for plan-001 (D-35). At 1440 px plan-001's table fits. |
| 10 | Budget | Expect **$1.50-2.00 for Part B incl. one follow-up** (6 Dec rehearsal: $1.91; §5, §9) | The Dashboard Usage card starts at the seed's spend (**$0.15** after the final re-seed; $0.13 after the first) |
| 11 | Hosted-demo alternative (no local console needed) | `curl -sS https://demo.merven.ai/_demo/healthz` | `{"status":"ok"}` — the scripted demo (h1, `docs/ops/demo-host-hetzner.md`) can carry a client walkthrough of Part A on its own: open the URL, enter the **current client password** (out of band, never with the link; rotated after each engagement), each visitor gets a fresh console. Use it when a rehearsal machine is not available; Part B still needs the local console. |

Start the two consoles (two terminals, left running):

```bash
# Live console (Part B): pinned to Haiku, as in UAT playbook §2.
# --no-memory is required: without it the console registers the project in
# basic-memory and the sync edits tracked client files (rehearsal 3, §9 F1).
cd ~/dev/demo/acme-claims
maestro --ui --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync

# Scripted console (Part A): no model calls, no tokens
maestro --ui --demo
```

Each prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` and opens a tab. The token works once; keep both tabs open and do not reload them from the address bar of a new window. Reloading a tab is fine. Since 4.4.0 (MAE-179), closing *every* tab of a console ends its session: relaunch that console for a fresh link. Put the live tab first and the demo tab second.

## 3. The script

### Part B, first half: live (0:00-1:00)

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| B1 | 0:00 | Live tab → **Projects**. Point at the `acme-claims` row (Execution Planning, 15%, "live" badge), click **Open**. | "Every engagement Maestro runs is on this list. This one is real: a fictional client brief, but the intake synthesis was produced by Claude on this laptop earlier today." | Open opens a tab on the same console; close it and carry on in the first tab. |
| B2 | 0:10 | **Dashboard**. Point at the trust line under the project name, **15%** ("10 of 100 weight done"), Current: Execution Planning, Next: Design Blueprint, and the **Usage** card (Runs 1, Cost about **$0.15**). | Read the trust line aloud: "*Prompts and files you select are sent to Anthropic under your own credentials.*" It is honest about where data goes. "Cost is real money, from the provider's own token counts: fifteen cents so far." | If Usage reads "No run records yet", this is not the seeded project: check the header name. |
| B3 | 0:20 | **Milestones**. Show Intake & Discovery **completed**, and Execution Planning **in progress** with its artifact check "1 required artifact missing: docs/execution-plan\*.md" and **Mark complete** locked. | "Each milestone knows which documents prove it is done. This one needs an execution plan, and there isn't one yet, so it can't be marked complete on someone's say-so." | |
| B4 | 0:30 | **Launch** (it lists the current milestone's prompts: plan-001, plan-002) → **Select plan-001**. "This prompt takes no inputs." On the confirm sheet, point at **Runtime: "claude-cli enforced for every step: claude-cli/claude-haiku"** and leave **Chain on** ("on: may plan several agent steps"). Click **Launch**. | "This is the approval step: which agent, which model, which permissions, before anything is written. The pin is enforced on every sub-step, so no surprise model swaps. Chain on means a planner decides which specialists to use." | If you would rather not show the planner, untick Chain: research hands off to a writer (rehearsal 1, 4.5 min, about $0.50). |
| B5 | 0:45 | Run detail opens: "Running plan-001", the live log starts. Point at the notice strip when it appears. Switch to the demo tab. | "It's reading the brief and the intake synthesis now." On the notices: "*repository question auto-answered: using project root*": "there is no code repository yet, so it uses the project folder and says so." "*step 1: research is read-only; reassigned to engineer for the write*": "the planner picked a read-only analyst for a job that writes a file; Maestro caught that and gave the step to an agent that can write. While it works, let me show you the whole flow end to end on a scripted project." | No "Which repository should I analyze?" card should appear (MAE-240). If one does, pick **Current directory** and Submit. |

### Part A: scripted walkthrough (1:00-4:00)

The demo tab carries the banner "Scripted runtime · no tokens used". Say so: it replays a recorded run at speed.

| # | Time | Do | Say |
|---|---|---|---|
| A1 | 1:00 | **Projects** → point at the Acme row (Design Blueprint, 26%); Open is not offered on the demo | "Same product, a project that is further along." |
| A2 | 1:15 | **Dashboard**: 26%, Current / Next, 1 active blocker on Build Planning, Inbox 0 | "One screen tells the client where we are and what is blocked." |
| A3 | 1:35 | **Milestones**: 8 columns, two complete, Design Blueprint current, the "staging DB access" blocker | "Blockers sit on the milestone they hold up, with an owner." |
| A4 | 1:55 | **Launch** → design-001: inputs remembered from last time, confirm sheet, **Launch** | "Inputs are remembered per project, so a re-run is one click." |
| A5 | 2:10 | Run detail streams; the critic returns **WARN** | "A second agent reviews the work before it's accepted. WARN means 'usable, with notes'." |
| A6 | 2:35 | Inbox badge lights: **2 pending** | "When the agent needs a decision, it asks, and the question waits here instead of blocking a chat window." |
| A7 | 2:50 | **Inbox**: **Rule** question 1 ("REST with OpenAPI 3.1; GraphQL is out of scope for v1."), **Defer** question 2, **Send as next turn** | "Decisions are recorded, and the follow-up continues the same session." |
| A8 | 3:20 | *Narrate only:* Phase 2 sidebar item **Gates & Review** | "Every critic verdict becomes a gate you acknowledge or override, and persona reviews are listed with their ledger." |
| A9 | 3:30 | **Milestones** → Design Blueprint → **View diff**. The Artifact diff opens on "Changes since run 01J…": `docs/blueprint-claims-intake.md` **new · untracked +40 −0**, open, green `+` lines from "# Claims Intake Blueprint". (The two other new files are the earlier design runs' spec and stories; the contract is under Unchanged.) | "This is exactly what the run wrote, line by line, against the project as it was before the milestone's first run. View only: nothing is committed for you." (Without `git` on the laptop the view says the project is not a git repository; say "the diff needs git" and move on.) |
| A10 | 3:45 | **Milestones** → Design Blueprint → **Mark complete** → Dashboard **35%** | "When the evidence is there, completion is one click, and the client view moves. I'll do exactly that for real in a moment." |

### Part B, second half: live (4:00-9:00)

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| B6 | 4:00 | Back to the live tab. If still running, scroll the **live log** (tool calls, the planner's JSON plan, `chain.step_started step 1/1 · engineer`). | "First a planner call decides the steps, then the engineer reads the brief and the intake, checks every claim it can, and writes the plan." | Still running at 6:00: "it is cross-checking each assumption against what exists". If it passes 8:00, skip to Part C and come back. |
| B7 | on completion | **Run detail**: status **completed**, Cost **about $0.20**, Duration about 2 min, **Chain steps** table (engineer, planner), **Models seen: claude-haiku-4-5-20251001**. Point at the notices strip and the **Permission denials** list. Scroll the **Result** ("Verification Complete: Execution Plan Delivered … docs/execution-plan-<date>.md"). | "Every call, which model it actually used, and what it cost. Models seen is read from the provider, not from our settings." On the denials: "the agent tried to list files while skipping Maestro's own state folder; any shell command that names that folder is refused, so agents can't touch the project's control files." | If a row shows **≥** before tokens or cost, the figure is a lower bound (a cancelled or resumed call): "we never show a guessed number". Optional: **Diff since this run** shows `docs/execution-plan-<date>.md` as new against the seed's baseline commit (the seed script commits one, e2 B4.1). |
| B8 | +0:30 | **Milestones** → Execution Planning: the artifact check now reads "**All required artifacts detected.**" (**docs/execution-plan\*.md ✓**). Click **Mark complete**. | "The plan exists, the check found it on its own, and the button unlocked. Now it's one click." | If Mark complete stays locked, open `docs/` in the Result to show the file name; the glob is `docs/execution-plan*.md`. Do not force anything on stage. |
| B9 | +0:45 | **Dashboard**: **20%** ("20 of 100 weight done"), Current: **Design Blueprint**, Next: Build Planning; Usage **Runs 2, about $0.33**. | "That's the client view moving because a document exists, not because someone typed a number." | |
| B10 | +1:00 | **Launch**: the prompts are now Design Blueprint's. **Select design-001** ("Draft data and API contract"), confirm sheet (same enforced pin; Chain on), **Launch**. Narrate the live log for about 60 s: the planner's plan, then `chain.step_started step 1/2 · research`. | "Next milestone, next prompt, same approval step. It plans two steps now: an analyst reads the plan we just produced, then a writer drafts the data and API contract. That takes a few minutes, so I'll leave it running." | Do not wait for it to finish. After the demo, cancel it on Run detail (§4) or let it finish (rehearsal 3: $1.08 as a 4-step chain). |

### Part C: what's next (9:00-10:00)

- **Phase 2 (e2, Gates & Review):** critic gates you acknowledge or override, an optional blocking critic that pauses a chain for approval, persona reviews and the gate ledger in the console, and a per-milestone artifact diff (steps 8-9).
- **Later:** a client portal on the same milestone data (read-only progress, decisions, documents), and the hosted dashboard.
- Close: "What you saw live cost about thirty cents and ran on your own credentials."

## 4. Things a presenter should know

| Situation | What it looks like | What to say or do |
|---|---|---|
| **Writer reassignment notice** (MAE-239) | "step 1: research is read-only; reassigned to engineer for the write" in plan-001's notices | Seen in rehearsal 2 (the planner planned one read-only `research` step). It is the guard working: "the planner's choice couldn't write the file, so Maestro handed the step to one that can." |
| **Repository auto-answer notice** (MAE-240) | "repository question auto-answered: using project root" | Seen on both seed runs and on plan-001. No "Which repository should I analyze?" card appears. |
| **Planner notice** (MAE-233) | "chain planner failed: …; using default sequence" | Not seen in rehearsal 2: the planner succeeded for plan-001 and design-001. If it appears: "if planning fails, it says so and uses a safe default sequence." |
| **Permission denials on plan-001** | Run detail lists 2-3 `Bash` `find`/`ls` commands that mention `.open-maestro`; the live log shows orange `runtime.permission_denied` lines | Expected (MAE-234 denies any shell command naming `.open-maestro`, even one that excludes it). The agent carries on with other commands. See D-36. |
| **Chain steps order** | plan-001's table lists `1 engineer` then `2 planner` although the planner ran first | Cosmetic (D-37). If asked: "the planner call is listed with the steps; it ran first". |
| **PlanWarning banner** | "…could not be read…" or "…changed outside Maestro…", with **Restore last good plan** / **Keep current plan** | Not seen in either rehearsal. If it appears: "the plan file was edited outside the console, and Maestro noticed". Choose **Keep current plan** if you edited it yourself, else **Restore last good plan**. |
| **Cancelling design-001** (after the demo) | Run detail **Cancel run** → status **cancelled** within 2 s; header and Runs row read "≥ 36 / ≥ 5,351 / ≥ $0.04"; the interrupted call's cost is "n/a" | The recorded cost is a lower bound (MAE-236, D-15): rehearsal 2's cancelled run recorded ≥ $0.04 while its session logs show $0.11. Re-seed before the next demo either way (§6). |
| **Model drop-down** | Lists Fable, Opus, Sonnet, Kimi, Ollama… | Leave it on "console default (claude-cli/claude-haiku)". |
| **"[REDACTED]"** | Would appear inside agent names or headings | Fixed (MAE-209); not seen in either rehearsal. |
| **Running over** | plan-001 past 8:00 | Go to Part C; come back to B7-B9 for questions at the end. |

## 5. Spend expectations (measured 2026-12-02 and 2026-12-06, Claude Haiku 4.5)

| Item | Run records | Session logs (jsonl) | Duration |
|---|---|---|---|
| Seed: intake-001 (research → `version-control` hand-off), first seed | $0.1264 | $0.1264 | 1 min 19 s |
| Re-seed: intake-001, final state | $0.1534 | $0.1534 | 2 min 21 s |
| Live plan-001, Chain on (planner + engineer) | $0.2000 | $0.2000 | 1 min 58 s |
| Live design-001, Chain on, cancelled after 60 s | ≥ $0.0357 (partial) | $0.1058 | 1 min 00 s |
| *Rehearsal 1, for range:* plan-001 Chain off | $0.4081-$0.5894 | same | about 4.5 min |
| *Rehearsal 1, for range:* design-001 to completion | $0.3020-$0.7109 | same | 2.5-8.7 min |
| *Rehearsal 3 (2026-12-06):* Part B with one follow-up and a cancel (§9) | $1.91 notional: plan-001 $0.41, design-001 $1.08 (4-step chain), follow-up $0.39, cancelled $0.03 | | |

**Expect $1.50-2.00 for Part B incl. one follow-up (6 Dec rehearsal: $1.91)**; a follow-up on a reviewed artifact can re-run the deep review (about $0.37, MAE-284), and **$0.13-$0.16 per re-seed**. The scripted Part A costs nothing.

## 6. Reset procedure (before every demo)

The live segment writes `docs/execution-plan-*.md`, marks Execution Planning complete and starts design-001. Re-seed so the project is back at "Execution Planning: in progress" with no execution plan:

```bash
# Cancel design-001 if it is still running, stop the live console (Ctrl+C), then:
rm -rf ~/dev/demo/acme-claims
MAESTRO="$(command -v maestro)" scripts/seed_demo_project.sh ~/dev/demo/acme-claims
```

About 2-3 minutes (seed runs took 1 min 19 s and 2 min 21 s) and **$0.13-$0.16** (§5). The script refuses a non-empty directory, prints the spend and the launch command, and fails (exit 6) if any run left the claude-cli/claude-haiku pin, saw a non-Haiku model, or left a `docs/execution-plan*.md` behind. The `projects.yaml` row is keyed by path, so re-seeding reuses it. Do not seed into a client repository.

## 7. Rehearsal log (2026-12-02)

Rehearsal 1 used the old shape (seed at Design Blueprint, live design-001). §1-§6 above now describe the rehearsal-2 shape; this log is kept as recorded.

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

## 8. Rehearsal 2 (2026-12-02)

Recorded verbatim by QA (MAE-238 AC, e1.3 exit gate, second attempt). Times are local (UTC+10).

**Verdict: PASS** for the e1.3 exit criterion ("one rehearsed live demo on Haiku with no visible defect; repeatable"), **on the condition that the window is at least 1440 px wide** (pre-flight item 9). The whole restructured Part B ran on Haiku only with Chain on, recorded cost equal to the session logs, Execution Planning was marked complete live and the Dashboard moved from 15% to 20%, and the re-seed reproduced the same milestone state. At exactly 1280 px the plan-001 Chain steps table still cuts off its Verdict column behind a horizontal scroll (D-35), so the MAE-244 check fails at 1280.

### 8.1 Setup

| Item | Value |
|---|---|
| Build | Worktree on `docs/demo-rehearsal-2` (base `main` at `db536e3`, PRs #75, #76, #81 included), `uv sync --all-extras`, `cd ui && npm ci && npm run build`. `maestro 4.0.2` (editable install from the worktree). |
| Machine | macOS (Darwin 25.5.0), Claude Code CLI 2.1.292 logged in on the real `HOME`. `~/.claude/settings.json` still has `"outputStyle": "claude_mpm"`; left as is on purpose to prove MAE-241. Kimi CLI installed. |
| Console | `maestro --ui --no-browser --ui-port 0 --runtime claude-cli --model claude-haiku --no-memory --no-llm-route --skip-sync`, started in `~/dev/demo/acme-claims` |
| Browser | Headless Playwright Chromium at 1280×900, one script driving Part B in order with timers; a second pass re-measured the Run detail tables at 1280 and 1440 px. Screenshots in the session scratchpad `r2/rehearsal/shots/` (not committed). |
| Spend source | Run records (`GET /api/runs`, `.open-maestro/runs/*.yaml`) and every assistant message in `~/.claude/projects/-Users-jj-dev-demo-acme-claims/**/*.jsonl` priced with `cost_fixed.py` (last line per `(message id, requestId)`, playbook §8.5). Baseline before this rehearsal: $2.6328 (rehearsal 1's total). |

### 8.2 Seed (updated script)

`rm -rf ~/dev/demo/acme-claims`, then `MAESTRO=<worktree>/.venv/bin/maestro SEED_MAX_COST=1.00 scripts/seed_demo_project.sh ~/dev/demo/acme-claims`:

```
seed:   intake-001 completed: claude-cli/claude-haiku, cost $0.1264, models claude-haiku-4-5-20251001
seed:   notice: repository question auto-answered: using project root
seed: milestone intake-discovery -> completed (10 of 100 weight done)
seed: milestone execution-planning -> in_progress (10 of 100 weight done)
seed: done. runs 1 total 0.1264
```

intake-001: `research` (handoff) $0.0624 → `version-control` writer $0.0640, 1 min 19 s; wrote `docs/intake/synthesis-2026-12-02.md` (8.5 KB). No Inbox question (MAE-240 auto-answer, with its notice on the record). Git history: only the seed's own commit; `docs/` untracked (MAE-235 held). jsonl delta $0.1264, equal to the record.

### 8.3 Part B (18:31-18:35)

| Step | Automation time | Observation |
|---|---|---|
| B1 Projects | 1.5 s | Row: `acme-claims · live :60413 · Execution Planning · 15%`. **Open** → popup on the same console. Header: "**Prompts and files you select are sent to Anthropic under your own credentials.**" (MAE-207 ✓) |
| B2 Dashboard | 1.1 s | OVERALL **15%** "10 of 100 weight done"; Current Execution Planning / Next Design Blueprint; Usage: Runs 1, Tokens 7,156, **Cost $0.13**. No PlanWarning. |
| B3 Milestones | 1.1 s | Execution Planning in progress: "✕ docs/execution-plan\*.md required (missing)", "1 required artifact missing", "Mark complete unlocks when every required artifact exists". |
| B4 Launch plan-001 | 1.2 s | Launch lists "Playbook prompts for the current milestone, Execution Planning": plan-001, plan-002. plan-001: "This prompt takes no inputs." Confirm sheet: Agent `research` from agent_hint; Model "console default (claude-cli/claude-haiku)"; **Runtime "claude-cli enforced for every step: claude-cli/claude-haiku"**; **Chain on by default, left on** ("on: may plan several agent steps"). |
| B5 plan-001 run | **1 min 58 s** | No Inbox question, no repository question card. Planner (tool-less) planned one `research` step; the executor reassigned it. Notices: "**repository question auto-answered: using project root**" (MAE-240 ✓) and "**step 1: research is read-only; reassigned to engineer for the write**" (MAE-239 ✓). Live log: `chain.step_started step 1/1 · engineer`, three orange `runtime.permission_denied` lines (D-36), `chain.step_completed`, `run.completed status=completed`. |
| B6 Run detail | 3.7 s | Tokens in 3,628, out 12,714, **Cost $0.20**, Duration 1m 58s. Chain steps: `1 engineer claude-cli/claude-haiku 90 / 11,290 $0.19`, `2 planner claude-cli/claude-haiku 3,538 / 1,424 $0.01` (planner listed second, D-37). **Models seen `claude-haiku-4-5-20251001`**. Permission denials: three `Bash` `find`/`ls` commands excluding `.open-maestro` (D-36). Result: "Verification Complete: Execution Plan Delivered … docs/execution-plan-2026-12-02.md (453 lines)". No "[REDACTED]", no "≥", no "PM mode" or refusal text. At 1280 px the Chain steps table (574 px) sits in a 557 px scroll box: the **Verdict** header is cut to "VERDIC" (D-35). |
| B6b Runs | 1.1 s | plan-001 `completed engineer claude-cli claude-haiku 3,628 12,714 $0.20 1m 58s`; intake-001 `$0.13 1m 19s`. |
| B7 Mark Execution Planning complete | 2.7 s | "✓ docs/execution-plan\*.md required (detected)", "**All required artifacts detected.**" **Mark complete** enabled → `PATCH` **200**, `status: completed`. (`docs/execution-plan-2026-12-02.md`, 27 KB, exists.) |
| B8 Dashboard | 1.1 s | OVERALL **20%** "20 of 100 weight done" (15% → 20% ✓); Current **Design Blueprint** / Next Build Planning; Usage Runs 2, Tokens 23,498, **Cost $0.33**. |
| B9 Launch design-001 | 1.2 s | Launch now lists Design Blueprint's prompts; design-001 offered. Confirm sheet: same enforced pin; Chain on. |
| B10 design-001, 60 s live | 60.3 s | Planner (`runtime.completed agent_id=planner … output_tokens=5339 cost=0.035669`) planned two steps; `chain.step_started step 1/2 · research`; research read the execution plan, the brief and the synthesis. |
| B10b Cancel | 2.0 s | **Cancel run** → `runtime.interrupted … partial=true`, `run.completed status=cancelled`. |
| B11 design-001 Run detail, Runs | 5.9 s | Header: **≥ 36 / ≥ 5,351 / ≥ $0.04**, Duration 1m 00s. Calls: `1 planner … 10 / 5,339 $0.04`, `2 research (interrupted) claude-cli/claude-haiku-4-5-20251001 26 / 12 n/a`. Runs row: `cancelled design-001 — … ≥ 36 ≥ 5,351 ≥ $0.04 1m 00s` (MAE-236 ✓). Dashboard Usage: Runs 3, **Cost $0.36**. No browser console errors. |

**Choice recorded: design-001 was cancelled after 60 s**, to exercise MAE-236 and to keep the spend down. The cancelled record shows a lower bound (≥ $0.0357); its session logs show $0.1058 (the interrupted research call's $0.0701 is not in the record, by design: D-15).

**Table widths re-measured** (no model calls, console restarted for a fresh token):

| Run | 1280 px: table / box | 1440 px: table / box |
|---|---|---|
| plan-001 (completed) | 574 / 557, scrolls (Verdict cut) | 650 / 650, fits |
| design-001 (cancelled; long model label `claude-haiku-4-5-20251001` on the interrupted row) | 753 / 557, scrolls (Tokens cut, Cost hidden) | 753 / 650, scrolls |

The demo never opens the cancelled run's Run detail on stage, so at 1440 px no clipping is visible on the demo path.

### 8.4 Re-seed (repeatability)

`rm -rf ~/dev/demo/acme-claims` and the same seed command: `seed: done. runs 1 total 0.1534`. intake-001: `research` (handoff) $0.0982 → `version-control` $0.0552, 2 min 21 s, the same auto-answer notice. Same milestone state as the first seed: Intake & Discovery completed, Execution Planning in progress, Design Blueprint not started, "10 of 100 weight done" (15%). `docs/` holds only `intake/synthesis-2026-12-02.md`; git history is the seed commit only. Spend +21% on the first seed ($0.1534 vs $0.1264; limit 30%). The `projects.yaml` row `acme-claims-18f8d20b` was reused (16 rows before and after).

### 8.5 Spend and pin

| Phase | Run records | jsonl (cumulative → delta) |
|---|---|---|
| Seed | $0.1264 | $2.7592 → $0.1264 |
| Rehearsal: plan-001 | $0.2000 | $0.2000 (sessions `b67f9a27` $0.1893 + `450c8a53` $0.0107) |
| Rehearsal: design-001 (cancelled) | ≥ $0.0357 | $0.1058 (planner $0.0357 + interrupted research $0.0701) |
| Rehearsal total | | $3.0650 → $0.3058 |
| Re-seed | $0.1534 | $3.2184 → $0.1534 |
| **Total** | | **$0.5856** (cap $4.00; abort line $3.50) |

Every completed run's record equals its session-log spend to the cent (0% difference). Every assistant message in the project's session logs is `claude-haiku-4-5-20251001`: 0 Opus, Sonnet, Fable or Kimi messages. A process monitor (every `claude`/`kimi` argv, 0.5 s) saw: three console children whose argv names the project (one writer or engineer call per run, parent = the console), each with `--setting-sources=` and `--model claude-haiku-4-5-20251001`; three `kimi` processes that predate the console (other sessions); three `--model claude-sonnet-5-5` and several `--model claude-haiku-4-5` "Security probe" processes from pytest stubs and probes of other sessions (`pytest-of-jj/…/bin/claude`), not children of this console and not in this project's logs.

### 8.6 Checks

| Check | Result |
|---|---|
| MAE-207 trust banner names the paid runtime | ✓ "Prompts and files you select are sent to Anthropic under your own credentials." on every page |
| MAE-209 no "[REDACTED]" | ✓ none on any page (Projects, Dashboard, Milestones, Launch, Run detail ×2, Runs) |
| MAE-212/240 no repository question; auto-answer notice on the record | ✓ no card; "repository question auto-answered: using project root" on both seed runs and plan-001 |
| MAE-233 planner notice | ✓ absent: the planner succeeded for plan-001 (one step) and design-001 (two steps) |
| MAE-239 writer reassignment | ✓ shown: "step 1: research is read-only; reassigned to engineer for the write"; the engineer wrote the plan |
| MAE-241 no "PM mode" / refusal text | ✓ none, with `outputStyle: claude_mpm` still set in `~/.claude/settings.json` |
| MAE-236 "≥" on partial usage | ✓ cancelled design-001: Run detail header and Runs row "≥ 36 / ≥ 5,351 / ≥ $0.04"; interrupted call "n/a" |
| MAE-244 table not clipped at 1280 | ✕ at 1280 (D-35): scrolls; plan-001's Verdict column cut, the cancelled run's Cost hidden. ✓ plan-001 fits at 1440 |
| PlanWarning | ✓ none |
| Models seen = Haiku only | ✓ `claude-haiku-4-5-20251001` on every run and every jsonl message |
| Cost visible and equal to jsonl within 5% | ✓ plan-001 $0.2000 = $0.2000; seeds equal; design-001 is a marked lower bound (≥) by design |
| Execution Planning complete live, Dashboard % moves | ✓ 15% → 20%, Current → Design Blueprint |
| design-001 offered and started | ✓ |
| Seed repeatable | ✓ same milestone state; spend +21% |

### 8.7 New defects (for the PM; the story CSV is not edited)

| ID | Severity | Defect | Proposed fix |
|---|---|---|---|
| D-35 | Low | **MAE-244 is only partly effective at 1280 px.** The steps table has its own full-width row, but inside the Run record card, which is half the page at 1280 px (box 557 px). plan-001's table (574 px) cuts the Verdict header to "VERDIC"; a cancelled run's table (753 px, because the interrupted row shows the long model id) hides Tokens and Cost behind the scroll. | Place the steps table in a full-page-width section below the Run record / Result pair, or show the interrupted row's model as the alias (`claude-haiku`) like the other rows. |
| D-36 | Low | **Innocuous shell exclusions of `.open-maestro` are denied and listed.** plan-001's engineer ran `find … ! -path "*/.open-maestro/*"` and `ls -laR … --ignore=.open-maestro`; the MAE-234 `Bash(*.open-maestro*)` rule denied all three, so Run detail shows three Permission denials and the live log three orange lines in front of the client. The agent recovered. Known trade-off of MAE-234 (CHANGELOG), now visible on the demo path. | Tell agents in the writer/engineer preamble not to name `.open-maestro` in shell commands (use `Glob`/`Grep`, which already skip it), or group these denials under a "guarded paths" label. |
| D-37 | Low | **A completed chain lists the planner after the steps.** plan-001's record has `index 1 engineer`, `index 2 planner` although the planner ran first; the cancelled design-001 lists `1 planner`, `2 research`. The table is titled "Chain steps" in one and "Calls" in the other. | Record the planner call as index 0 (or first) in both paths, labelled "planner (plan)". |

Observed but not new: the intake hand-off writer is still `version-control` (an `allow_git_write: true` agent); it did not commit. The Launch inputs region still says "Inputs remembered in .open-maestro/prompt_inputs.yaml" above "This prompt takes no inputs" (cosmetic, noted in rehearsal 1).

### 8.8 Final state

`~/dev/demo/acme-claims` was deleted after the rehearsal and re-seeded (§8.4): Intake & Discovery ✓, Execution Planning in progress, Dashboard 15%, Usage Runs 1 / $0.15, no execution plan or blueprint. It is ready for the demo. Registry row: `acme-claims-18f8d20b` (`path: /Users/jj/dev/demo/acme-claims`); no other row was added. `~/.open-maestro/ui-servers.yaml` is `servers: []`.

## 9. Rehearsal 3 (2026-12-06, e2.1 candidate)

Recorded by QA for the e2.1 exit criteria (build plan `docs/build-plan-e2.1-live-readiness.md` §1.1). Full verdicts: `docs/qa/e2.1-live-readiness-qa-report.md` §3.

**Verdict: PASS WITH NOTES** (X-1). Part B ran live with no workaround and none of the four removed presenter-note conditions occurred. The notes are the findings below and the follow-up correction.

### 9.1 Setup

| Item | Value |
|---|---|
| Project | `~/dev/demo/acme-claims` (seeded) |
| Build | `main` at `e52e07e` (after e2.1 S5, PR #118) |
| Runtime | claude-cli pinned to `claude-haiku` (Claude Haiku 4.5) |
| Console | Started **without** `--no-memory` (the rehearsal brief omitted it; see F1) |
| Cap | $3 notional |

### 9.2 Timeline (console times, local)

| Time | Event |
|---|---|
| 08:45 | Projects shows the project opened 2026-12-06 08:45 |
| 09:01 | plan-001 launched (Launch card: "Last run Today 09:01"); Chain on |
| 09:05, 09:07 | Persona review rows read "Today 09:05" / "Today 09:07" |
| (session) | Runs recorded: plan-001, design-001 (4-step chain), one follow-up on plan-001, one cancelled run (§9.4) |

### 9.3 Results

| Check | Result | Evidence |
|---|---|---|
| X-2 Launch sheet = Run detail | PASS | plan-001 sheet: Chain "on: the planner may plan several agent steps"; Will run "chain: steps chosen by the planner when the run starts; planner cost unknown (last chained run)"; Cost tier "fast · cost_level low". Record steps engineer / planner / chain.artifact-critic, all `claude-cli/claude-haiku` |
| X-3 Counters tick | PASS | 25 `run.usage` frames before `run.completed`; "≥ 1,182" / "≥ $0.01" while running; final 2,155 / 23,123 / $0.41 equals the record; a 78 s gap during a 32 KB single-message write |
| X-7 Planner share | PASS | planner $0.007866 of $0.4066705 = 1.93 %; prompt 5,399 B |
| X-5 Times are local | PASS | Projects 2026-12-06 08:45; Launch "Last run Today 09:01"; persona rows "Today 09:05" / "Today 09:07" |
| X-6 Completion is truthful | PASS | One of three ticked → toast "Execution Planning marked complete · overall 20% · 2 of 3 exit criteria unverified"; note `completed with 2 of 3 exit criteria unverified` |
| MAE-274 spent `#t=` URL | PASS | The spent URL in a new tab opens Dashboard |
| Cancel | PASS | `cancelled`, `usage_partial: true`; no `running` record, no lock, no `claude -p` child at +1, +5 and +10 s |
| Presenter-note conditions | PASS | Timestamps, Step 4 Run detail and Step 12 Mark complete: the conditions did not occur |
| Stale "awaiting input" | not exercisable live | design-001 asked no questions; proven on the scripted runtime in #117's QA |
| Follow-up on plan-001 | PASS (by design) | 202 `seeded: true`: Part B runs are chained, so the follow-up is a new seeded session (OQ-e2.1-5); X-1's "same session" expectation applies only to single-agent runs |

### 9.4 Spend

| Run | Cost (notional) |
|---|---|
| plan-001 | $0.41 (incl. $0.18 artifact critic) |
| design-001 | $1.08 (4-step chain) |
| Follow-up on plan-001 | $0.39 (incl. $0.37 auto deep review) |
| Cancelled run | $0.03 |
| **Total** | **$1.91** (cap $3) |

### 9.5 Findings

| # | Finding | Follow-up |
|---|---|---|
| F1 | The rehearsal command omitted `--no-memory`. The console registered the client project in basic-memory, and the sync injected `permalink:` front-matter into tracked `README.md` and `requirements/brief.md` and wrote `memory/`. Also logged: "Memory recall failed: String should have at most 4000 characters". | MAE-283, MAE-287; §2 command comment |
| F2 | A one-line follow-up on plan-001 triggered the blueprint deep review (blind-reader ×2 $0.169 + fidelity $0.203, both FAIL) on an unchanged blueprint. The two blind-reader samples disagreed on counts (blocking 3 vs 5) with no note: correct under the verdict-only rule (DN-e2.1-6). | MAE-284 |
| F3 | design-001 at $1.08 exceeded the old §5 envelope. | §5 envelope now $1.50-2.00 |
| F4 | Carried: the planner row is listed after the steps (D-37); the long model id (D-35); permission denials visible (the engineer tried `git add && git commit`). | D-35, D-37 |
| F5 | Gates & Review shows raw Python dicts for persona counts; transient 503s on `GET /api/runs*` right after the follow-up POST; the critic review file lands in the client's `docs/reviews/` with a UTC stamp. | MAE-285, MAE-286 |

### 9.6 Final state

`~/dev/demo/acme-claims` still carries this rehearsal's runs, the memory sync's `permalink:` front-matter in `README.md` and `requirements/brief.md`, and `memory/`. **Re-seed it (§6) before the next demo**, and start the live console with `--no-memory` as in §2.
