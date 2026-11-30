from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from crm.calendar import to_org_local_date

STOCKHOLM = "Europe/Stockholm"


@pytest.mark.parametrize(
    ("instant", "expected"),
    [
        (datetime(2026, 12, 22, 23, 30, tzinfo=UTC), date(2026, 12, 23)),
        (datetime(2026, 12, 22, 22, 59, tzinfo=UTC), date(2026, 12, 22)),
        # DST starts on 28 March 2027: 23:30 UTC on the 27th is 00:30 CET on the 28th.
        (datetime(2027, 3, 27, 23, 30, tzinfo=UTC), date(2027, 3, 28)),
        # DST ends on 25 October 2026: 22:30 UTC on the 24th is 00:30 CEST on the 25th.
        (datetime(2026, 10, 24, 22, 30, tzinfo=UTC), date(2026, 10, 25)),
        (datetime(2026, 6, 1, 1, 0, tzinfo=timezone(timedelta(hours=-5))), date(2026, 6, 1)),
    ],
)
def test_to_org_local_date(instant: datetime, expected: date) -> None:
    assert to_org_local_date(instant, STOCKHOLM) == expected


def test_other_time_zones() -> None:
    instant = datetime(2026, 12, 22, 23, 30, tzinfo=UTC)
    assert to_org_local_date(instant, "UTC") == date(2026, 12, 22)
    assert to_org_local_date(instant, "America/New_York") == date(2026, 12, 22)


def test_naive_datetime_raises() -> None:
    with pytest.raises(ValueError):
        to_org_local_date(datetime(2026, 12, 22, 23, 30), STOCKHOLM)


def test_a_date_is_not_an_instant() -> None:
    with pytest.raises(TypeError):
        to_org_local_date(date(2026, 12, 22), STOCKHOLM)  # type: ignore[arg-type]
