"""Översikt (#97): the filter bar's periods as inclusive dates and their instants."""

from datetime import UTC, date, datetime

import pytest

from crm.core.errors import ApiError
from crm.dashboard.filters import period_range


@pytest.mark.parametrize(
    ("key", "today", "start", "end"),
    [
        ("this_month", date(2026, 12, 8), date(2026, 12, 1), date(2026, 12, 31)),
        ("this_month", date(2028, 2, 10), date(2028, 2, 1), date(2028, 2, 29)),
        ("last_month", date(2026, 12, 8), date(2026, 11, 1), date(2026, 11, 30)),
        ("last_month", date(2027, 1, 15), date(2026, 12, 1), date(2026, 12, 31)),
        ("this_quarter", date(2026, 12, 8), date(2026, 10, 1), date(2026, 12, 31)),
        ("this_quarter", date(2026, 2, 1), date(2026, 1, 1), date(2026, 3, 31)),
        ("this_quarter", date(2026, 5, 31), date(2026, 4, 1), date(2026, 6, 30)),
        ("this_year", date(2026, 12, 8), date(2026, 1, 1), date(2026, 12, 31)),
        ("last_12_months", date(2026, 12, 8), date(2025, 12, 9), date(2026, 12, 8)),
        ("last_12_months", date(2028, 2, 29), date(2027, 3, 1), date(2028, 2, 29)),
    ],
)
def test_periods(key: str, today: date, start: date, end: date) -> None:
    period = period_range(key, today)
    assert (period.key, period.start, period.end) == (key, start, end)


def test_custom_period_and_its_errors() -> None:
    period = period_range("custom", date(2026, 12, 8), date(2026, 1, 1), date(2026, 1, 31))
    assert (period.start, period.end) == (date(2026, 1, 1), date(2026, 1, 31))
    for start, end, field, reason in [
        (None, date(2026, 1, 31), "from", "required"),
        (date(2026, 1, 1), None, "to", "required"),
        (date(2026, 2, 1), date(2026, 1, 31), "to", "before_from"),
        (date(2000, 1, 1), date(2026, 1, 31), "to", "too_long"),
    ]:
        with pytest.raises(ApiError) as raised:
            period_range("custom", date(2026, 12, 8), start, end)
        assert raised.value.status == 422
        assert raised.value.details == {"field": field, "reason": reason}


def test_bounds_are_midnights_in_the_organizations_time_zone() -> None:
    period = period_range("this_month", date(2026, 12, 8))
    start, end = period.bounds("Europe/Stockholm")
    assert start.astimezone(UTC) == datetime(2026, 11, 30, 23, 0, tzinfo=UTC)
    assert end.astimezone(UTC) == datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    summer = period_range("custom", date(2026, 12, 8), date(2026, 7, 1), date(2026, 7, 31))
    assert summer.bounds("Europe/Stockholm")[0].astimezone(UTC) == datetime(
        2026, 6, 30, 22, 0, tzinfo=UTC
    )
