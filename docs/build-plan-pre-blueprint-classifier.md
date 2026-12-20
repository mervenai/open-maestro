# Pre-Blueprint Classifier Layer Build Plan

- **Date:** 2026-12-21
- **Version:** 0.1.0
- **Status:** **Draft — awaiting ratification.** Adversarial review in progress (seated on kimi-k3 and claude-opus-5-5, 2026-12-21). Source: the 2026-12-21 jevai.net discussion; scoped from the M3RFP bug readout (`/Users/jj/projects/M3RFP/bug-root-causes-2026-12-06.md`).
- **Baseline:** `main` at `2512b6f` (post Pre-demo Verification v1.1.0, `docs/build-plan-pre-demo-verification.md`).
- **Related:** `src/open_maestro/verification.py` (V1 ledger), `src/open_maestro/milestones/playbooks/software-consulting.yaml` (intake/design prompts), `src/open_maestro/config/default_capabilities.yaml` (model catalogue)

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-21 | First draft: three slices C1–C3, DN-C1..5, exit criteria X-C1..5. |

---

## 1. Context and objective

[jevai.net](https://jevai.net/) (Jev) exemplifies a class of models distinct from chat LLMs: **calibrated structured-decision models** — type-safe schema outputs, calibrated confidence scores (RLCD: "epistemically honest probabilities"), built for classify / route / score / extract at ~$0.084/MTok input with free output. Their own positioning: it complements, never replaces, the LLM ("System 1" automation vs slow reasoning).

The pre-blueprint stages (`intake-001..004`, `plan-001..002`, `design-001..005` in `software-consulting.yaml`) are full of high-volume, schema-shaped, repetitive judgments currently paid for at full seated-agent prices — and the M3RFP failures cluster exactly there: contract ambiguities shipped unresolved, verify-X flags dropped, miscategorized risks, cross-artifact inconsistencies. The M3RFP readout's Class A+C bugs (11 of 26) are classification/extraction failures, not reasoning failures.

**Objective.** Add a cheap, calibrated, confidence-routed classification layer as an **advisory pre-pass** for the pre-blueprint stages: it drafts structured rows and flags disagreements; the existing registers, skills, and ledgers ratify. It never drafts prose, never decides, and never auto-commits.

**Out of scope (explicit):**
- Any drafting or reasoning task (synthesis quality, architecture verification, mechanism-mismatch detection, contract/story/spec drafting). The LLM stages keep those.
- Replacing or weakening the adversarial personas (blind-reader, fidelity, quote-context, ui-conformance). A classifier may pre-route which artifacts need an expensive persona pass; it does not substitute for one.
- Vendor-specific features: Jev's experimental image input, Box, and 262k long context are out of scope until they leave "experimental".
- Auto-commitment of any classifier output anywhere.

## 1.1 Exit criteria

| # | Criterion | How verified |
|---|---|---|
| X-C1 | `maestro classify` emits draft ledger candidates and a run log; every output row carries `source: classifier` and a confidence in [0,1]; nothing writes under `.open-maestro/` | `tests/test_classifier.py`; the state-dir lint over the playbook prompts |
| X-C2 | Confidence routing: rows ≥0.9 become drafts automatically, 0.6–0.9 queue for agent adjudication, <0.6 go to the human; thresholds configurable via `.open-maestro/classifier.yaml` with the stated defaults | pytest on the router with synthetic confidence values; defaults asserted |
| X-C3 | Provider-agnostic: the classifier talks to a defined provider protocol (schema + confidence); the first provider is the existing `openai-sdk` runtime with a strict structured-output schema; a Jev-style RLCD provider slots behind the same protocol | pytest with a stub provider; the protocol test refuses a provider that cannot return per-item confidence |
| X-C4 | Ground-truth pilot on M3BudgetUpload's completed intake docs: kind-classification precision ≥0.85 in the ≥0.9 band, cost per intake <$0.05, adjudication-only delta to intake wall-clock | `docs/qa/classifier-pilot-<date>.md` reports measured precision/cost with the confusion matrix |
| X-C5 | Playbook wiring exists for intake-001/intake-003 (pre-pass), design-004 (coverage matrix), design-005 (consistency pre-join) across all three playbook copies; every mention stays advisory ("draft", "candidate", "pre-pass") | `tests/test_playbook.py` wiring checks; the state-dir and handoff linters green |

## 2. Decisions

| # | Decision | Rationale |
|---|---|---|
| DN-C1 | **Advisory only.** Every classifier output is a draft tagged `source: classifier`; the risk-register, decision-register, and verification-ledger skills ratify. Consistent with the pv V1 pattern (agents propose, registers decide). | A calibrated probability is not correctness (Jev's own FAQ). Draft-tagged rows keep `--verify-ledger` as the structural authority while the classifier advises on kind/severity. |
| DN-C2 | **Confidence routing** with thresholds 0.9 / 0.6 (operator-tunable in `.open-maestro/classifier.yaml`, written by the CLI like `project.yaml`). | Below 0.9 a wrong draft costs a register cleanup; above 0.6 an agent pass is still cheaper than a human. The pilot (C3) measures where these thresholds actually sit and may move them. |
| DN-C3 | **Vendor-agnostic provider protocol** (`src/open_maestro/classifier.py`): `classify(schema, items) -> list[{fields..., confidence}]`. First provider: `openai-sdk` strict structured outputs (no new vendor dependency, works offline of Jev). A Jev-style RLCD provider implements the same protocol later. | The pattern is the asset, not the vendor; Jev is v1.14 with a 14-day trial — no client work depends on it until the pilot justifies it. |
| DN-C4 | **Outputs land in documents, not state.** Draft `V-n`/`RR-n`/`OQ-n` candidates extend `docs/intake/verification-ledger.yaml` (carrying `source` and `confidence`); every run writes `docs/intake/classifier-<date>.md` with per-item confidence and the routing outcome. | MAE-234: agents never write `.open-maestro/`; the ledger is already the V1-validated home for verify-X rows. |
| DN-C5 | **Ground truth before rollout.** The pilot evaluates on M3BudgetUpload's completed intake artifacts (never used to tune prompts), reports precision/recall per kind, cost, and wall-clock delta; a go/no-go (extend to design-004/005 wiring, or stop) records in `docs/qa/classifier-pilot-<date>.md`. | Prevents tuning-on-the-test and gives the ratifier a measured decision instead of a vendor claim. |

## 3. Slices and implementation order

### C1 — Classifier core + CLI (S)

- **Scope.** `src/open_maestro/classifier.py`: Pydantic `ClassificationItem`/`ClassificationResult`, the provider protocol, an `openai-sdk` provider (strict JSON schema, temperature 0, per-item confidence required), the confidence router, `load_classifier_settings` (`.open-maestro/classifier.yaml`, defaults 0.9/0.6). CLI: `maestro classify <path...>` segments inputs (markdown per-heading), runs the intake schema `{kind, blocking, severity, anchor, confidence}`, appends draft rows to `docs/intake/verification-ledger.yaml`, and writes `docs/intake/classifier-<date>.md`.
- **Tests.** `tests/test_classifier.py`: protocol rejects missing confidence; router banding; settings defaults + invalid YAML; ledger append keeps `source`/`confidence`; CLI exit codes (0 with drafts, 1 nothing to write); no state-dir writes.
- **Exit.** X-C1, X-C2, X-C3.

### C2 — Playbook pre-pass wiring (S)

- **Scope.** `intake-001` and `intake-003`: after reading the PRD, run `maestro classify` on `requirements/*` and reconcile drafts into the synthesis/risk register. `design-004`: emit the FR↔story coverage matrix as a classifier pre-pass, agent adjudicates gaps only. `design-005`: run the cross-artifact consistency pre-join as per-row agreement scoring; the sign-off agent verifies flagged rows. All three playbook copies updated; every addition says "draft"/"candidate"/"pre-pass" and names `maestro classify`.
- **Tests.** `tests/test_playbook.py` wiring checks (all three copies); handoff characterization pins updated if picks move; state-dir lint green.
- **Exit.** X-C5 (part), foundation for X-C4.

### C3 — Ground-truth pilot + go/no-go (S)

- **Scope.** Run the intake schema over M3BudgetUpload's completed intake artifacts; score against the completed registers (precision/recall per kind, confusion matrix, cost, wall-clock). Write `docs/qa/classifier-pilot-<date>.md` with the measured thresholds vs the DN-C2 defaults and a go/no-go: extend to production wiring, adjust thresholds, or stop.
- **Tests.** The pilot report is a doc; a pytest case pins that the pilot harness runs end-to-end on the fixture (stubbed provider) so the go/no-go is reproducible.
- **Exit.** X-C4, X-C5; ratification decision.

## 4. Risks

| Risk | Mitigation |
|---|---|
| Calibration ≠ correctness; a confident wrong draft pollutes registers | DN-C1 drafts + `--verify-ledger` structure + DN-C2 routing; the pilot measures real precision before any production wiring |
| Scope creep into reasoning tasks ("just let it draft the synthesis") | Explicit out-of-scope list; review personas flag reasoning creep; the C3 go/no-go is the gate |
| Vendor lock-in to an experimental vendor | DN-C3 protocol-first; the openai-sdk provider ships first; Jev only behind the same protocol |
| Ground-truth leakage (prompts tuned on the evaluated docs) | C3 evaluates only on M3BudgetUpload artifacts; prompts are frozen before the pilot runs |
| Classifier cost/latency regressions intake wall-clock | DN-C2 routes the tail to agents only when confidence is low; the pilot measures the adjudication-only delta (X-C4) |
