"""Follow-up attribution (e3 S4, DN-e3.6, MAE-295).

Split out of ``ui/runs.py`` (at its 800-line limit) so the Inbox route and
``RunManager.start_follow_up`` share one rule: a follow-up's spend counts
under its source run's epic and milestone.
"""

from __future__ import annotations

from open_maestro.turns.models import Attribution
from open_maestro.turns.records import RunRecord, RunRecordStore


def attribution_of(source_id: str, record: RunRecord) -> Attribution:
    """Why: DN-e3.6: one place builds a follow-up's attribution from its source.
    What: ``Attribution(source_id, record.epic_id, record.milestone_id)``; the
    id asked for, never the YAML's ``id`` (records are untrusted); a
    follow-up of a follow-up inherits transitively (the first one's own ids).
    Test: tests/test_ui_followup.py (follow-up of a follow-up keeps the milestone).
    """
    return Attribution(source_id, record.epic_id, record.milestone_id)


def attribution_for(records: RunRecordStore, source_id: str | None) -> Attribution | None:
    """Why: the Inbox resolves the source run before building the reply's request.
    What: the source record's ``Attribution``; None when there is no source id
    (a REPL-sourced batch) or no readable record for it.
    Test: tests/test_ui_awaiting.py (attribution; no source -> unattributed).
    """
    if not source_id:
        return None
    try:
        record = records.get(source_id)
    except ValueError:
        return None
    return None if record is None else attribution_of(source_id, record)
