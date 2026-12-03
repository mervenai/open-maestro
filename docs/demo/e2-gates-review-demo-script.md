# Client demo: 10-minute scripted walkthrough (operator console)

- **Story:** MAE-130 (demo-001); e2 slice B4.2 (build plan `docs/build-plan-e2-gates-review.md` §3.4, exit criteria X-1/X-2/X-11)
- **Audience:** a prospective client, presented by one operator, screen-shared or side-by-side
- **Runtime:** the scripted demo (`maestro --ui --demo`) — a recorded run replayed at speed. **No tokens, no network, no cost.** The banner says so on every page; say it aloud once.
- **Build required:** a checkout of `main` at or after PR #103 (or a release ≥ 4.2.0 once shipped, OQ-e2-6). The released 4.1.0 wheel has no Gates & Review screen or artifact diff, so steps 8-9 cannot be shown on it; `main` still reports 4.1.0 until 4.2.0 ships.
- **Companion:** for a *live* run on real credentials (second meeting, ~$0.25-0.75 on Haiku), use `docs/demo/live-rehearsal-script.md` instead.

## 1. Pre-flight (T-10 minutes)

| # | Check | How | Pass |
|---|---|---|---|
| 1 | Build has e2 | A build from `main` at/after PR #103 (or ≥ 4.2.0); `maestro --version` alone cannot tell | Gates & Review exists in the sidebar |
| 2 | SPA built (source checkout) | `scripts/build_ui.sh` | `/` shows the console, not the fallback page |
| 3 | git installed | `git --version` | Step 9 shows a real diff; without git it degrades to a notice (§3) |
| 4 | Browser | Window **≥ 1440 px** wide, zoom 100%, notifications off | Tables render without horizontal scroll |
| 5 | Console started | `maestro --ui --demo` | Prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` and opens a tab |

The token works **once**. Open the printed URL, keep the tab, never reload it from a new window's address bar. To restart the demo, stop the console (Ctrl+C) and start it again — the replay is deterministic.

## 2. The script (10:00)

### Act A — Where the project stands (0:00-2:15)

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| 1 | 0:00 | **Projects** → the Acme row (Design Blueprint, 26%, "live" badge) → **Open**. Point at the banner. | "This is Maestro's operator console. What you're about to see is a scripted replay of a real governed run — the banner is honest about that: no tokens are being spent. The same screens run live on your own credentials, and we can do that together afterwards." | Blank page: the SPA isn't built (pre-flight 2). |
| 2 | 0:30 | **Dashboard**. Point at 26% ("26 of 100 weight done"), Current: Design Blueprint, Next: Build Planning, the active blocker, Usage. | "One screen answers the client's first question — where are we — and the percentage isn't typed in by anyone. It moves when evidence exists. You'll see it move before we finish." | |
| 3 | 1:15 | **Milestones**. Scroll the 8 columns: two complete, Design Blueprint current, the "staging DB access" blocker on the milestone it holds up, with an owner. | "Every engagement is a sequence of milestones, each with the documents that prove it. Blockers sit on the milestone they hold up, with an owner — not in someone's head." | |

### Act B — A governed run (2:15-5:15)

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| 4 | 2:15 | **Launch** → **design-001** ("Draft data and API contract"). Point at the remembered inputs, then the confirm sheet: agent, model, runtime `scripted`, Chain **off**, permission mode. **Launch**. | "Work starts here, and nothing starts without this sheet: which agent, which model, what it's allowed to touch — approved before a single file is written. Inputs are remembered per project, so a re-run is one click." | |
| 5 | 3:00 | **Run detail** streams the log. Let it run; point at the live lines. The critic returns **WARN**. | "While it works you see every step as it happens. And when the work lands, a second agent reviews it before it's accepted — that's the WARN. WARN means usable, with notes. It doesn't block; it *records*." | Run finishes fast: that's the replay; the same stream is live on a real run. |
| 6 | 4:00 | The **Inbox** badge lights: 2 pending. Open **Inbox**. | "When the agent needs a decision, it doesn't guess and it doesn't block a chat window — the question waits here." | |
| 7 | 4:20 | **Rule** question 1: "REST with OpenAPI 3.1; GraphQL is out of scope for v1." **Defer** question 2. **Send as next turn**. | "Decisions are rulings, recorded with the run, and the follow-up continues the same session. Deferred questions stay visible — nothing evaporates." | |

### Act C — Gates and evidence (5:15-7:45) — the e2 centerpiece

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| 8 | 5:15 | **Runs** → the design-001 run → click the **WARN** verdict badge. It opens **Gates & Review** on the blueprint. Walk top to bottom: gate verdict **passed**; persona reviews (blind-reader **pass**, fidelity **pass**, quote-context **skipped**); open the blind-reader **Report** ("RESULT correct=10 reconciles=0 blocking=0 confusions=1"); the run's critic gate: WARN, artifact-critic, findings at `blueprint-claims-intake.md:12` and `:20`, marked **current**. Type a note — "Mechanism mismatch tracked for design-005." — and click **Acknowledge**. Then switch the document picker to the template spec: the past design-003 run's WARN, tagged **older bytes**, already acknowledged. Point at the **Run review** box with its copyable command and cost note. Click **Reviews** (the middle view, between Gates & review and Artifacts): the stored reviews, the blueprint's tagged **current**. | "Every critic verdict becomes a gate you can account for. Independent persona reviews — a blind reader and a fidelity checker (a third, quote-context, is skipped on this document) — read this document and their reports are stored, not summarised away. This warning names two exact lines. I can't make it disappear; I can only *acknowledge* it, with a note, and that decision is recorded as acknowledged, by the operator, from the console. Here's one from an earlier run, judged against older bytes, still on the record. And reviews themselves are run from the command line with the exact command shown here, with its cost — the console never spends money silently. The Reviews tab keeps every review of every version. One more thing, and I want to be straight about it: there's an optional blocking mode that pauses a chain on a BLOCK until a person approves. This replay runs with chain off and the critic advisory, so you will not see a pause here. That pause is proven in our automated tests, and with the blocking flag the one-shot command line stops at a BLOCK and exits 1." | The badge isn't a link on an old build: pre-flight 1. |
| 9 | 6:45 | **Milestones** → Design Blueprint → **View diff**. The Artifact diff opens: "Changes since run <id>", `docs/blueprint-claims-intake.md` **new · +40 −0** — expand it, green lines from "# Claims Intake Blueprint". Point at the unchanged contract below. | "This is exactly what the run wrote, line by line, against the project as it was before the milestone's first run — not a summary, the actual diff. It's view-only: nothing is committed or submitted for you. Review happens here; the decision to merge stays with your engineers." | "Not a git repository" notice: the demo machine has no git — say "the diff needs git; on any normal project this is what you see" and move on. |

### Act D — Completion and close (7:45-10:00)

| # | Time | Do | Say | If it stalls |
|---|---|---|---|---|
| 10 | 7:45 | **Milestones** → Design Blueprint: "All required artifacts detected." → **Mark complete** → toast "Design Blueprint marked complete · overall 35%". **Dashboard**: **35%**, Current: Build Planning. | "The milestone knew which documents prove it done, found them on its own, and only then unlocked the button. One click — and the client view moved from 26 to 35 percent, because a document exists, not because someone typed a number." | Button locked: the run didn't write the artifact — restart the demo (§1). |
| 11 | 8:30 | **Todos & Notes**. Show the seeded todos, mark one done. Point at the Notes panel's "Memory not available" notice. | "Housekeeping lives beside the milestones — the same todos the command line uses. Project memory plugs in when it's installed; in this replay it's off, and the screen says so instead of failing." | |
| 12 | 9:00 | Stop sharing. Close. | "What you saw: every run recorded, every verdict a gate, every decision with a name on it, and progress that only moves on evidence. This replay cost nothing; the same flow runs live on your own credentials — a real prompt on a real model costs about the price of a coffee, and we can run it now or send you the recording. Next on the roadmap: a client portal on this same milestone data — read-only progress, decisions and documents for your stakeholders." | If they want live now: `docs/demo/live-rehearsal-script.md`, pre-flight §2 there. |

## 3. Presenter notes

| Situation | What to say or do |
|---|---|
| **"Is this real?"** | "The screens and the data flow are the product; the run is a recording so the demo costs nothing and never fails on stage. The live version is the same console with a model behind it — here's the one-command difference." |
| **Blocking critic** | The demo forces chain off (the Launch sheet's Chain row reads "off: one agent, one runtime") and the critic gate off (`critic_mode` is `off` in `GET /api/project`; no screen shows it). Never claim blocking is on. The pause-on-BLOCK is proven in `tests/test_ui_critic_gate.py` (a console run pauses on a `critic.gate` card) and the one-shot CLI exit 1 (`tests/test_cli.py`); say exactly that. |
| **Cost questions** | Scripted demo: $0, no network. Live on Claude Haiku: ~$0.25-0.75 for a 2-5 minute run, itemised per call from the provider's own counts (see the live script §5). |
| **Step 9 without git** | The Artifacts view shows a "not a git repository" notice by design (MAE-134/AC2) — an error would be a bug, the notice is the feature. |
| **Window < 1440 px** | Some tables scroll horizontally (known, D-35). Resize before Act B; don't apologise mid-run. |
| **Reloaded tab / lost token** | The URL token is single-use. Restart the console for a fresh link. |

## 4. What this demo deliberately does not show

- **Live blocking pause** — proven in pytest, not in the replay (the demo's critic is advisory by design).
- **Console-triggered reviews** — reviews are read-only in the console (DN-e2-7); the copyable `maestro --review` command is shown instead, with its cost note.
- **Client portal, hosted dashboard** — roadmap items (Phases 3-4); name them only in the close.
