# Pre-Blueprint Classifier Layer Build Plan

- **Date:** 2026-12-21
- **Version:** 0.1.2
- **Status:** **Draft — second review response folded in; awaiting third review.** v0.1.0 was adversarially reviewed on 2026-12-21 seated on two models (kimi-k3 and claude-opus-5-5, `maestro --review`, `deep-review` profile); both gates **failed**, and v0.1.1 folded in every finding (disposition in §0.1). The 0.1.1 re-review **failed the gate again on both seats** (fidelity: kimi-k3 PASS with one should-fix, claude-opus-5-5 FAIL with one contradiction and four should-fixes; blind-reader failed on both); v0.1.2 folds those in too. Source: the 2026-12-21 jevai.net discussion; scoped against the M3RFP readout (`/Users/jj/projects/M3RFP/bug-root-causes-2026-12-06.md`).
- **Baseline:** `main` at `2512b6f` (post Pre-demo Verification v1.1.0, `docs/build-plan-pre-demo-verification.md`).
- **Related:** `src/open_maestro/verification.py` (V1 ledger), `src/open_maestro/milestones/playbooks/software-consulting.yaml` (intake/design prompts), `src/open_maestro/config/default_capabilities.yaml` (model catalogue), `src/open_maestro/runtime/openai_sdk.py`

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-21 | First draft: three slices C1–C3, DN-C1..5, exit criteria X-C1..5. |
| 0.1.1 | 2026-12-21 | Review response (both deep-review gates FAILED on 0.1.0). §1 motivation rewritten — 0.1.0 inverted the M3RFP readout's thesis (the readout says the plans are not where the bugs were born; only PMS row 10 is an intake traceability miss and AM row 4 one dual-classed C/E contract row). DN-C4 re-landed: drafts go to a candidates sidecar, not the V1 ledger (schema `extra="forbid"`, `^V-[0-9]+$` id pattern, and `source` is the anchor field). `source:` renamed `origin:` to avoid the collision. X-C1 qualified (only CLI-managed settings live under `.open-maestro/`). design-004 wiring scoped to the two copies that have it. Slice order fixed (design wiring after the pilot go/no-go; C4 added). Structured-output support listed as new work in `runtime/openai_sdk.py`; first-provider confidence disclosed as uncalibrated self-report. Pilot leakage (M3BudgetUpload lineage) disclosed + hold-out added. DN-C2 rationale wording fixed. X-C4 given a wall-clock bound. Jev clarified as exemplar only — no runtime dependency. |
| 0.1.2 | 2026-12-21 | Review response (both deep-review gates FAILED again on 0.1.1 — see §0.1 for the full disposition). DN-C2: `--project-config` precedent corrected — it is print-only; the writer precedent is `--set-prototype-authority`. Threshold bands disambiguated: ≥0.9 pre-accepted for promotion, 0.6≤c<0.9 agent adjudication, <0.6 human (0.9 no longer sits in two bands; the human queue is outside the ≤10 min p50 bound). DN-C4: the sidecar→ledger promotion path is now specified (kind/severity constrained to the ledger's value sets so promotion is identity; `anchor`→`source`; `blocking`/`confidence`/`origin` stay in the sidecar; accepted rows get `promoted_to: V-n`, preserving the DN-C1 provenance link without touching the `extra="forbid"` ledger). Candidate IDs renamed `C-n`→`CL-n` (the old prefix collided with slice names C1–C4). The internal-engineering fork's design-005 exclusion is now stated, with rationale. "Anchor field" wording attributed to the intake-003 prompt. Readout wording corrected ("caught by the client or by Joe, not by a Maestro gate"). X-C4 cost bound given a pricing basis. §0.1 added: per-finding disposition tables and the ratification rule, so review status is auditable. |

## 0.1 Review disposition and ratification

**Ratification rule.** This plan is ratified when one `maestro --review` round (any seat) records PASS on both the fidelity and blind-reader gates of the `deep-review` profile; until then the Status above stays Draft. Corrections are reported by re-running `maestro --review docs/build-plan-pre-blueprint-classifier.md --model <seat>`; reports land under `.open-maestro/reviews/build-plan-pre-blueprint-classifier-<doc-sha>/` and gate records under `.open-maestro/gates`. There is no human owner column by convention: decisions DN-C1..5 are owned by this plan's author and ratified (or rejected) by the seated review.

**Round 1 — v0.1.0, 2026-12-21 (both seats FAILED).** Per-seat 0.1.0 fidelity reports: `.open-maestro/reviews/build-plan-pre-blueprint-classifier-0c9bc2785a6c2ecf/`. Finding themes and where they landed:

| # | Finding (theme) | Raised by | Disposition |
|---|---|---|---|
| R1.1 | §1 inverted the M3RFP readout — it claims the plans *were* where bugs were born; the readout says the opposite | both seats | Fixed in §1 (v0.1.1); re-verified accurate by both 0.1.1 seats |
| R1.2 | Drafts cannot live in the V1 ledger (`extra="forbid"`, `^V-[0-9]+$` ids); the plan had them there | both seats | Fixed: candidates sidecar + intake-003 promotion (DN-C4, v0.1.1); promotion path fully specified in v0.1.2 |
| R1.3 | design-004 wiring claimed all three copies; the fork removed it | both seats | Fixed: scoped to the two copies (X-C5/C4); the fork's design-005 exclusion now stated with rationale (v0.1.2) |
| R1.4 | Structured-output support treated as existing; `runtime/openai_sdk.py` has none | claude-opus-5-5 | Fixed: listed as new work (X-C3/DN-C3, v0.1.1); re-verified accurate by both 0.1.1 seats |
| R1.5 | First-provider confidence presented as calibrated | kimi-k3 | Fixed: disclosed uncalibrated until the pilot measures it (X-C3/DN-C3, v0.1.1) |
| R1.6 | Pilot tuning-on-the-test (M3BudgetUpload shaped the prompts) undisclosed | both seats | Fixed: lineage disclosed + hold-out requirement (DN-C5, v0.1.1) |
| R1.7 | Settings command named `--classifier-config` without a writer precedent; X-C1 originally let classifier output into `.open-maestro/` | claude-opus-5-5 | Fixed: X-C1 qualified (v0.1.1); precedent corrected to `--set-prototype-authority` (v0.1.2) |
| R1.8 | Slice order had design wiring before any measurement; no hold-out | kimi-k3 | Fixed: C4 added after the C3 go/no-go (v0.1.1) |

**Round 2 — v0.1.1, 2026-12-21 (both seats FAILED; fidelity kimi-k3 PASS / claude-opus-5-5 FAIL, blind-reader FAIL on both).** Per-seat reports: `.open-maestro/reviews/build-plan-pre-blueprint-classifier-b4550ad0d8862af5/`.

| # | Finding | Raised by | Disposition |
|---|---|---|---|
| R2.1 | `--project-config` is print-only; DN-C2 cited it as the writer precedent | both seats | Fixed in DN-C2/X-C2 (v0.1.2) |
| R2.2 | Risks table contradicted DN-C2: "the tail routes to agents only when confidence is low" — low confidence routes to the human | claude-opus-5-5 | Fixed: risk row rewritten; human queue placed outside the ≤10 min p50 bound (v0.1.2) |
| R2.3 | Sidecar→ledger promotion unspecified; silently drops `origin: classifier` provenance (ledger enums + `extra="forbid"` forbid the extra fields) | claude-opus-5-5 | Fixed: DN-C4 now specifies the field mapping, ledger-constrained value sets, and the `promoted_to` back-reference (v0.1.2) |
| R2.4 | "Every finding addressed" un-auditable — no finding list, no owners, no correction channel | both seats (blind-reader blocking) | Fixed: this §0.1 (v0.1.2) |
| R2.5 | Threshold bands overlap at 0.9; "become drafts" vs DN-C1 "every output is a draft" | claude-opus-5-5 + kimi-k3 | Fixed: band semantics restated as pre-acceptance (v0.1.2) |
| R2.6 | Candidate ids `C-n` collide with slice names C1–C4 | kimi-k3 | Fixed: renamed `CL-n` (v0.1.2) |
| R2.7 | Fork's design-005 silently excluded | both seats | Fixed: exclusion + rationale stated (v0.1.2) |
| R2.8 | Readout wording drift: "caught at client testing" vs "caught by the client or by Joe" | claude-opus-5-5 | Fixed in §1 (v0.1.2) |
| R2.9 | `<$0.05`/intake cost bound had no pricing basis (pilot runs on a chat LLM, not Jev) | claude-opus-5-5 | Fixed: X-C4 states the pricing basis (v0.1.2) |
| R2.10 | `source` called "the anchor field" as schema fact; the schema has a plain optional `source` string — "anchor" comes from the intake-003 prompt wording | kimi-k3 | Fixed: wording attributed to the intake-003 prompt (v0.1.2) |

Not actionable (recorded for completeness): the 0.1.1 blind-reader blocking items "no owner named" and "who re-reviews" are answered by the ratification rule above; "corrections channel" is the review re-run; same-day version dates are factual; the M3RFP readout path is outside this clone by design (its figures were re-verified against the pre-demo plan's quoting in 0.1.0).

---

## 1. Context and objective

[jevai.net](https://jevai.net/) (Jev) exemplifies a class of models distinct from chat LLMs: **calibrated structured-decision models** — type-safe schema outputs, calibrated confidence scores (RLCD: "epistemically honest probabilities"), built for classify / route / score / extract at ~$0.084/MTok input with free output (figures verified against jevai.net on 2026-12-21). Their own positioning: it complements, never replaces, the LLM ("System 1" automation vs slow reasoning). Jev is the **exemplar of the class only** — this plan takes no runtime dependency on it.

Where the pre-blueprint work actually hurts, per the M3RFP readout: the readout is explicit that **the plans are not where the bugs were born** — 13 of 26 bugs are ordinary implementation defects, and the 10 Class-A fidelity deviations were caught by the client or by Joe, not by a Maestro gate (the remedy for those is post-build, shipped as the pv V3 UI-conformance gate). The readout attributes to the pre-build phases exactly **one traceability miss** (PMS row 10: an intake "verify atomicity" flag never became a task — now covered by the pv V1 ledger) and **one dual-classed contract-ambiguity row** (AM row 4, C+E). What remains is a **volume gap**, not a causation claim: the intake, execution-planning, and design milestones (through design sign-off) are full of high-volume, schema-shaped, repetitive judgments — classify this paragraph, does this row agree with that row, is this story testable, does this coverage matrix have holes — currently paid for at full seated-agent prices.

**Objective.** Add a cheap, confidence-routed classification layer as an **advisory pre-pass** for those judgments: it drafts structured candidates and flags disagreements; the existing registers, skills, and ledgers ratify. It never drafts prose, never decides, and never auto-commits.

**Out of scope (explicit):**
- Any drafting or reasoning task (synthesis quality, architecture verification, mechanism-mismatch detection, contract/story/spec drafting, writing any coverage matrix — the design-004 agent writes the matrix from classifier candidates). The LLM stages keep those.
- Replacing or weakening the adversarial personas. A classifier may pre-route which artifacts need an expensive persona pass; it does not substitute for one.
- Vendor-specific features: Jev's experimental image input, Box, and 262k long context are out of scope until they leave "experimental".
- Auto-commitment of any classifier output anywhere.

## 1.1 Exit criteria

| # | Criterion | How verified |
|---|---|---|
| X-C1 | `maestro classify` emits draft candidates and a run log; every candidate carries `origin: classifier` and a confidence in [0,1]; no classifier output row or prompt writes under `.open-maestro/` — only CLI-managed settings (`classifier.yaml` via `maestro --classifier-config`) live there | `tests/test_classifier.py`; the state-dir lint over the playbook prompts |
| X-C2 | Confidence routing: candidates with confidence ≥0.9 are pre-accepted for promotion at intake-003, 0.6≤c<0.9 queue for agent adjudication, <0.6 go to the human (the human queue sits outside the ≤10 min p50 wall-clock bound); thresholds configurable via `maestro --classifier-config --route-high/--route-low` (stored in `.open-maestro/classifier.yaml`) with defaults 0.9 / 0.6 | pytest on the router with synthetic confidence values; defaults asserted; boundary values 0.9 and 0.6 land in exactly one band each |
| X-C3 | Provider-agnostic: the classifier talks to a defined provider protocol (`classify(schema, items) -> [{fields..., confidence}]`); **new work**: structured-output support in `runtime/openai_sdk.py` (`response_format`/`json_schema`, temperature 0). The first provider's confidence is self-reported and **uncalibrated until the pilot measures it**; a Jev-style RLCD provider slots behind the same protocol later | pytest with a stub provider; the protocol test refuses a provider that cannot return per-item confidence |
| X-C4 | Ground-truth pilot on M3BudgetUpload's completed intake docs (lineage disclosed in DN-C5): kind-classification precision ≥0.85 in the ≥0.9 band, cost per intake <$0.05 priced against the pilot provider's actual billed usage (basis: the first provider is a chat LLM; at Jev-class reference pricing of ~$0.084/MTok input with free output the bound holds trivially, so the pilot reports the measured number either way), adjudication adds ≤10 min p50 to intake wall-clock; plus a hold-out confirmation on the next completed client intake before any production wiring | `docs/qa/classifier-pilot-<date>.md` reports measured precision/cost with the confusion matrix |
| X-C5 | Playbook wiring: intake-001/intake-003 pre-pass across all three copies (C2); design-004 coverage pre-pass + design-005 consistency pre-join across the two copies that ship design-004 (C4, only after the C3 go/no-go). The internal-engineering fork also ships design-005 but is deliberately excluded from C4: its design-005 joins internal artifacts outside the pilot's scope, and the pattern gets the hold-out confirmation before any third copy is wired; every mention stays advisory ("draft", "candidate", "pre-pass") | `tests/test_playbook.py` wiring checks; the state-dir and handoff linters green |

## 2. Decisions

| # | Decision | Rationale |
|---|---|---|
| DN-C1 | **Advisory only.** Every classifier output is a draft tagged `origin: classifier`; the risk-register, decision-register, and verification-ledger skills ratify. Consistent with the pv V1 pattern (agents propose, registers decide). | A reported probability is not correctness. Draft-tagged candidates keep `--verify-ledger` as the structural authority while the classifier advises on kind/severity. Provenance survives promotion in the sidecar's `origin` tag + `promoted_to` back-reference (DN-C4), not in the ledger row. |
| DN-C2 | **Confidence routing** with thresholds 0.9 / 0.6: at or above 0.9 a wrong draft costs only a register cleanup, so the candidate is pre-accepted for promotion; 0.6≤c<0.9 needs agent adjudication; below 0.6 a human decides (outside the ≤10 min p50 bound). Operator-tunable via `maestro --classifier-config --route-high/--route-low` (stored in `.open-maestro/classifier.yaml`; printed like `--project-config`, written like `--set-prototype-authority`). | Thresholds are deliberately conservative because the first provider's confidence is uncalibrated (X-C3); the pilot (C3) measures where they actually sit and may move them. |
| DN-C3 | **Vendor-agnostic provider protocol** (`src/open_maestro/classifier.py`): `classify(schema, items) -> list[{fields..., confidence}]`. First provider: `openai-sdk` with strict structured outputs — including **new** `response_format`/`json_schema`/temperature support in `runtime/openai_sdk.py`. A Jev-style RLCD provider implements the same protocol later. | The pattern is the asset, not the vendor; Jev is v1.14 with a 14-day trial — no client work depends on it until the pilot justifies it. Self-reported LLM confidence is disclosed as uncalibrated until measured. |
| DN-C4 | **Candidates live in documents, not the ledger.** `maestro classify` writes `docs/intake/classifier-<date>.md` (run log, per-item confidence, routing outcome) and appends draft candidates to a sidecar `docs/intake/classifier-candidates.yaml` with its own schema `{id: CL-n, kind, statement, severity, blocking, anchor, confidence, origin: classifier, promoted_to: ""}`; `classify` creates the sidecar, so intake-001 ordering is safe). `kind` and `severity` use the ledger's value sets exactly (`kind` ∈ the ledger categories, `severity` ∈ {high, medium, low}), so promotion never rewrites values. `intake-003` promotes accepted candidates into real `V-n` ledger rows: `anchor` → the ledger row's `source` field, `kind` → `category`, `statement` → `statement`, `severity` → `severity`; `blocking`, `confidence`, and `origin` have no ledger column and stay only in the sidecar, whose `promoted_to` field records the `V-n` id — the provenance link DN-C1 relies on. Promoted rows must then pass `maestro --verify-ledger` before coding. RR-n/OQ-n candidates appear only in the run log. | The V1 ledger schema is `extra="forbid"` with `id ^V-[0-9]+$`; its `source` field is what the intake-003 prompt calls the row's anchor, and its category/severity validators reject values outside their sets — drafts cannot and must not go there. MAE-234: agents never write `.open-maestro/`. |
| DN-C5 | **Ground truth before rollout, with disclosed lineage.** The pilot evaluates on M3BudgetUpload's completed intake artifacts; the readout and playbook lineage mean those artifacts shaped the prompts' origin, so the pilot claim is a *relative precision signal* and production wiring (C4) additionally requires a hold-out confirmation on the next completed client intake. Measured precision/recall per kind, cost, and wall-clock land in `docs/qa/classifier-pilot-<date>.md` with a go/no-go. | Prevents tuning-on-the-test; the lineage is disclosed rather than denied; the ratifier gets a measured decision instead of a vendor claim. |

## 3. Slices and implementation order

### C1 — Classifier core + CLI (S–M)

- **Scope.** `src/open_maestro/classifier.py`: Pydantic `ClassificationCandidate`/result models, the provider protocol, the confidence router, `load_classifier_settings`. **New work in `src/open_maestro/runtime/openai_sdk.py`**: `response_format`/`json_schema`/temperature support so the first provider can demand a strict schema. CLI: `maestro classify <path...>` (segments markdown per heading, runs the intake schema `{kind, blocking, severity, anchor, confidence}`, writes the run log + candidates sidecar per DN-C4); `maestro --classifier-config [--route-high F] [--route-low F]` prints/writes the settings.
- **Tests.** `tests/test_classifier.py`: protocol rejects missing confidence; router banding; settings defaults + invalid YAML; sidecar schema round-trip; CLI exit codes; no state-dir writes beyond the settings command; openai-sdk structured-output request shape.
- **Exit.** X-C1, X-C2, X-C3.

### C2 — Intake pre-pass wiring (S)

- **Scope.** `intake-001`: after reading the PRD, run `maestro classify` on `requirements/*`; the synthesis cites candidates as drafts. `intake-003`: reconcile accepted candidates into the risk register and promote them into `V-n` ledger rows per the DN-C4 field mapping (which then need task/test per V1). All three playbook copies updated; every addition says "draft"/"candidate"/"pre-pass" and names `maestro classify`.
- **Tests.** `tests/test_playbook.py` wiring checks (all three copies); handoff characterization pins updated if picks move; state-dir lint green.
- **Exit.** X-C5 (intake half).

### C3 — Ground-truth pilot + go/no-go (S)

- **Scope.** Run the intake schema over M3BudgetUpload's completed intake artifacts; score against the completed registers (precision/recall per kind, confusion matrix, cost, wall-clock vs the ≤10 min p50 bound). Write `docs/qa/classifier-pilot-<date>.md` with the measured thresholds vs the DN-C2 defaults and a go/no-go: proceed to C4, adjust thresholds and re-pilot, or stop.
- **Tests.** A pytest case pins that the pilot harness runs end-to-end on the fixture (stubbed provider) so the go/no-go is reproducible.
- **Exit.** X-C4.

### C4 — Design-stage wiring + hold-out (S; only on C3 GO)

- **Scope.** `design-004`: classifier extracts FR IDs and story links as candidates; the agent adjudicates gaps and writes the matrix. `design-005`: the cross-artifact consistency pre-join as per-row agreement scoring; the sign-off agent verifies flagged rows only. Wires the **two copies that ship design-004** — the internal-engineering fork is deliberately excluded (it kept design-005 but its joins run over internal artifacts outside the pilot's scope; the pattern only spreads to a third copy after the hold-out validates it). Then the hold-out confirmation on the next completed client intake.
- **Tests.** `tests/test_playbook.py` wiring checks (the two copies); state-dir lint green.
- **Exit.** X-C5 (design half); ratification decision.

## 4. Risks

| Risk | Mitigation |
|---|---|
| A confident wrong draft pollutes registers | DN-C1 draft-tagged candidates + `--verify-ledger` remains the gate for promoted rows + DN-C2 routing (≥0.9 pre-accepted, 0.6≤c<0.9 to agents, <0.6 to the human); the pilot measures real precision before any production wiring |
| Self-reported LLM confidence is not calibrated | Disclosed in X-C3/DN-C3; thresholds start conservative and are recalibrated from pilot precision; the Jev-style provider exists precisely because RLCD trains calibration |
| Scope creep into reasoning tasks ("just let it draft the synthesis") | Explicit out-of-scope list (drafting of any artifact, including matrices); review personas flag reasoning creep; the C3 go/no-go is the gate |
| Pilot data leakage (M3BudgetUpload shaped the prompts' origin) | Disclosed in DN-C5; the pilot claim is bounded to a relative precision signal; C4 requires a hold-out confirmation on a fresh intake |
| Vendor lock-in to an experimental vendor | DN-C3 protocol-first; openai-sdk ships first; Jev only behind the same protocol; Jev's experimental features are out of scope |
| Classifier cost/latency regressions intake wall-clock | X-C4 bounds agent adjudication at ≤10 min p50 and measures it; mid-confidence (0.6≤c<0.9) items route to agents within that bound, while the human queue (<0.6) sits outside it — the pilot measures both queues |
