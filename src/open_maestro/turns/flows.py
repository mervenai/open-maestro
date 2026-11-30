"""Turn dialogues written against ``OperatorIO`` primitives (MAE-111).

The playbook-input loop (moved from ``interactive._ask_playbook_inputs``) and
the awaiting-input rulings handshake. Repo clarification lives in
``turns.repo_clarify``. A front end implements only the primitives; the
dialogue, its notices and its side effects (stored defaults, the marker) are
shared.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import yaml

from open_maestro.awaiting_input import AwaitingInputBatch, format_answers_message
from open_maestro.awaiting_input import clear as clear_awaiting_input
from open_maestro.milestones import apply_input_answers
from open_maestro.milestones.playbook import PromptTemplate
from open_maestro.turns.io import OperatorCancelled, OperatorIO, esc_as_none, playbook_input_key
from open_maestro.turns.models import ConversationState


def _prompt_inputs_file(project_root: Path) -> Path:
    """Per-project store for playbook input answers (defaults on later runs)."""
    return project_root / ".open-maestro" / "prompt_inputs.yaml"


def _load_prompt_inputs(project_root: Path) -> dict[str, dict[str, str]]:
    """Why/What: stored answers {prompt_id: {name: answer}}; {} when missing
    or unreadable. Test: a garbage yaml file loads as {}."""
    store_path = _prompt_inputs_file(project_root)
    if not store_path.exists():
        return {}
    try:
        data = yaml.safe_load(store_path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(prompt_id): {str(name): str(val) for name, val in answers.items()}
        for prompt_id, answers in data.items()
        if isinstance(answers, dict)
    }


#: Public name for the console's Launch cards (MAE-123).
load_prompt_inputs = _load_prompt_inputs


def _save_prompt_inputs(project_root: Path, store: dict[str, dict[str, str]]) -> None:
    """Why: the REPL and the console both write this file (R-2); a reader must
    never see half of it.
    What: persist the stored answers (sorted yaml) via temp file + rename.
    Test: save then _load_prompt_inputs round-trips; no temp file is left."""
    store_path = _prompt_inputs_file(project_root)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".prompt_inputs.", suffix=".tmp", dir=store_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(yaml.safe_dump(store, sort_keys=True))
        os.replace(tmp, store_path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def remember_prompt_inputs(
    project_root: Path,
    prompt_id: str,
    inputs: list[dict[str, str]],
    answers: dict[str, str],
) -> dict[str, str]:
    """Why: the console's Launch form pre-supplies playbook inputs (MAE-123);
    they must be remembered like REPL answers without losing a concurrent
    REPL write (R-2).
    What: the effective answers for the declared ``inputs``: a non-blank given
    answer, else the stored one, else blank (``apply_input_answers`` then
    uses the template default). New non-blank answers are merged into the
    store as re-read just before saving, atomically. Undeclared names are dropped.
    Test: stored {"client": "Acme"}, answers {} -> {"client": "Acme"} and no
    write; answers {"client": "Beta"} -> "Beta" saved.
    """
    names = [name for item in inputs if (name := item.get("name", ""))]
    given = {name: str(answers.get(name, "")).strip() for name in names}
    stored = _load_prompt_inputs(project_root).get(prompt_id, {})
    effective = {name: given[name] or stored.get(name, "") for name in names}
    fresh = {name: value for name, value in given.items() if value}
    if any(stored.get(name) != value for name, value in fresh.items()):
        store = _load_prompt_inputs(project_root)
        store[prompt_id] = {**store.get(prompt_id, {}), **fresh}
        _save_prompt_inputs(project_root, store)
    return effective


async def ask_playbook_inputs(
    io: OperatorIO,
    project_root: Path,
    prompt_id: str,
    template: PromptTemplate | None,
    prompt_text: str,
) -> str:
    """Ask the prompt's declared follow-up questions and substitute answers.

    Templates may declare ``inputs`` (name + question). Each question is one
    ``io.text`` (key ``playbook.input:<prompt_id>:<name>``) and the answers
    replace the matching ``{name}`` tokens in the prompt text. Non-blank
    answers are remembered per project (``.open-maestro/prompt_inputs.yaml``)
    and offered as defaults on later runs — a repeated prompt must not park
    silently on a question whose answer is already known. A stored default can
    be replaced by typing a new value; clearing it means editing the yaml.
    Prompts without inputs pass through unchanged. Esc (``None``) on any
    question raises ``OperatorCancelled``: the turn is cancelled.
    """
    if template is None or not template.inputs:
        return prompt_text
    store = _load_prompt_inputs(project_root)
    stored = store.get(prompt_id, {})
    if stored:
        await io.notify(
            "info",
            f"\n[maestro] INPUT NEEDED: {len(template.inputs)} question(s) for "
            f"'{prompt_id}' — stored defaults in [brackets]; Enter keeps them.",
        )
    else:
        await io.notify(
            "info",
            f"\n[maestro] INPUT NEEDED: {len(template.inputs)} question(s) for "
            f"'{prompt_id}'. This session is waiting for your answer.",
        )
    answers: dict[str, str] = {}
    for item in template.inputs:
        name = item.get("name", "")
        if not name:
            continue
        default = stored.get(name, "")
        answer = await esc_as_none(
            io.text(playbook_input_key(prompt_id, name), item.get("question", name), default)
        )
        if answer is None:
            raise OperatorCancelled(f"playbook input '{name}' cancelled")
        answer = answer.strip()
        if not answer and default:
            answer = default
        answers[name] = answer
    new_stored = {
        name: answers[name]
        for item in template.inputs
        if (name := item.get("name", "")) and answers.get(name)
    }
    if new_stored != stored or (new_stored and prompt_id not in store):
        store[prompt_id] = new_stored
        _save_prompt_inputs(project_root, store)
    captured = ", ".join(f"{k}={v}" if v else f"{k}=(blank)" for k, v in answers.items())
    await io.notify("info", f"[Inputs captured] {captured}")
    return apply_input_answers(prompt_text, template.inputs, answers)


async def collect_rulings(
    io: OperatorIO, project_root: Path, batch: AwaitingInputBatch, state: ConversationState
) -> bool:
    """Why: an agent that ended its turn with questions waits for the lead's
    rulings; they go back into the same backend session as the next turn.
    What: asks ``io.rulings``; on answers, clears the marker under
    *project_root* and queues the rulings in ``state.pending_user_message``.
    Esc (``None``) postpones: the marker stays. Returns True when queued.
    Test: a stub answering {"Q1": "yes"} clears the marker and queues a message.
    """
    answers = await esc_as_none(io.rulings(batch))
    if answers is None:
        return False
    clear_awaiting_input(project_root)
    state.pending_user_message = format_answers_message(batch, answers)
    return True
