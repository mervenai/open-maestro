# Pre-Demo Verification & UI Conformance Build Plan

- **Date:** 2026-12-11
- **Version:** 1.1.0
- **Status:** **Delivered (2026-12-11).** Source: `/Users/jj/projects/M3RFP/bug-root-causes-2026-12-06.md` (26 bugs across ActivityMonitor, IntelInvoiceCoding, PMS2DR), scoped to safeguards 1–4. Safeguard 5 (fixture-data realism & scope-cut hygiene) is **descoped**. All four slices merged (V1 #140 `d512234`, V2 #141 `dbdf050`, V3 #142 `154957b`, V4 #143 `b45828d`); X-PV-1..6 MET; MAE-317..320 Done.
- **Baseline:** `main` at `79f54d8` (v4.4.0).
- **Epic / stories:** MAE-317 (V1), MAE-318 (V2), MAE-319 (V3), MAE-320 (V4).
- **Related:** `src/open_maestro/milestones/playbooks/software-consulting.yaml` (prompt deck), `src/open_maestro/milestones/playbook.py` (`apply_input_answers`, `artifact_producers`), `src/open_maestro/review/personas.py` (review personas), `src/open_maestro/review/gate.py` (`PROFILES`), `src/open_maestro/review/blueprint.py` (staged persona runner, `GATE_PROFILE = "deep-review"`), `src/open_maestro/milestones/detector.py` (artifact/exit-criteria detection)

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-11 | First draft: four slices V1–V4, DN-PV-1..5, exit criteria X-PV-1..6. |
| 1.0.0 | 2026-12-11 | **Ratified.** MAE-317..320 filed. Correction to DN-PV-2 after reading `tests/test_skills_state_dir_lint.py` (MAE-234): agent prompts are **forbidden** from writing `.open-maestro/`, so the verification ledger lives at **`docs/intake/verification-ledger.yaml`** (agent-writable doc artifact) and `verification.py` reads it from there; no agent step ever writes `.open-maestro/verification.yaml`. Merge titles start `feat(pv-V<n>)` / `fix(pv-V<n>)` / `docs(pv)` and name the story ID. **V1 merged** (PR #140, `d512234`; MAE-317 Done). **V2 merged** (PR #141, `dbdf050`; MAE-318 Done). **V3 merged** (PR #142, `154957b`; MAE-319 Done; `impl-006` uses integer `order: 6` after the security scan since `PromptTemplate.order` is an `int`). **V4 merged** (PR #143, `b45828d`; MAE-320 Done) — plan Delivered. |

---

## 1. Context and objective

The M3RFP bug readout found that 13/26 bugs were implementation defects and 10/26 were design-fidelity deviations — all caught by the client or by Joe, none by a Maestro gate. The systemic causes in Maestro's playbook:

1. **No built-UI-vs-prototype check before client exposure.** `impl-000` lists template-spec vs prototype divergences *before* coding, but nothing compares the *rendered* screen against the prototype or the M3 common components afterwards. Existing personas audit documents only.
2. **Intake/design "verify X" flags never become tested tasks.** PMS row 10 (atomic save) was flagged at intake and specified in D-14/§1017, but had no build task or test. AM's TZ-ENTITY-1 was in the plan and still shipped UTC grouping.
3. **Client demos run before QA.** In all three projects `demo-delivery` (`demo-001` script, `demo-002` dry-run) ran while `qa-integration` (`qa-001..004`) was `not_started`. `demo-002` only writes notes; it gates on no executed tests.
4. **The same Class-B defects recur.** Programmatic state changes skip validation/commit, multi-row saves lack transactions, dates group in UTC instead of entity-local, server errors get swallowed behind overlays, and long text/button widths break layouts.

**Objective.** Close those four gaps inside Maestro's existing playbook and review machinery, so a UI epic cannot reach a client demo without (a) a verification ledger with no orphaned risks, (b) a per-screen conformance map + rendered screenshots, and (c) an executed smoke pass — or an explicit, recorded operator waiver. Without a waiver, the missing evidence is visible on the milestone as unverified/failing, never silently passed.

**Out of scope (descoped / deferred):**
- Fixture-data realism and scope-cut hygiene (safeguard 5).
- Pixel-perfect image-diff scoring (visual comparison is by a seated review persona against reference frames, not an SSIM threshold engine).
- Changes to the three existing document-gating personas (`deep-review` profile: blind-reader, fidelity, quote-context).
- Applying these rules retroactively to closed epics; existing projects opt in by refreshing `.open-maestro/playbook.yaml` (or running a project init/upgrade command).

## 1.1 Exit criteria

| # | Criterion | How verified |
|---|---|---|
| X-PV-1 | Every intake/design risk or "verify X" flag in the verification ledger maps to a build task and a named test; an orphan blocks `build-005` bundle approval and `impl-000` kickoff | Unit test of the ledger validator on a fixture with 1 orphan (`verify_atomic_save`) and 1 covered risk (`verify_tz_grouping`); CLI exit code 1 on orphan, 0 when complete |
| X-PV-2 | A UI bundle produces a screen-by-screen conformance map naming the prototype frame, the M3 common component (or "custom — flagged"), deliberate divergences with `D-n`/`CR-n` IDs, and a screenshot per state; missing evidence leaves the milestone unverified or waived | Fixture project with 2 screens; detector marks the implementation artifact unverified when one screenshot is missing; passes when all 4 states exist |
| X-PV-3 | The `ui-conformance` review persona runs isolated (no author notes, no ledger history) against a rendered screenshot + DOM snapshot + element map, returns the standard `RESULT blockers=<n> should_fix=<n> missing_components=<n>` line, and does **not** alter the `deep-review` doc gate | Unit test of `PROFILES["ui-conformance"]`, RESULT parsing, staging exclusions (MAE-158); existing `test_review.py` and `demo-walkthrough.spec.ts` unchanged and green |
| X-PV-4 | `demo-002` refuses a "ready" verdict unless `docs/qa/{epic_id}-smoke-report.md` passes on the current build, or the milestone notes record an explicit operator waiver ("Pre-QA demo") | Playbook dry-run on two fixture projects: (1) smoke report passing → `demo-002` proceeds; (2) absent report → stops unless waiver recorded, then stamps "Pre-QA demo" in `demo-003` handoff |
| X-PV-5 | The implementation critic and QA prompts carry the five Class-B check rules (programmatic validation/commit, atomic batch writes, timezone grouping, error fidelity + overlays, layout/wrapping/widths + M3 micro-standards) | Snapshot/golden test of the critic prompt and `qa-001`/`qa-002` templates; E2E checklist snippet generated by `qa-002` includes the M3 micro-standard assertions |
| X-PV-6 | Defaults unchanged for non-UI epics; goldens, OpenAPI and `schema.d.ts` drift checks, Vitest, Playwright demo walkthrough green | Full CI green; existing playbook tests updated deliberately with diff review |

## 2. Decisions

| # | Decision | Rationale |
|---|---|---|
| DN-PV-1 | **Project governance lives in `.open-maestro/project.yaml`**, loaded by a small `src/open_maestro/project_config.py`: `prototype_authority: binding \| vision` (default `binding` for UI projects), `common_components: [...]` (names/imports the project treats as standard), `prototype_frames: <dir>` (reference images/specs). Playbook prompts read it via `_default_context` in `milestones/playbook.py:103`. | `prompt_inputs.yaml` is for per-run template variables, not standing project rules. A single typed file gives both prompts and Python gates one source of truth; defaulting to `binding` prevents an IIC-style R-18/R-19 "prototype = vision" silent downgrade. |
| DN-PV-2 | **Verification ledger lives at `docs/intake/verification-ledger.yaml`** (agent-writable doc artifact, companion to the risk register): rows `{id: V-n, source, category, statement, severity, task, test, status}`. Created at `intake-003` and amended at `design-005`. Validated by `verification.py` (exposed via `maestro --verify-ledger`) and called from the playbook prompts + critic. No agent step ever writes `.open-maestro/`. | MAE-234 (`tests/test_skills_state_dir_lint.py`) denies agents writes to `.open-maestro/`; keeping the ledger under `docs/` means prompts write it with ordinary file tools and Python reads it directly, with zero state-dir violations. Categories (`transaction`, `timezone`, `state-sync`, `perf`, `contract`, `ui`) map directly to the Class-B checklist. |
| DN-PV-3 | **UI conformance is a separate review profile** (`PROFILES["ui-conformance"] = ["ui-conformance"]`), run per UI screen bundle and consolidated in `docs/ui-conformance-{epic_id}.md`. It does **not** join `deep-review`. | Doc gates stay cheap and compatible with the console's ReviewCommand and the demo fixture. UI bundles opt in by `tags: [build, frontend]` / screen presence, so backend-only epics pay zero overhead. |
| DN-PV-4 | **Blocking semantics = hard gate for `demo-delivery`, visible-unverified for implementation.** `demo-002` stops unless smoke + conformance are green or an operator records a waiver in milestone notes (same pattern as critic-gate acknowledgement). Inside `implementation`, missing evidence marks exit criteria unverified rather than blocking local work. | Clients never receive an unlabelled pre-QA build, while engineers keep working locally before smoke tests are written. |
| DN-PV-5 | **Screenshots are captured by the project's own E2E runner first (Playwright), falling back to Playwright MCP if configured.** The conformance step writes PNGs under `docs/ui-conformance/<feature>/<screen>-<state>.png` and checks dimensions/state markers. | Deterministic, reproducible in CI, and matches how the three client projects already test; Playwright MCP (`security/policy.py:324`) is the fallback for projects without a Playwright harness yet. |

## 3. Slices and implementation order

### V1 — Verification ledger and Class-B checklist (lands first; prompts + validator, no UI changes)

- **Scope.** New `src/open_maestro/verification.py` (Pydantic model, YAML load/save, `validate` checking every `V-n` has a non-empty `task` present in `docs/build-plan*.md` / bundles and a `test` reference whose file/case exists in the repo); CLI flag `maestro --verify-ledger` (reads `docs/intake/verification-ledger.yaml` under cwd; exit 0 clean, exit 1 on orphan/missing test, exit 2 on malformed YAML). Update `skills/universal/process/code-review-standards/SKILL.md` (which `code-critic` loads) and `agents/code-critic.md` with the five Class-B rules:
  1. Programmatic form/grid updates must run the same validation and commit path as manual input (`onValueChanged`, revalidate, `stopEditing`).
  2. Multi-row writes must name their transaction boundary and carry a rollback test unless an approved decision specifies partial saves.
  3. Date/chart grouping must name its timezone source (`entity-local` vs `UTC`) and test a midnight boundary.
  4. Error handlers must preserve server validation detail (no silent 500/generic toast); toasts/dropdowns check overlay stacking (`z-index` vs overlay container).
  5. Layout checks: long unbroken tokens wrap, button/column min-widths fit labels + padding, shared heights come from one rule, and icon-only buttons have tooltips (M3 micro-standards).
- **Playbook (`software-consulting.yaml`).** `intake-003` writes `docs/intake/verification-ledger.yaml` alongside the risk register; `design-005` amends that file in `docs/intake/` (adding design-phase `verify X` flags — never `.open-maestro/`). `build-001` and `build-005` refuse orphan `V-n` rows (and run `maestro --verify-ledger` when available); `impl-000` names the ledger IDs its bundle covers and refuses to start if its entry rows are untested/unplanned; `qa-001`/`qa-002` must map at least one test per `transaction`/`timezone`/`state-sync` ledger row; `qa-002` generates a shared `m3-ui-checklist` E2E helper (tooltip presence, button order per template-spec, shared input states).
- **Tests.** `tests/test_verification.py` (orphan detection, unknown task/test rejection, CRLF/quoting safety, CLI exit codes); `tests/test_playbook.py` updated for the new prompt rules; a critic test asserting all five rules are present in the skill and agent file.
- **Exit.** X-PV-1, X-PV-5.

### V2 — Project governance config (`prototype_authority`)

- **Scope.** `src/open_maestro/project_config.py`: `ProjectConfig` (`prototype_authority`, `common_components`, `prototype_frames`), safe read/write (`0600` not required — no secrets, but atomic write via the `fsutil` pattern), defaults `binding` + empty lists. `milestones/playbook.py` injects `prototype_authority` and `common_components` into prompt context. Add an `--init`-time / project-onboarding prompt (or `maestro config project`) so a new UI project sets the authority explicitly with the client at intake.
- **Playbook.** `impl-000` and `design-003` read `prototype_authority`: when `binding`, any unlisted template-spec-vs-prototype divergence blocks coding; when `vision`, divergences require an explicit `D-n` recorded in the decision register — never silently assumed.
- **Tests.** `tests/test_project_config.py` (defaults, invalid authority rejected, atomic write); `tests/test_playbook.py` context interpolation.
- **Exit.** Foundation for X-PV-2/X-PV-3 (IIC R-18/R-19 failure mode closed).

### V3 — UI conformance step and `ui-conformance` persona

- **Scope.**
  - Add `PERSONAS["ui-conformance"]` in `src/open_maestro/review/personas.py`: adversarial screen audit against the prototype frame image, the element-to-component map, and the DOM snapshot; checks missing/wrong common components, state gaps (empty/loading/error/long-text/narrow), and visual deviations; ends with `RESULT blockers=<n> should_fix=<n> missing_components=<n>`.
  - Add `"ui-conformance": ["ui-conformance"]` to `PROFILES` in `src/open_maestro/review/gate.py`; wire a runner (extending `review/blueprint.py`'s staged runner or a sibling `review/ui_screen.py`) that stages the project copy **and** the screenshot/frames (MAE-158 exclusions preserved).
  - Add a step to `implementation` (`impl-006`, order 5.5 before `impl-005` security scan, and referenced from `build-005` bundle entry gates): produce `docs/ui-conformance-{epic_id}.md` + `docs/ui-conformance/<feature>/*.png` and seat the persona; non-UI epics skip with `not applicable: no screens`.
  - Record the persona report under `.open-maestro/reviews/` like existing reviews so the console's Reviews list shows it without new routes.
- **Console check.** Verify `GatesReview.tsx` / `ReviewsList.tsx` render a single-persona `ui-conformance` report cleanly; no change to `ReviewCommand.tsx` (which stays for the three doc personas) unless its hardcoded cost note breaks — keep doc-only.
- **Tests.** `tests/test_review_ui_conformance.py` (RESULT contract, staging guard excludes `.open-maestro/gates`, backend epic skips, missing screenshot → unverified in `test_milestones.py`); Vitest for `ReviewsList` with a single-persona row; `demo-walkthrough.spec.ts` unchanged.
- **Exit.** X-PV-2, X-PV-3.

### V4 — Pre-demo smoke gate and waiver flow

- **Scope.**
  - Playbook: add `qa-000` (order 0 of `qa-integration`, or a standalone pre-demo step run on demand): execute a minimal Playwright smoke suite against the deployed/demo build (main flow + validation errors + auth + one atomic-save/rollback case where applicable), writing `docs/qa/{epic_id}-smoke-report.md` with commit SHA, environment URL, pass/fail counts.
  - Gate `demo-002`: before marking the dry-run ready, check the smoke report exists and matches the deployed commit, and `docs/ui-conformance-{epic_id}.md` exists (or is waived). On failure/absence, `demo-002` stops and asks the lead via `.open-maestro/awaiting-input.yaml` whether to (a) run the smoke pass now, or (b) proceed as a **Pre-QA demo** with a recorded waiver.
  - `demo-003` handoff stamps **"Pre-QA demo — not UAT-tested"** when waived, and lists open ledger risks by ID.
- **Console.** Surface the smoke/waiver status on the demo-delivery milestone card (or milestone notes — reuse existing notes/mechanism; only add UI if the existing notes are insufficient, keeping OpenAPI drift in mind).
- **Tests.** `tests/test_playbook.py` dry-runs for both paths (green smoke → ready; missing smoke + no waiver → blocked; missing smoke + waiver → proceeds and handoff carries the Pre-QA banner); if a route changes, OpenAPI + `schema.d.ts` regenerated and `test_api_contract_e2.py` green.
- **Exit.** X-PV-4, X-PV-6.

## 4. Sequencing and sizing

1. **V1 (M)** — biggest immediate bug reduction per line of code; unblocks V2/V4.
2. **V2 (S)** — small config loader; can run parallel to V1 in a separate worktree, but V3 depends on both.
3. **V3 (M–L)** — new persona + screenshot workflow; the only slice needing design iteration with Joe on what counts as a "prototype frame".
4. **V4 (S–M)** — playbook gating + smoke step; lands after V1 and V3 so it can check both smoke and conformance evidence.

Merge order: V1 → V2 → V3 → V4. One branch per slice (`feat/pv-V<n>-<slug>`), one PR, squash merge with the project trailer (`Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`), merge title starting `feat(pv-V<n>)` and naming the story, CI green. Stories: **MAE-317** (V1), **MAE-318** (V2), **MAE-319** (V3), **MAE-320** (V4).

## 5. Risks

| Risk | Mitigation |
|---|---|
| Conformance step slows every UI bundle | Run once per *bundle* (not per story) over the screens the bundle touched; backend bundles skip automatically |
| No exported prototype frames in a project | Element-to-component map + DOM/state checks still run; the persona flags "no reference frame — visual diff not verified" rather than passing silently |
| Playbook golden churn in `tests/test_playbook.py` | Update goldens in V1/V3/V4 with explicit review; keep `deep-review` untouched so existing doc gates and the demo walkthrough do not break |
| Agents rubber-stamp `test:` strings in the ledger | `verification validate` checks the referenced test path/case exists in the repo, not just that a string is non-empty |
| Waiver becomes the default habit | `demo-003` stamps the build "Pre-QA demo" and lists the waived items; the milestone's unverified count stays non-zero until a real smoke pass runs |
