# Before the pull request: approve, answer, verify (10-minute client demo)

- **Who reads this:** the presenter only. Audience: a prospective client's CPO, head of engineering or delivery lead, who wants approvals *before* code is written rather than a stack of pull requests after it. One presenter, screen-share, **10:00 hard stop**.
- **Build:** v4.2.0 as installed: `~/.open-maestro/venv/bin/maestro --version` prints `maestro 4.2.0`. The wheel ships the console; there is nothing to build.
- **Runtime:** `~/.open-maestro/venv/bin/maestro --ui --demo` replays a recorded run on a throw-away copy of the fictional "Acme Claims Portal (demo)". No model is called, no tokens are spent, and every replay is identical. Say so aloud once (step 1).
- **Ground truth:** every label and number below is asserted in `ui/e2e/demo-walkthrough.spec.ts` (steps 01-10) or comes from `src/open_maestro/ui/demo/` (story MAE-130, demo-001).
- **Next meeting:** a live run on the client's own credentials follows `docs/demo/live-rehearsal-script.md`.

## 1. Pre-flight (T-10 minutes)

| # | Check | How | Pass |
|---|---|---|---|
| 1 | Version | `~/.open-maestro/venv/bin/maestro --version` | `maestro 4.2.0` |
| 2 | git | `git --version` | A version prints (step 11's diff needs it) |
| 3 | Browser | Chrome, window **≥ 1440 px**, zoom 100%, notifications off. Share the **window**, not a tab. | Run detail tables fit with no sideways scroll (D-35) |
| 4 | Console | `~/.open-maestro/venv/bin/maestro --ui --demo` in a spare terminal | Prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` and opens a tab on Dashboard with the banner "Scripted runtime · no tokens used · fixture project" |
| 5 | Clean state | Nothing clicked since start | Dashboard: Overall **26%**, Inbox pending **0** |

The token is single-use. Reloading that tab is fine (the session cookie survives), but never open the printed URL a second time: another browser or a private window cannot get in. To reset, press Ctrl+C and start again; the replay is the same every time.

## 2. Run sheet

### Act A: where the project stands (0:00-2:00)

| mm:ss | Do | Say | If it stalls |
|---|---|---|---|
| 0:00 | **1.** Dashboard is open. Point at the banner, then the header line "Runs locally with your credentials. Nothing leaves this machine." | "A head of product put it to us this way: a pull request is too late. By then you're down to the code, and the team is buried in diffs. He wanted something on the left-hand side of the page. That's the next ten minutes. One honest note first: this is a recorded run, replayed on my laptop. No model is called and no tokens are spent. The screens are the product, and the same flow runs live on your own credentials." | A fallback page instead of the console: you started a different `maestro`; use the venv path. |
| 0:45 | **2.** **Projects**: point at the "Acme Claims Portal (demo)" row, Design Blueprint, 26%. Do not click Open (it opens a second tab). Click **Dashboard**: Overall **26%**, "20 of 100 weight done · Design Blueprint at 40%"; Current **Design Blueprint**, "Next: Build Planning"; Active blockers **1**, "on build-planning"; Inbox pending **0**. | "Every engagement is a weighted list of milestones. This one is about a quarter done. Nobody typed in that 26 percent; it's computed from the milestone plan, and you'll see it move when the evidence lands. One blocker, and no questions waiting on anyone." | |
| 1:20 | **3.** **Milestones**: 8 columns, 2 completed, Design Blueprint current. On Build Planning, the blocker "Client has not confirmed staging DB access (owner: Acme IT)". On Design Blueprint, the Artifact check "1 required artifact missing: docs/blueprint\*.md" and **Mark complete** greyed out. | "Blockers sit on the milestone they hold up, with an owner. That one's on Acme IT. And this milestone can't be closed on anyone's say-so. It needs a blueprint document, and there isn't one yet. Let's have the agent write it." | |

### Act B: a governed run, approve before code, answer the agent (2:00-4:45)

| mm:ss | Do | Say | If it stalls |
|---|---|---|---|
| 2:00 | **4.** **Launch** → **Select design-001** ("Draft data and API contract"). Inputs "Claims intake modernisation" and "acme-claims-api", each tagged "remembered answer". Confirm launch: "Your approval before any code is written."; Agent research; Runtime `scripted`; Chain "off: one agent, one runtime"; Permission mode auto. Click **Launch**. | "This is the left-hand side. Before anything is written you see the prompt, the agent, the model and runtime, whether it may bring in other agents, and its permissions, and a person approves it. The inputs were remembered from last time, so a re-run is one click." | |
| 2:45 | **5.** **Run detail** streams for about 15 s: reads of the execution plan and `IntakeController.cs`, a Write of `docs/blueprint-claims-intake.md`, then a WARN line. Status "awaiting input"; Critic verdict **WARN**. | While it streams: "Every tool call shows up as it happens. It's reading the execution plan and the client's existing controller code before it writes anything." On WARN: "A second agent, a critic, has read the result. WARN means usable, with notes. We'll come back to it." | Asked about the Cost row: "that's what the original recorded run cost; the replay bills nothing." |
| 3:20 | **6.** The sidebar **Inbox** badge shows 2. Open **Inbox**: question 1, REST with OpenAPI 3.1 or the GraphQL gateway; question 2, where uploads wait for the virus scan. Point at "Agent recommends" and "What it blocks". | "The agent reached two decisions only the client can make. It didn't guess, and it didn't hold up a chat window. It asked, with a recommendation and what each answer blocks." | |
| 3:50 | **7.** Question 1 → **Rule**, replace the text with "REST with OpenAPI 3.1; GraphQL is out of scope for v1." Question 2 → **Defer**. **Send as next turn**. The follow-up run finishes in about 6 s; Inbox goes back to 0. Point at the Result: "Recorded the OQ-3 ruling as D-7 …". | "I'll rule on the first and park the second. The answer goes back into the same agent session, so it carries on with full context. It has written my ruling down as decision D-7, and the deferred question stays open against sign-off. A decision on the record, before a line of code." | Send stays greyed: the ruling box is empty; type the ruling again. |

### Act C: evidence, gates, reviews, diff, progress (4:45-8:30)

| mm:ss | Do | Say | If it stalls |
|---|---|---|---|
| 4:45 | **8.** **Runs** → the row whose Prompt is **design-001** (the top row is the follow-up) → click the **WARN** badge by Critic verdict. Gates & Review opens on `docs/blueprint-claims-intake.md`: "Gate passed"; Persona reviews blind-reader **pass**, fidelity **pass**, quote-context **skipped**. Open blind-reader **Report**: "RESULT correct=10 reconciles=0 blocking=0 confusions=1". | "Every verdict lands here as a gate. Separately, reviewer personas read the document. A blind reader answers ten questions about it cold, and it got all ten. A fidelity reviewer checks that it says what its sources say. The third is skipped on this document. The reports are stored as written, not summarised away." | |
| 5:30 | **9.** Under the run's critic gates: gate 1 **WARN**, artifact-critic, tagged **current**, findings at `docs/blueprint-claims-intake.md:12` and `:20`. Type the note "Mechanism mismatch tracked for design-005." → **Acknowledge**. The decision reads "acknowledged · operator · ui". | "The critic names two exact lines. Line 12 assumes the wrong idempotency mechanism, and line 20 leaves out a loss type the prototype shows. I can't make a warning disappear. I can acknowledge it with a note, and that decision is recorded: acknowledged, by the operator, from the console. And to be straight with you: there's a blocking mode where a BLOCK pauses the chain until a person approves or rejects it. This replay runs the critic in advisory mode with chaining off, so you won't see a pause today. The pause is covered by our test suite, and on the command line the same flag stops the chain and exits with an error." | "Decision refused": say "that one's already recorded" and move on. |
| 6:30 | **10.** Document picker → `docs/template-spec.md`: an earlier run's WARN tagged **older bytes**, already acknowledged. Point at **Run review**: the `maestro --review docs/template-spec.md` command and its cost note. | "This warning is from an earlier run, judged against an older version of the document, and it's still on the record. Reviews run from a terminal with this exact command, and the box tells you what that costs before you run it. The console never spends money on its own." | Behind time: skip this row. |
| 7:00 | **11.** **Milestones** → Design Blueprint → **View diff**. "Changes since run …"; `docs/blueprint-claims-intake.md` **new**, **+40 −0**; expand it: green lines from "# Claims Intake Blueprint". Point at "## 2. Endpoints (REST + OpenAPI 3.1, D-7)" and at "view only · no Submit PR in v1". | "This is exactly what the agent wrote, line by line, against the project as it stood before this milestone started. Section 2 already carries the ruling I made three minutes ago. It's view only: nothing is committed and no pull request is opened for you. Your engineers still decide what merges." | Notice "not a git repository": "the diff needs git, which this laptop doesn't have; on your projects you'd see the lines here." Move on. |
| 7:45 | **12.** **Milestones** → Design Blueprint: "All required artifacts detected." → **Mark complete** → toast "Design Blueprint marked complete · overall 35%". **Dashboard**: **35%**, Current **Build Planning**. | "The blueprint exists now. The check found it on its own and unlocked the button. One click, and the number your stakeholders see went from 26 to 35 percent, because a document exists, not because someone typed it in." | Still greyed: don't force it or restart on stage. Say what it would show and go to the close. |

### Close (8:30-10:00, 90 s)

| mm:ss | Do | Say |
|---|---|---|
| 8:30 | **13.** Stay on Dashboard. Stop sharing by 9:45. | "So: the run was approved before it touched anything. The agent's questions came to a person and became recorded decisions. A critic and two reviewers left evidence you can audit line by line. And progress moved only when the document existed. For next time, I'd suggest we run this same flow live, on your own credentials. A run like this costs roughly twenty-five to seventy-five cents in model fees on Claude Haiku, itemised per call. After that, the roadmap is a client portal on this same milestone data, so your stakeholders see progress, decisions and documents without opening the console. Shall we book the live session?" |

## 3. Anticipated questions

| Question | One-line answer |
|---|---|
| "What does it cost?" | "Today nothing; it's a replay. Live on Claude Haiku, a run like this is about $0.25 to $0.75, itemised per call from the provider's own token counts." |
| "Can it actually block?" | "Yes. With `--critic-blocking` a BLOCK pauses the chain until a person approves or rejects; our test suite proves it, and the one-shot command line exits 1. Today's replay runs the critic advisory, so I can't show the pause." |
| "What leaves the machine?" | "In this replay, nothing: a test checks that every browser request goes only to this laptop's console. Live, the prompts and files you select go to the model provider under your own credentials, and the header changes to say exactly that." |
| "What if git isn't installed?" | "The diff screen shows a notice that the project isn't a git repository; everything else works." |

## 4. Presenter notes

| Situation | What to do |
|---|---|
| Cost figures in a "no tokens" demo | Run detail shows Cost $0.30 and the Dashboard Usage card about $2: the fixture's recorded figures, replayed as data. Don't point at them; if asked, use the step 5 line. |
| Review timestamps | Persona review times show hours off (MAE-253, open). Don't read times aloud. |
| Ahead of time at 8:30 | 20 s on **Todos & Notes**: three seeded todos, tick **Done** on one, then the "Memory not available" notice: "project memory plugs in when it's installed; here it's off, and the screen says so." |
| Never claim | A live BLOCK pause, reviews started from the console, a pull request. None of them is in the replay. |

## 5. What's different since the last deck (returning prospects only)

- **Decisions on the record:** a critic warning is acknowledged or overridden with a note, never silently dismissed.
- **Persona ledger:** blind-reader and fidelity reviews are stored per document version, tagged current or stale.
- **Artifact diff:** what each milestone's runs wrote, line by line, view only.
- **Todos & Notes, and hardened git:** the diff never runs commands a repository configures and never reaches the network.
