# REPL turn golden files

These files are a characterization snapshot of the interactive REPL turn path
(`run_interactive` in `src/open_maestro/interactive.py`). They were recorded
before the per-turn logic moves into `TurnService` (MAE-110; design doc
`docs/ui-operator-console-design-2026-11-26.md` §11 Phase 0 and §12).

**These goldens must remain green and unchanged through Phase 0.** If an
extraction PR changes one, that is a behaviour change. Justify it in the PR or
fix the regression. **MAE-113 will extend the test to assert `runs/*.yaml`**
once REPL turns write run records.

Produced by `tests/test_interactive_golden.py`:

| File | What it pins |
|---|---|
| `transcript.txt` | stdout + stderr of the session: banner, milestone status, `/next`, playbook input question, both turns, `[session: …]` lines, milestone-advance message |
| `prompt_history.yaml` | `.open-maestro/prompt_history.yaml` after the playbook turn |
| `milestone_statuses.yaml` | epic/milestone statuses after the run (`intake-discovery` → `in_progress`) |
| `sessions.yaml` | session records in `.open-maestro/sessions/`; wall-clock fields dropped |
| `runtime_calls.yaml` | each fake-runtime call: method (`run_with_hooks` / `resume`), session id, model |

Normalisation: ANSI codes are stripped, the tmp project path becomes
`<PROJECT>`, and timestamps, dates, UUIDs and durations are masked.

## Regenerating

```sh
GOLDEN_UPDATE=1 uv run pytest -q tests/test_interactive_golden.py
git diff tests/golden/interactive/   # review every changed line
```

Regenerate only for an intended behaviour change, and say why in the PR.
The test refuses `GOLDEN_UPDATE` when `CI` is set (MAE-145), so CI never rewrites goldens.

## Behaviour pinned as-is (not endorsed)

- A playbook prompt queued by `/next` is recorded with
  `prompt_title: <prompt_id>`, not its title. `_resolve_suggested_prompt`
  resets the `selected_title` popped from `pending_prompts` to `None`.
- A playbook prompt with an `artifact_target` and a read-only `agent_hint`
  runs as a handoff: read-only agent first, then a writer agent.
