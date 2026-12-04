# Time, quality, visibility: the 10-minute client pitch (v4.2.0)

- **Who reads this:** the presenter only. Audience: a prospective client's CPO, head of engineering or delivery lead, weighing us against the way they buy software today. One presenter, screen-share, **10:00 hard stop**.
- **The pitch:** three pains the client already has, each paid off by something on screen and one contrast line against their current process: Act 1 **Time**, Act 2 **Quality**, Act 3 **Visibility**, then the close and the ask. Show, don't label: no "superior", "revolutionary", "seamless". Never quote a speed multiplier, a competitor or a price we can't source; the "weeks" side of every contrast is a question to the client, not a statistic.
- **Build:** v4.2.0 as installed: `~/.open-maestro/venv/bin/maestro --version` prints `maestro 4.2.0`. The wheel ships the console; there is nothing to build.
- **Runtime:** `~/.open-maestro/venv/bin/maestro --ui --demo` replays a recorded run on a throw-away copy of the fictional "Acme Claims Portal (demo)". No model is called, no tokens are spent, and every replay is identical. Say so aloud once (step 1).
- **Ground truth:** every label and number in the Do column is asserted in `ui/e2e/demo-walkthrough.spec.ts` (steps 01-10) or comes from `src/open_maestro/ui/demo/` (story MAE-130, demo-001), rehearsed on the installed build on 2026-12-03. Proof points cite their source in §5.
- **Next meeting:** a live run on the client's own credentials follows `docs/demo/live-rehearsal-script.md`.

## 1. Pre-flight (T-10 minutes)

| # | Check | How | Pass |
|---|---|---|---|
| 1 | Version | `~/.open-maestro/venv/bin/maestro --version` | `maestro 4.2.0` |
| 2 | git | `git --version` | A version prints (step 11's diff needs it) |
| 3 | Browser | Chrome, window **≥ 1440 px**, zoom 100%, notifications off. Share the **window**, not a tab. | Run detail tables fit with no sideways scroll (D-35) |
| 4 | Console | `~/.open-maestro/venv/bin/maestro --ui --demo` in a spare terminal | Prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` and opens a tab on Dashboard with the banner "Scripted runtime · no tokens used · fixture project" |
| 5 | Clean state | Nothing clicked since start | Dashboard: Overall **26%**, Inbox pending **0** |

The token is single-use. Reloading that tab is fine (the session cookie survives), but never open the printed URL a second time: another browser or a private window cannot get in. If a tab shows "Session expired", load `http://127.0.0.1:<port>/` without the `#t=` part in the same browser: it recovers immediately; restart only if that fails. To reset, press Ctrl+C and start again; the replay is the same every time.

## 2. Run sheet

### Act 1: Time. From the plan to a contract draft in one run (0:00-4:45)

| mm:ss | Do | Say | If it stalls |
|---|---|---|---|
| 0:00 | **1.** Dashboard is open. Point at the banner, then the header line "Runs locally with your credentials. Nothing leaves this machine." | "Three things usually hurt when you buy software delivery: it takes weeks to reach a signed-off design, quality problems turn up late, and the status report doesn't match reality. I'll take them one at a time. One honest note first, and the banner says it: this is a recorded run, replayed on my laptop. No model is called and no tokens are spent. The same flow runs live on your own credentials." | A fallback page instead of the console: you started a different `maestro`; use the venv path. |
| 0:45 | **2.** **Projects**: point at the "Acme Claims Portal (demo)" row, Design Blueprint, 26%. Do not click Open (it opens a second tab). Click **Dashboard**: Overall **26%**, "20 of 100 weight done · Design Blueprint at 40%"; Current **Design Blueprint**, "Next: Build Planning"; Active blockers **1**, "on build-planning"; Inbox pending **0**. | "This is one client engagement. It's 26 percent done, and nobody typed that number in: it's computed from weighted milestones. Keep it in mind; we'll come back to it at the end." | |
| 1:20 | **3.** **Milestones**: 8 columns, 2 completed, Design Blueprint current. On Build Planning, the blocker "Client has not confirmed staging DB access (owner: Acme IT)". On Design Blueprint, the Artifact check "1 required artifact missing: docs/blueprint\*.md" and **Mark complete** greyed out. | "Eight milestones. The blocker sits on the one it holds up, with its owner: Acme IT. This milestone can't close, because its contract document doesn't exist yet. So, a question for you: how long did your last API contract take to reach a signed-off draft? Let's write this one." | |
| 2:00 | **4.** **Launch** → **Select design-001** ("Draft data and API contract"). Inputs "Claims intake modernisation" and "acme-claims-api", each tagged "remembered answer". Confirm launch: "Your approval before any code is written."; Agent research; Runtime `scripted`; Chain "off: one agent, one runtime"; Permission mode auto. Click **Launch**. | "Before the agent writes anything, a person approves it. This sheet shows the prompt, the agent, the runtime, whether it may hand off to another task, and its permissions. The inputs were remembered from earlier runs, so this is one click. That's the first quality check, and it comes before any code exists." | |
| 2:45 | **5.** **Run detail** streams for about 15 s: reads of the execution plan and `IntakeController.cs`, a Write of `docs/blueprint-claims-intake.md`, then a WARN line. Status "awaiting input"; Critic verdict **WARN**. | While it streams: "Every tool call shows as it happens. It reads the execution plan and the client's own controller code, then writes the contract draft. In this replay that's fifteen seconds; live, it's minutes." On WARN: "And a second agent, a critic, has already read it. WARN means usable, with notes." | Asked about the Cost row: "that's what the original recorded run cost; the replay bills nothing." |
| 3:20 | **6.** The sidebar **Inbox** badge shows 2. Open **Inbox**: question 1, REST with OpenAPI 3.1 or the GraphQL gateway; question 2, where uploads wait for the virus scan. Point at "Agent recommends" and "What it blocks". | "It reached two decisions only the client can make, and it didn't guess. Here they are, with its recommendation and what each answer blocks. Usually that's a workshop, then a meeting to collect questions. Here it's one recorded item." | |
| 3:50 | **7.** Question 1 → **Rule** (the box pre-fills with the agent's recommendation): select all and type "REST with OpenAPI 3.1; GraphQL is out of scope for v1." Question 2 → **Defer**. **Send as next turn**. The follow-up run finishes in about 6 s; Inbox goes back to 0. Point at the Result: "Recorded the OQ-3 ruling as D-7 …". | "I'll rule on the first and park the second. The answer goes back into the same agent session, with full context. It has written my ruling down as decision D-7, and the deferred question stays open against sign-off. That's a contract draft with its open questions settled or tracked, in one sitting, not a sprint of an analyst's time." | Send stays greyed: the ruling box is empty; type the ruling again. |

### Act 2: Quality. Reviewed before a pull request exists (4:45-7:45)

| mm:ss | Do | Say | If it stalls |
|---|---|---|---|
| 4:45 | **8.** **Runs** → the top row (Prompt "free-form") is the follow-up; click the row whose Prompt is **design-001** → click the **WARN** badge by Critic verdict. Gates & Review opens on `docs/blueprint-claims-intake.md`: "Gate passed"; Persona reviews blind-reader **pass**, fidelity **pass**, quote-context **skipped**. Open blind-reader **Report**, scroll inside the report box to the RESULT line: "RESULT correct=10 reconciles=0 blocking=0 confusions=1". | "Second pain: quality found late, at pull-request review or in testing. Here review is built in. Reviewer personas read the document. In this replay, the blind reader answers ten questions about it cold and scores ten of ten. The fidelity reviewer checks it says what its sources say. Reports are stored as written." | |
| 5:30 | **9.** Under the run's critic gates: the **WARN**, artifact-critic, tagged **current**, findings at `docs/blueprint-claims-intake.md:12` and `:20`. Type the note "Mechanism mismatch tracked for design-005." → **Acknowledge**. The decision reads "acknowledged · operator · ui". | "The critic names two exact lines. Line 12 assumes the wrong idempotency mechanism; line 20 leaves out a loss type the prototype shows. A second agent read it before a human had to. I can't make a warning disappear. I acknowledge it with a note, and that's on the record: acknowledged, by the operator, from the console. Compare that with reviewer notes in a chat thread, where nobody can later say who waived what." | "Decision refused": say "that one's already recorded" and move on. |
| 6:30 | **10.** Scroll to the top, click the Document picker (a native select), choose `docs/template-spec.md`: an earlier run's WARN tagged **older bytes**, already acknowledged. Point at **Run review**: the command on screen is `maestro --review docs/template-spec.md --runtime claude-cli --model <model>`, and its cost note. | "This warning is from an earlier run, against an older version, and it's still on the record. Reviews run from a terminal with this exact command, and the box states the cost first. The console never spends money on its own." | Behind time: skip this row. |
| 7:00 | **11.** **Milestones** → Design Blueprint → **View diff**. "Changes since run …"; `docs/blueprint-claims-intake.md` **new**, **+40 −0**, tagged "new · untracked" and already expanded: green lines from "# Claims Intake Blueprint". Point at "## 2. Endpoints (REST + OpenAPI 3.1, D-7)" and at "view only · no Submit PR in v1". | "This is what was written, line by line, against the project as it stood: forty new lines. Section 2 already carries the ruling I made three minutes ago. It's view only: no commit, no pull request. Your engineers still decide what merges." | Notice "not a git repository": "the diff needs git, which this laptop doesn't have; on your projects you'd see the lines here." Move on. |

### Act 3: Visibility. Progress from evidence, not a status report (7:45-8:30)

| mm:ss | Do | Say | If it stalls |
|---|---|---|---|
| 7:45 | **12.** **Milestones** → Design Blueprint: "All required artifacts detected." → **Mark complete** → toast "Design Blueprint marked complete · overall 35%". **Dashboard**: **35%**, Current **Build Planning**. | "Third pain: status. The check found the document on its own and unlocked the button. One click, and the number your stakeholders see went from 26 to 35 percent, because a document exists, not because someone typed it into a status deck. No more ninety percent done for three weeks." | Still greyed: don't force it or restart on stage. Say what it would show and go to the close. |

### Close (8:30-10:00, 90 s)

| mm:ss | Do | Say |
|---|---|---|
| 8:30 | **13.** Stay on Dashboard. Stop sharing by 9:45. | "So. Time: a contract draft from your plan and your code in one run, with the open questions sent to you as a recorded item. Quality: every run approved before it starts, read by a critic and reviewers, every waiver on the record. Visibility: progress that moves only when the evidence exists. What you get is an eight-milestone lifecycle, each milestone with exit criteria and artifact checks, and every run approved, reviewed and on the record. We build this product the same way. In the two days before this release we merged eleven changes; the last five each had an independent critic review and a separate QA pass, and that loop caught one critical and three high-severity defects before any reached the main line. Next step: this same flow live, on your own credentials. We expect twenty-five to seventy-five cents for the live segment, measured on Claude Haiku 4.5. Shall we book that session?" |

## 3. Anticipated questions

| Question | One-line answer |
|---|---|
| "What does it cost?" | "Today nothing; it's a replay. Live, a run is a few tens of cents on a fast model, itemised per call from the provider's own token counts. We expect $0.25 to $0.75 for the live segment, measured on Claude Haiku 4.5 (`docs/demo/live-rehearsal-script.md` §5)." |
| "Can it actually block?" | "Yes. With `--critic-blocking` a BLOCK pauses the chain until a person approves or rejects it; our test suite proves it, and on the command line the same flag stops the chain and exits with an error. Today's replay runs the critic in advisory mode with chaining off, so there's no pause to show." |
| "What leaves the machine?" | "In this replay, nothing: a test checks that every browser request goes only to this laptop's console. Live, the prompts and files you select go to the model provider under your own credentials, and the header changes to say exactly that." |
| "What if git isn't installed?" | "The diff screen shows a notice that the project isn't a git repository; everything else works." |
| "How is this different from giving our devs Copilot?" | "Copilot helps one developer write code faster. This governs the work around the code: each run is approved before it starts, a critic and reviewer personas check what it wrote, decisions and waivers are recorded, and progress counts only what exists. Your developers keep their editor tools." |
| "Can our own team run it?" | "Yes. This is the operator console. Your team runs it locally, on your own model credentials, and every approval, decision and review you saw is theirs to make." |

## 4. Presenter notes

| Situation | What to do |
|---|---|
| Cost figures in a "no tokens" demo | Run detail shows Cost $0.30 and the Dashboard Usage card about $2: the fixture's recorded figures, replayed as data; the follow-up run shows Cost $0.07 (also replayed data). Don't point at them; if asked, use the step 5 line. |
| Which model the fixture used | The fixture's past runs ran on `claude-opus-5-5` at $0.20-$0.37 each; that is not the live figure. The review command defaults to the operator's pinned model. Live figures: the "What does it cost?" answer and `docs/demo/live-rehearsal-script.md` §5. |
| Timestamps | Persona review times, Projects "Last opened" and the Launch-card "Last run" all show hours off (MAE-253, open); Dashboard and Runs times are right. Don't read any times aloud. |
| Stale "awaiting input" | After the follow-up, the design-001 run and its critic header still read "awaiting input · 2 questions" while the Inbox shows 0. Ignore; the follow-up run below it is the one that completed. |
| Launch card | The design-001 card reads "Never run" and lists a target file that differs from what the run writes. Don't read either. |
| Step 4 Run detail | Shows Agent data-engineer with Calls "1 research (handoff)" / "2 data-engineer": the built-in read-then-write handoff, not chaining. If asked: "the research agent read, then handed the write to the engineer; that split is fixed, chaining is the switch you saw off." |
| Step 12 Mark complete | It flips the three exit criteria to ✓, including "contracts frozen and signed off", although OQ-4 is still deferred. If asked: "the artifact check gates the button; sign-off is design-005's job and OQ-4 stays open against it." |
| "Live, it's minutes" (step 5) | Rehearsal 1 ran design-001 to completion in 2.5-8.7 min (`docs/demo/live-rehearsal-script.md` §5). Don't promise a tighter figure. |
| The "weeks" side | Ask the client; never answer for them. If they give a figure, repeat theirs, not ours. |
| Ahead of time at 8:30 | 20 s on **Todos & Notes**: three seeded todos, tick **Done** on one, then the "Memory not available" notice: "project memory plugs in when it's installed; here it's off, and the screen says so." |
| Never claim | A live BLOCK pause, reviews started from the console, a pull request: none of them is in the replay. Also never: a speed multiplier, a competitor's name or price, a "clean" security scan (the v4.2.0 verdict was go-with-conditions), or that every e2 change had the full critic-and-QA loop (the QA report covers the last five). |

## 5. Proof points (drop in at the close or in Q&A)

| Say | Backing |
|---|---|
| "Every engagement runs on eight milestones, weighted to 100, each with exit criteria and required-artifact checks." | `docs/milestone-guided-experience-design.md:47-56`; fixture `src/open_maestro/ui/demo/fixture-project/dot-open-maestro/milestones.yaml:12-250` |
| "The blind reader answers ten questions from the document alone; the fidelity reviewer checks it against its sources, recomputes numbers and opens cited code." | `src/open_maestro/review/personas.py:47-57`, `:75-81` |
| "In the two days before v4.2.0 we merged eleven changes to this product." | `docs/findings/e2-gates-review-retrospective-2026-12-03.md:14-26` (#77-#103, merged 2026-12-02 to 12-03) |
| "The last five each had an independent critic review, a fix pass and a QA pass on the real output." | `docs/qa/e2-gates-review-qa-report-2026-12-03.md:7`, `:13-19` |
| "That loop caught one critical and three high-severity defects before merge; none reached the main line." | QA report `:21`; retrospective `:32`; the third HIGH is in the B1.2 review follow-up, commit `ab0f463` (#86) |
| "The release was security-scanned the same day; the one medium finding was fixed before we tagged it." | `docs/security/scan-report-v4.2.0-2026-12-03.md:3`, `:9`; `CHANGELOG.md:30-31`; fix `95cb25d` (#106) precedes release `8ac08ba` |
| "At release, 2,895 automated tests passed, plus 32 browser tests including the ten-step walkthrough." | release commit `8ac08ba` message; `docs/build-plan-e2-gates-review.md:272` |
