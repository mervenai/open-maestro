"""One timestamp rule for everything Maestro stores (build plan e2.1 DN-e2.1-3).

Why: the console showed times hours off (MAE-273, MAE-253) because stores mixed
naive local, naive UTC and ``Z`` values, and the browser cannot tell which a
naive value is.
What: new values are written as aware UTC ISO-8601 with ``Z``; local time is
only shown in the browser (or a terminal label). A naive value written before
this rule is read per file, never rewritten: local time for the GateLedger,
prompt history, milestone plan and awaiting batch; UTC for run records.
Test: tests/test_timeutil.py; tests/test_time_tz.py under two non-UTC zones.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal

#: How a stored value without a zone is read (DN-e2.1-3, per file).
NaiveAs = Literal["local", "utc"]


def utc_now() -> datetime:
    """Why: one clock for every new timestamp.
    What: now as an aware UTC datetime, whole seconds.
    Test: utc_now().utcoffset() == timedelta(0) and .microsecond == 0."""
    return datetime.now(UTC).replace(microsecond=0)


def to_utc(value: datetime, naive_as: NaiveAs) -> datetime:
    """Why: a stored naive value must name the instant its writer meant.
    What: *value* as aware UTC; a naive one is read as local time or UTC per
    *naive_as* (local uses the process zone, ``TZ`` included). Raises
    OverflowError for a value with no UTC form; read stored values with
    ``parse_stored``, which never raises.
    Test: under TZ=Pacific/Auckland, to_utc(datetime(2026, 12, 3, 9), "local").hour == 20."""
    if value.tzinfo is None:
        value = value.astimezone() if naive_as == "local" else value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def iso_z(value: datetime | None = None, naive_as: NaiveAs = "utc") -> str:
    """Why: the one written form (MAE-273/AC1).
    What: *value* (default: now) as ``YYYY-MM-DDTHH:MM:SSZ``; a naive value is
    first read per *naive_as*.
    Test: iso_z(datetime(2026, 12, 3, 9, 44, tzinfo=UTC)) == "2026-12-03T09:44:00Z"."""
    moment = utc_now() if value is None else to_utc(value, naive_as)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_stored(value: object, naive_as: NaiveAs) -> datetime | None:
    """Why: MAE-273/AC2: an older stored value is read by its file's rule and
    never raises.
    What: an ISO string (``Z``, offset, naive or date-only) or a datetime/date
    (as YAML loads unquoted values) as aware UTC; None for anything else,
    including a value that has no UTC form (``9999-12-31T23:59:59-05:00``:
    ``astimezone`` raises OverflowError, MAE-280).
    Test: parse_stored("2026-12-03T09:44:00Z", "local").hour == 9; ("soon", "utc") is None."""
    try:
        if isinstance(value, datetime):
            return to_utc(value, naive_as)
        if isinstance(value, date):
            return to_utc(datetime(value.year, value.month, value.day), naive_as)
        if isinstance(value, str) and value:
            return to_utc(datetime.fromisoformat(value), naive_as)
    except (ValueError, OverflowError):
        pass
    return None
