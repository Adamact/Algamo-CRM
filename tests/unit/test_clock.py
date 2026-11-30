from datetime import UTC, date, datetime, timedelta

import pytest

from crm.core import clock


def test_now_is_aware_utc() -> None:
    assert clock.now().tzinfo is UTC


def test_freeze_and_restore() -> None:
    at = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)

    with clock.freeze(at):
        assert clock.now() == at
    assert clock.now() != at


def test_freeze_requires_aware_datetime() -> None:
    with pytest.raises(ValueError, match="timezone-aware"), clock.freeze(datetime(2026, 1, 1)):
        pass


def test_today_uses_stockholm_calendar_day() -> None:
    # 23:30 UTC on 31 Dec is already New Year's Day in Stockholm (CET, UTC+1).
    with clock.freeze(datetime(2026, 12, 31, 23, 30, tzinfo=UTC)):
        assert clock.today() == date(2027, 1, 1)
        assert clock.today(tz=UTC) == date(2026, 12, 31)


def test_dst_end_last_sunday_of_october() -> None:
    # Clocks go back from 03:00 CEST to 02:00 CET on 25 Oct 2026, so 02:30 local time
    # happens twice and the Swedish calendar day is 25 hours long.
    first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    second = first + timedelta(hours=1)
    with clock.freeze(first):
        local_first = clock.now().astimezone(clock.STOCKHOLM)
    with clock.freeze(second):
        local_second = clock.now().astimezone(clock.STOCKHOLM)

    assert local_first.strftime("%H:%M %Z") == "02:30 CEST"
    assert local_second.strftime("%H:%M %Z") == "02:30 CET"

    start = datetime(2026, 10, 25, tzinfo=clock.STOCKHOLM)
    end = datetime(2026, 10, 26, tzinfo=clock.STOCKHOLM)
    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(hours=25)
