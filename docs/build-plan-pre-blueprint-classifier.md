# Pre-Blueprint Classifier Layer Build Plan

- **Date:** 2026-12-21
- **Version:** 0.1.1
- **Status:** **Draft — review response folded in; awaiting re-review.** v0.1.0 was adversarially reviewed on 2026-12-21 seated on two models (kimi-k3 and claude-opus-5-5, `maestro --review`, `deep-review` profile); both reviews **failed the gate**, and every finding below is addressed in this revision (see the version table). Source: the 2026-12-21 jevai.net discussion; scoped against the M3RFP readout (`/Users/jj/projects/M3RFP/bug-root-causes-2026-12-06.md`).
- **Baseline:** `main` at `2512b6f` (post Pre-demo Verification v1.1.0, `docs/build-plan-pre-demo-verification.md`).
- **Related:** `src/open_maestro/verification.py` (V1 ledger), `src/open_maestro/milestones/playbooks/software-consulting.yaml` (intake/design prompts), `src/open_maestro/config/default_capabilities.yaml` (model catalogue), `src/open_maestro/runtime/openai_sdk.py`

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-21 | First draft: three slices C1–C3, DN-C1..5, exit criteria X-C1..5. |
| 0.1.1 | 2026-12-21 | Review response (both deep-review gates FAILED on 0.1.0). §1 motivation rewritten — 0.1.0 inverted the M3RFP readout's thesis (the readout says the plans are not where the bugs were born; only PMS row 10 is an intake traceability miss and AM row 4 one dual-classed C/E contract row). DN-C4 re-landed: drafts go to a candidates sidecar, not the V1 ledger (schema `extra="forbid"`, `^V-[0-9]+$` id pattern, and `source` is the anchor field). `source:` renamed `origin:` to avoid the collision. X-C1 qualified (only CLI-managed settings live under `.open-maestro/`). design-004 wiring scoped to the two copies that have it. Slice order fixed (design wiring after the pilot go/no-go; C4 added). Structured-output support listed as new work in `runtime/openai_sdk.py`; first-provider confidence disclosed as uncalibrated self-report. Pilot leakage (M3BudgetUpload lineage) disclosed + hold-out added. DN-C2 rationale wording fixed. X-C4 given a wall-clock bound. Jev clarified as exemplar only — no runtime dependency. |

---

## 1. Context and objective

[jevai.net](https://jevai.net/) (Jev) exemplifies a class of models distinct from chat LLMs: **calibrated structured-decision models** — type-safe schema outputs, calibrated confidence scores (RLCD: "epistemically honest probabilities"), built for classify / route / score / extract at ~$0.084/MTok input with free output (figures verified against jevai.net on 2026-12-21). Their own positioning: it complements, never replaces, the LLM ("System 1" automation vs slow reasoning). Jev is the **exemplar of the class only** — this plan takes no runtime dependency on it.

Where the pre-blueprint work actually hurts, per the M3RFP readout: the readout is explicit that **the plans are not where the bugs were born** — 13 of 26 bugs are ordinary implementation defects, and the 10 Class-A fidelity deviations were caught at client testing (the remedy for those is post-build, shipped as the pv V3 UI-conformance gate). The readout attributes to the pre-build phases exactly **one traceability miss** (PMS row 10: an intake "verify atomicity" flag never became a task — now covered by the pv V1 ledger) and **one dual-classed contract-ambiguity row** (AM row 4, C+E). What remains is a **volume gap**, not a causation claim: the intake, execution-planning, and design milestones (through design sign-off) are full of high-volume, schema-shaped, repetitive judgments — classify this paragraph, does this row agree with that row, is this story testable, does this coverage matrix have holes — currently paid for at full seated-agent prices.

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
| X-C2 | Confidence routing: candidates ≥0.9 become drafts automatically, 0.6–0.9 queue for agent adjudication, <0.6 go to the human; thresholds configurable via `maestro --classifier-config --route-high/--route-low` (stored in `.open-maestro/classifier.yaml`) with defaults 0.9 / 0.6 | pytest on the router with synthetic confidence values; defaults asserted |
| X-C3 | Provider-agnostic: the classifier talks to a defined provider protocol (`classify(schema, items) -> [{fields..., confidence}]`); **new work**: structured-output support in `runtime/openai_sdk.py` (`response_format`/`json_schema`, temperature 0). The first provider's confidence is self-reported and **uncalibrated until the pilot measures it**; a Jev-style RLCD provider slots behind the same protocol later | pytest with a stub provider; the protocol test refuses a provider that cannot return per-item confidence |
| X-C4 | Ground-truth pilot on M3BudgetUpload's completed intake docs (lineage disclosed in DN-C5): kind-classification precision ≥0.85 in the ≥0.9 band, cost per intake <$0.05, adjudication adds ≤10 min p50 to intake wall-clock; plus a hold-out confirmation on the next completed client intake before any production wiring | `docs/qa/classifier-pilot-<date>.md` reports measured precision/cost with the confusion matrix |
| X-C5 | Playbook wiring: intake-001/intake-003 pre-pass across all three copies (C2); design-004 coverage pre-pass + design-005 consistency pre-join across the two copies that ship design-004 (C4, only after the C3 go/no-go); every mention stays advisory ("draft", "candidate", "pre-pass") | `tests/test_playbook.py` wiring checks; the state-dir and handoff linters green |

## 2. Decisions

| # | Decision | Rationale |
|---|---|---|
| DN-C1 | **Advisory only.** Every classifier output is a draft tagged `origin: classifier`; the risk-register, decision-register, and verification-ledger skills ratify. Consistent with the pv V1 pattern (agents propose, registers decide). | A reported probability is not correctness. Draft-tagged candidates keep `--verify-ledger` as the structural authority while the classifier advises on kind/severity. |
| DN-C2 | **Confidence routing** with thresholds 0.9 / 0.6: at or above 0.9 a wrong draft costs only a register cleanup, so auto-draft; 0.6–0.9 needs agent adjudication; below 0.6 a human decides. Operator-tunable via `maestro --classifier-config --route-high/--route-low` (stored in `.open-maestro/classifier.yaml`, written by that command like `--project-config`). | Thresholds are deliberately conservative because the first provider's confidence is uncalibrated (X-C3); the pilot (C3) measures where they actually sit and may move them. |
| DN-C3 | **Vendor-agnostic provider protocol** (`src/open_maestro/classifier.py`): `classify(schema, items) -> list[{fields..., confidence}]`. First provider: `openai-sdk` with strict structured outputs — including **new** `response_format`/`json_schema`/temperature support in `runtime/openai_sdk.py`. A Jev-style RLCD provider implements the same protocol later. | The pattern is the asset, not the vendor; Jev is v1.14 with a 14-day trial — no client work depends on it until the pilot justifies it. Self-reported LLM confidence is disclosed as uncalibrated until measured. |
| DN-C4 | **Candidates live in documents, not the ledger.** `maestro classify` writes `docs/intake/classifier-<date>.md` (run log, per-item confidence, routing outcome) and appends draft candidates to a sidecar `docs/intake/classifier-candidates.yaml` with its own schema (`{id: C-n, kind, statement, severity, blocking, anchor, confidence, origin: classifier}`; `classify` creates the sidecar, so intake-001 ordering is safe). `intake-003` promotes accepted candidates into real `V-n` ledger rows, which must then pass `maestro --verify-ledger` before coding. RR-n/OQ-n candidates appear only in the run log. | The V1 ledger schema is `extra="forbid"` with `id ^V-[0-9]+$` and `source` as the anchor field — drafts cannot and must not go there. MAE-234: agents never write `.open-maestro/`. |
| DN-C5 | **Ground truth before rollout, with disclosed lineage.** The pilot evaluates on M3BudgetUpload's completed intake artifacts; the readout and playbook lineage mean those artifacts shaped the prompts' origin, so the pilot claim is a *relative precision signal* and production wiring (C4) additionally requires a hold-out confirmation on the next completed client intake. Measured precision/recall per kind, cost, and wall-clock land in `docs/qa/classifier-pilot-<date>.md` with a go/no-go. | Prevents tuning-on-the-test; the lineage is disclosed rather than denied; the ratifier gets a measured decision instead of a vendor claim. |

## 3. Slices and implementation order

### C1 — Classifier core + CLI (S–M)

- **Scope.** `src/open_maestro/classifier.py`: Pydantic `ClassificationCandidate`/result models, the provider protocol, the confidence router, `load_classifier_settings`. **New work in `src/open_maestro/runtime/openai_sdk.py`**: `response_format`/`json_schema`/temperature support so the first provider can demand a strict schema. CLI: `maestro classify <path...>` (segments markdown per heading, runs the intake schema `{kind, blocking, severity, anchor, confidence}`, writes the run log + candidates sidecar per DN-C4); `maestro --classifier-config [--route-high F] [--route-low F]` prints/writes the settings.
- **Tests.** `tests/test_classifier.py`: protocol rejects missing confidence; router banding; settings defaults + invalid YAML; sidecar schema round-trip; CLI exit codes; no state-dir writes beyond the settings command; openai-sdk structured-output request shape.
- **Exit.** X-C1, X-C2, X-C3.

### C2 — Intake pre-pass wiring (S)

- **Scope.** `intake-001`: after reading the PRD, run `maestro classify` on `requirements/*`; the synthesis cites candidates as drafts. `intake-003`: reconcile accepted candidates into the risk register and promote them into `V-n` ledger rows (which then need task/test per V1). All three playbook copies updated; every addition says "draft"/"candidate"/"pre-pass" and names `maestro classify`.
- **Tests.** `tests/test_playbook.py` wiring checks (all three copies); handoff characterization pins updated if picks move; state-dir lint green.
- **Exit.** X-C5 (intake half).

### C3 — Ground-truth pilot + go/no-go (S)

- **Scope.** Run the intake schema over M3BudgetUpload's completed intake artifacts; score against the completed registers (precision/recall per kind, confusion matrix, cost, wall-clock vs the ≤10 min p50 bound). Write `docs/qa/classifier-pilot-<date>.md` with the measured thresholds vs the DN-C2 defaults and a go/no-go: proceed to C4, adjust thresholds and re-pilot, or stop.
- **Tests.** A pytest case pins that the pilot harness runs end-to-end on the fixture (stubbed provider) so the go/no-go is reproducible.
- **Exit.** X-C4.

### C4 — Design-stage wiring + hold-out (S; only on C3 GO)

- **Scope.** `design-004`: classifier extracts FR IDs and story links as candidates; the agent adjudicates gaps and writes the matrix. `design-005`: the cross-artifact consistency pre-join as per-row agreement scoring; the sign-off agent verifies flagged rows only. Wires the **two copies that ship design-004** (the internal-engineering fork removed it by design). Then the hold-out confirmation on the next completed client intake.
- **Tests.** `tests/test_playbook.py` wiring checks (the two copies); state-dir lint green.
- **Exit.** X-C5 (design half); ratification decision.

## 4. Risks

| Risk | Mitigation |
|---|---|
| A confident wrong draft pollutes registers | DN-C1 draft-tagged candidates + `--verify-ledger` remains the gate for promoted rows + DN-C2 routing (0.6–0.9 to agents, <0.6 to the human); the pilot measures real precision before any production wiring |
| Self-reported LLM confidence is not calibrated | Disclosed in X-C3/DN-C3; thresholds start conservative and are recalibrated from pilot precision; the Jev-style provider exists precisely because RLCD trains calibration |
| Scope creep into reasoning tasks ("just let it draft the synthesis") | Explicit out-of-scope list (drafting of any artifact, including matrices); review personas flag reasoning creep; the C3 go/no-go is the gate |
| Pilot data leakage (M3BudgetUpload shaped the prompts' origin) | Disclosed in DN-C5; the pilot claim is bounded to a relative precision signal; C4 requires a hold-out confirmation on a fresh intake |
| Vendor lock-in to an experimental vendor | DN-C3 protocol-first; openai-sdk ships first; Jev only behind the same protocol; Jev's experimental features are out of scope |
| Classifier cost/latency regressions intake wall-clock | X-C4 bounds adjudication at ≤10 min p50 and measures it; the tail routes to agents only when confidence is low |
