"""The timestamp helper (e2.1 S4, MAE-273/AC1-2, MAE-253/AC1; DN-e2.1-3)."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from open_maestro.timeutil import iso_z, parse_stored, to_utc, utc_now

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")


@pytest.fixture
def auckland(pin_tz: Callable[[str], None]) -> None:
    """Why/What: a zone 13 h ahead of UTC in December (NZDT). Test: fixture."""
    pin_tz("Pacific/Auckland")


def test_utc_now_is_aware_utc_whole_seconds() -> None:
    now = utc_now()
    assert now.utcoffset() == timedelta(0) and now.microsecond == 0
    assert abs((now - datetime.now(UTC)).total_seconds()) < 2


def test_iso_z_writes_utc_with_z(auckland: None) -> None:
    assert iso_z(datetime(2026, 12, 3, 9, 44, 0, 123, tzinfo=UTC)) == "2026-12-03T09:44:00Z"
    ten = timezone(timedelta(hours=10))
    assert iso_z(datetime(2026, 12, 3, 19, 44, tzinfo=ten)) == "2026-12-03T09:44:00Z"
    assert iso_z(datetime(2026, 12, 3, 9, 44)) == "2026-12-03T09:44:00Z"  # naive: UTC by default
    assert iso_z(datetime(2026, 12, 3, 22, 44), naive_as="local") == "2026-12-03T09:44:00Z"
    now = iso_z()
    assert now.endswith("Z") and abs(datetime.fromisoformat(now) - datetime.now(UTC)) < timedelta(
        seconds=2
    )


def test_to_utc_reads_naive_per_rule(auckland: None) -> None:
    naive = datetime(2026, 12, 3, 9, 0)
    assert to_utc(naive, "local") == datetime(2026, 12, 2, 20, 0, tzinfo=UTC)
    assert to_utc(naive, "utc") == datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    aware = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    assert to_utc(aware, "local") == aware and to_utc(aware, "local").tzinfo is UTC


@pytest.mark.parametrize(
    ("value", "naive_as", "expected"),
    [
        ("2026-12-03T09:44:00Z", "local", datetime(2026, 12, 3, 9, 44, tzinfo=UTC)),
        ("2026-12-03T09:44:00+00:00", "local", datetime(2026, 12, 3, 9, 44, tzinfo=UTC)),
        ("2026-12-03T22:44:00+13:00", "utc", datetime(2026, 12, 3, 9, 44, tzinfo=UTC)),
        ("2026-12-03T22:44:00", "local", datetime(2026, 12, 3, 9, 44, tzinfo=UTC)),
        ("2026-12-03T09:44:00", "utc", datetime(2026, 12, 3, 9, 44, tzinfo=UTC)),
        ("2026-12-03", "utc", datetime(2026, 12, 3, tzinfo=UTC)),
        (datetime(2026, 12, 3, 22, 44), "local", datetime(2026, 12, 3, 9, 44, tzinfo=UTC)),
        (date(2026, 12, 3), "utc", datetime(2026, 12, 3, tzinfo=UTC)),
    ],
)
def test_parse_stored_reads_every_stored_form(
    auckland: None, value: object, naive_as: str, expected: datetime
) -> None:
    assert parse_stored(value, naive_as) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [None, "", "soon", "2026-13-40T00:00:00", 42, ["x"]])
def test_parse_stored_never_raises(value: object) -> None:
    assert parse_stored(value, "local") is None


#: MAE-280 (V3-01): valid for ``fromisoformat`` but out of range once moved to UTC.
_BOUNDARY = ["9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"]


@pytest.mark.parametrize("zone", ["UTC", "Asia/Kolkata", "America/New_York", "Pacific/Auckland"])
@pytest.mark.parametrize("naive_as", ["utc", "local"])
@pytest.mark.parametrize("value", [*_BOUNDARY, "0001-01-01T00:00:00", "9999-12-31T23:59:59"])
def test_parse_stored_never_raises_at_the_calendar_edges(
    pin_tz: Callable[[str], None], zone: str, naive_as: str, value: str
) -> None:
    """Why: MAE-280 (V3-01): ``astimezone`` raised OverflowError for these, and
    one such stored value took down three console routes.
    What: each value as a string and as a datetime, in four zones and both
    naive rules -> aware UTC or None, never an exception; the two offset
    values -> None. Test: this test."""
    pin_tz(zone)
    for stored in (value, datetime.fromisoformat(value)):
        parsed = parse_stored(stored, naive_as)  # type: ignore[arg-type]
        assert parsed is None or parsed.tzinfo is UTC
    if value in _BOUNDARY:
        assert parse_stored(value, naive_as) is None  # type: ignore[arg-type]
