# Time, quality, visibility: the 10-minute client pitch (v4.4.0)

- **Who reads this:** the presenter only. Audience: a prospective client's CPO, head of engineering or delivery lead, weighing us against the way they buy software today. One presenter, screen-share, **10:00 hard stop**.
- **The pitch:** three pains the client already has, each paid off by something on screen and one contrast line against their current process: Act 1 **Time**, Act 2 **Quality**, Act 3 **Visibility**, then the close and the ask. Show, don't label: no "superior", "revolutionary", "seamless". Never quote a speed multiplier, a competitor or a price we can't source; the "weeks" side of every contrast is a question to the client, not a statistic.
- **Build:** v4.4.0 (or later) as installed: `~/.open-maestro/venv/bin/maestro --version` prints `maestro 4.4.0` (or later). The wheel ships the console; there is nothing to build.
- **Runtime:** `~/.open-maestro/venv/bin/maestro --ui --demo` replays a recorded run on a throw-away copy of the fictional "Acme Claims Portal (demo)". No model is called, no tokens are spent, and every replay is identical. Say so aloud once (step 1).
- **Ground truth:** every label and number in the Do text is asserted in `ui/e2e/demo-walkthrough.spec.ts` (steps 01-10) or comes from `src/open_maestro/ui/demo/` (story MAE-130, demo-001), rehearsed on the installed build on 2026-12-03. Proof points cite their source in §5.
- **Reading the run sheet:** only the `>` lines are said aloud. Everything else is for you.
- **Next meeting:** a live run on the client's own credentials follows `docs/demo/live-rehearsal-script.md`.

## 1. Pre-flight (T-10 minutes)

| # | Check | How | Pass |
|---|---|---|---|
| 1 | Version | `~/.open-maestro/venv/bin/maestro --version` | `maestro 4.4.0` (or later) |
| 2 | git | `git --version` | A version prints (step 11's diff needs it) |
| 3 | Browser | Chrome, window **≥ 1440 px**, zoom 100%, notifications off. Share the **window**, not a tab. | Run detail tables fit with no sideways scroll (D-35) |
| 4 | Console | `~/.open-maestro/venv/bin/maestro --ui --demo` in a spare terminal | Prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` and opens a tab on Dashboard with the banner "Scripted runtime · no tokens used · fixture project" |
| 5 | Clean state | Nothing clicked since start | Dashboard: Overall **26%**, Inbox pending **0** |

The token is single-use. Reloading that tab is fine (the tab keeps its session), but never open the printed URL a second time: another browser or a private window cannot get in. If a tab shows "Session expired" while another console tab is still open, load `http://127.0.0.1:<port>/` without the `#t=` part in the same browser: it recovers immediately. Since 4.4.0 (MAE-179), closing *every* console tab ends the session: press Ctrl+C and relaunch `maestro --ui --demo` for a fresh link. To reset, press Ctrl+C and start again; the replay is the same every time.

The sidebar has an **Admin** entry, new in 4.4.0 and not part of this script. Leave it alone during the walkthrough. If you're asked about cost, Admin › Usage shows spend per milestone, with its coverage stated.

## 2. Run sheet

### Act 1: Time. From the plan to a contract draft in one run (0:00-4:45)

#### 0:00 · 1. Dashboard and banner

Dashboard is open. Point at the banner, then the header line "Runs locally with your credentials. Nothing leaves this machine."

> Before I start — what you're looking at is a recording. The run already happened and I'm replaying it on my laptop, so no model's being called and no tokens are being spent. The same flow runs live on your own credentials. I'm guessing a few things hurt when you buy delivery today. It takes weeks to get to a design anyone will sign off. Quality problems turn up late. And the status report doesn't quite match what's actually done. Watch where the people come in. It's early.

*If it stalls:* A fallback page instead of the console: you started a different `maestro`; use the venv path.

#### 0:45 · 2. Projects, then Dashboard

**Projects**: point at the "Acme Claims Portal (demo)" row, Design Blueprint, 26%. Do not click Open (it opens a second tab). Click **Dashboard**: Overall **26%**, "20 of 100 weight done · Design Blueprint at 40%"; Current **Design Blueprint**, "Next: Build Planning"; Active blockers **1**, "on build-planning"; Inbox pending **0**.

> This is one client engagement. It's 26 percent done, and nobody typed that number in. It's worked out from the milestones, which are weighted.

#### 1:20 · 3. Milestones

**Milestones**: 8 columns, 2 completed, Design Blueprint current. On Build Planning, the blocker "Client has not confirmed staging DB access (owner: Acme IT)". On Design Blueprint, the Artifact check "1 required artifact missing: docs/blueprint\*.md" and **Mark complete** greyed out.

> Eight milestones. This blocker's on Build Planning, the one it actually holds up, and it's got an owner — Acme IT. And this one can't close yet. Its contract document doesn't exist. How long did your last API contract take to get to a draft someone signed off?

*(pause — let them answer)*

> Right. I'll get this one drafted.

#### 2:00 · 4. Launch design-001

**Launch** → **Select design-001** ("Draft data and API contract"). Inputs "Claims intake modernisation" and "acme-claims-api", each tagged "remembered answer". Confirm launch: "Your approval before any code is written."; Agent research; Runtime `scripted`; Chain "off: one agent, one runtime"; Permission mode auto. Click **Launch**.

> Before the agent writes anything at all, code included, somebody approves it. That's this sheet. The prompt, the agent, the runtime, whether it's allowed to hand off to another task, and its permissions. The inputs were remembered from earlier runs, so it's one click.

#### 2:45 · 5. Run detail

**Run detail** streams for about 15 s: reads of the execution plan and `IntakeController.cs`, a Write of `docs/blueprint-claims-intake.md`, then a WARN line. Status "awaiting input"; Critic verdict **WARN**.

*While it streams:*

> You see every tool call as it happens. It's reading the execution plan, now your controller code, and now it's writing the contract draft. Here that takes fifteen seconds. Live, it's minutes.

*On WARN:*

> And a second agent's already read it. That's the critic. WARN means it's usable, with notes.

*If it stalls:* Asked about the Cost row: "that's what the original recorded run cost; the replay bills nothing."

#### 3:20 · 6. Inbox

The sidebar **Inbox** badge shows 2. Open **Inbox**: question 1, REST with OpenAPI 3.1 or the GraphQL gateway; question 2, where uploads wait for the virus scan. Point at "Agent recommends" and "What it blocks".

> It hit two decisions only you can make, and it didn't guess. Both are here, with what it recommends and what each answer blocks. If you've been through one of these, that's normally a workshop and then a follow-up meeting just to collect the questions. This is one item, and it's recorded.

#### 3:50 · 7. Rule and defer

Question 1 → **Rule** (the box pre-fills with the agent's recommendation): select all and type "REST with OpenAPI 3.1; GraphQL is out of scope for v1." Question 2 → **Defer**. **Send as next turn**. The follow-up run finishes in about 6 s; Inbox goes back to 0. Point at the Result: "Recorded the OQ-3 ruling as D-7 …".

> I'll rule on the first one and park the second. My answer goes back into the same agent session, so it still has the full context. See that? It's written my ruling down as decision D-7, and the one I parked stays open against sign-off. That's a contract draft with its open questions settled or tracked, in one sitting. You'd normally give that to an analyst for a sprint.

*If it stalls:* Send stays greyed: the ruling box is empty; type the ruling again.

### Act 2: Quality. Reviewed before a pull request exists (4:45-7:45)

#### 4:45 · 8. Gates & Review

**Runs** → the top row (Prompt "free-form") is the follow-up; click the row whose Prompt is **design-001** → click the **WARN** badge by Critic verdict. Gates & Review opens on `docs/blueprint-claims-intake.md`: "Gate passed"; Persona reviews blind-reader **pass**, fidelity **pass**, quote-context **skipped**. Open blind-reader **Report**, scroll inside the report box to the RESULT line: "RESULT correct=10 reconciles=0 blocking=0 confusions=1".

> The second problem was quality turning up late — in pull-request review, or in testing. Here the document gets reviewed as soon as it's written. These are reviewer personas. The blind reader gets ten questions about it, cold, and in this replay it got all ten right. The fidelity one checks it says what its sources say. The reports are kept exactly as they were written.

#### 5:30 · 9. Acknowledge the WARN

Under the run's critic gates: the **WARN**, artifact-critic, tagged **current**, findings at `docs/blueprint-claims-intake.md:12` and `:20`. Type the note "Mechanism mismatch tracked for design-005." → **Acknowledge**. The decision reads "acknowledged · operator · ui".

> The critic points at two exact lines. Line 12 assumes the wrong idempotency mechanism. Line 20 leaves out a loss type the prototype shows. Another agent caught that before a human had to. I can't make the warning go away. I can acknowledge it with a note, and then it's on the record — acknowledged, by the operator, from the console. If that were a comment in a chat thread, nobody could tell you later who waived what.

*If it stalls:* "Decision refused": say "that one's already recorded" and move on.

#### 6:30 · 10. An older warning, and Run review

Scroll to the top, click the Document picker (a native select), choose `docs/template-spec.md`: an earlier run's WARN tagged **older bytes**, already acknowledged. Point at **Run review**: the command on screen is `maestro --review docs/template-spec.md --runtime claude-cli --model <model>`, and its cost note.

> This one's from an earlier run, against an older version of the file, and it's still on the record. A review runs from a terminal with this exact command, and the box tells you the cost first. The console never spends money by itself.

*If it stalls:* Behind time: skip this row.

#### 7:00 · 11. View diff

**Milestones** → Design Blueprint → **View diff**. "Changes since run …"; `docs/blueprint-claims-intake.md` **new**, **+40 −0**, tagged "new · untracked" and already expanded: green lines from "# Claims Intake Blueprint". Point at "## 2. Endpoints (REST + OpenAPI 3.1, D-7)" and at "view only · no Submit PR in v1".

> This is exactly what got written, line by line, against the project as it was. Forty new lines. Section 2's already got the ruling I made three minutes ago. It's view only. Nothing's committed and there's no pull request. Your engineers still decide what merges.

*If it stalls:* Notice "not a git repository": "the diff needs git, which this laptop doesn't have; on your projects you'd see the lines here." Move on.

### Act 3: Visibility. Progress from evidence, not a status report (7:45-8:30)

#### 7:45 · 12. Mark complete

**Milestones** → Design Blueprint: "All required artifacts detected." → **Mark complete** → in the checklist tick "Jira stories with BDD acceptance criteria created" → **Confirm complete** → toast "Design Blueprint marked complete · overall 35% · 2 of 3 exit criteria unverified"; the column shows ✓ on the Jira criterion and "not verified" on the other two. **Dashboard**: **35%**, Current **Build Planning**.

> And the last one's status. The check found the document by itself, and that's what unlocked the button. I tick only what I can vouch for — the stories exist — and the other two stay "not verified" on the record. One click, and the number your stakeholders see goes from 26 to 35 percent, because the document exists. Nobody typed it into a status deck. That's how you stop a project sitting at ninety percent done for three weeks.

*If it stalls:* Still greyed: don't force it or restart on stage. Say what it would show and go to the close.

### Close (8:30-10:00, 90 s)

#### 8:30 · 13. Close

Stay on Dashboard. Stop sharing by 9:45.

> That's one engagement. Eight milestones, each with exit criteria and artifact checks, and every run you saw had a person's approval and a review, and it's all on the record. We build this product the same way. In the two days before this release we merged ten changes. The seven that changed code each got an independent critic review and a separate QA or security pass, and the critic caught one critical and six high-severity defects before any of them reached the main line. What I'd like to do next is run this same flow live, on your own credentials. Our latest live rehearsal, on the sixth, ran a whole session — two runs and a follow-up, on Claude Haiku 4.5 — for about two dollars. Would you be up for that, and when would suit you?

## 3. Anticipated questions

- **"What does it cost?"**

  > Today, nothing — it's a replay. Live, it's itemised per call from the provider's own token counts. Our latest live rehearsal, on the sixth, ran a whole session — two runs and a follow-up, on Claude Haiku 4.5 — for about two dollars. The design run alone was just over a dollar, because it chained four agents.

  Source: `docs/demo/live-rehearsal-script.md` §9 (rehearsal 3, 2026-12-06: $1.91 notional; design-001 $1.08).

- **"Can it actually block?"**

  > Yes. With `--critic-blocking` on, a BLOCK pauses the chain until a person approves or rejects it. Our test suite proves that, and on the command line the same flag stops the chain and exits with an error. Today's replay has the critic in advisory mode and chaining off, so there's no pause to show you.

- **"What leaves the machine?"**

  > In this replay, nothing. There's a test that checks every browser request goes only to the console on this laptop. Live, the prompts and files you pick go to the model provider under your own credentials, and the header changes to say exactly that.

- **"What if git isn't installed?"**

  > The diff screen shows a notice that the project isn't a git repository. Everything else works.

- **"How is this different from giving our devs Copilot?"**

  > Copilot helps one developer write code faster. This is about the work around the code. A person approves each run before it starts, a critic and the reviewer personas check what it wrote, decisions and waivers get recorded, and progress only counts what exists. Your developers keep their editor tools.

- **"Can our own team run it?"**

  > Yes. This is the operator console. Your team runs it locally, on your own model credentials, and every approval, decision and review you just saw is theirs to make.

## 4. Presenter notes

| Situation | What to do |
|---|---|
| Cost figures in a "no tokens" demo | Run detail shows Cost $0.30 and the Dashboard Usage card about $2: the fixture's recorded figures, replayed as data; the follow-up run shows Cost $0.07 (also replayed data). Don't point at them; if asked, use the step 5 line. |
| Which model the fixture used | The fixture's past runs ran on `claude-opus-5-5` at $0.20-$0.37 each; that is not the live figure. The review command defaults to the operator's pinned model. Live figures: the "What does it cost?" answer and `docs/demo/live-rehearsal-script.md` §5 and §9. |
| Launch card | The design-001 card reads "Never run" and lists a target file that differs from what the run writes. Don't read either. |
| Follow-up on a chained run | Follow-up on a chained run starts a new session seeded from the result (labelled on screen); only single-agent runs resume the same session. |
| Step 12 other columns | Intake and Execution Planning columns show every criterion "not verified" (older plan, nothing ticked) — expected. |
| "Live, it's minutes" (step 5) | Rehearsal 1 ran design-001 to completion in 2.5-8.7 min (`docs/demo/live-rehearsal-script.md` §5). Don't promise a tighter figure. |
| The "weeks" side | Ask the client; never answer for them. If they give a figure, repeat theirs, not ours. |
| Ahead of time at 8:30 | 20 s on **Todos & Notes**: three seeded todos, tick **Done** on one, then the "Memory not available" notice: "project memory plugs in when it's installed; here it's off, and the screen says so." |
| Never claim | A live BLOCK pause, reviews started from the console, a pull request: none of them is in the replay. Also never: a speed multiplier, a competitor's name or price, a "clean" security scan (the v4.4.0 verdict was GO with one carried owner action, MAE-166), or that every e3 change had the full critic-and-QA loop (#121, #122 and #130 are docs; #128 had a security scan instead of a QA pass). |

## 5. Proof points (drop in at the close or in Q&A)

- > Every engagement runs on eight milestones, weighted to add up to 100, and each one has exit criteria and checks for the artifacts it needs.

  Backing: `docs/milestone-guided-experience-design.md:47-56`; fixture `src/open_maestro/ui/demo/fixture-project/dot-open-maestro/milestones.yaml:12-250`

- > The blind reader answers ten questions from the document alone. The fidelity reviewer checks it against its sources. It recomputes the numbers and opens the code it cites.

  Backing: `src/open_maestro/review/personas.py:47-57`, `:75-81`

- > In the two days before v4.4.0 we merged ten changes to this product.

  Backing: `git log --oneline v4.3.0..v4.4.0` (#121-#130, merged 2026-12-06 to 12-07 UTC); `docs/findings/e3-admin-retrospective-2026-12-07.md:16-24`

- > The seven that changed code each had an independent critic review, a fix pass, and then a QA pass on the real output. The security slice got a scan report and its tests instead of the QA pass.

  Backing: `docs/qa/e3-admin-qa-report.md:7`, `:17-23`, `:56-59` (#123-#129)

- > The critic caught one critical and six high-severity defects before merge. None of them reached the main line.

  Backing: critique response tables `docs/findings/e3-s0-critique-2026-12-06.md:7-8` (2 HIGH), `e3-s1-critique-2026-12-06.md:9-10` (2 HIGH), `e3-s3-critique-2026-12-06.md:9-10` (1 CRITICAL, 1 HIGH), `e3-s6-critique-2026-12-07.md:9` (1 HIGH); S2, S4 and S7 had none; retrospective `:52`

- > We security-scanned the release the same day. There were two new medium findings, and we fixed both before we tagged.

  Backing: `docs/security/scan-report-e3-2026-12-07.md:3`, `:10`, `:144-146`, `:253`, `:261`; `CHANGELOG.md:8`; fixes in #128 (`88ab28f`) precede release `2d10d5a`

- > At release, 4,152 automated tests passed, plus 52 browser tests, and the ten-step walkthrough is one of them.

  Backing: commit `e318f63` (#129, the last code change before release `2d10d5a`) message: "pytest 4152 passed, 1 skipped; Vitest 470 passed; Playwright 52 passed"; `docs/qa/e3-admin-qa-report.md:78`. The release commit, tag message and CHANGELOG record no counts.
