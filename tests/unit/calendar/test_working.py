from datetime import UTC, date, datetime

import pytest

from crm.calendar import (
    DEFAULT_AFTON_RULES,
    DEFAULT_CALENDAR_CONFIG,
    CalendarConfig,
    CalendarExhaustedError,
    NonWorkingRange,
    NonWorkingReason,
    WorkingCalendar,
)

CAL = WorkingCalendar()


def _with_aftnar(**rules: str) -> WorkingCalendar:
    return WorkingCalendar(CalendarConfig(afton_rules={**DEFAULT_AFTON_RULES, **rules}))  # type: ignore[dict-item]


def test_default_config() -> None:
    assert DEFAULT_CALENDAR_CONFIG.working_weekdays == frozenset({1, 2, 3, 4, 5})
    assert {k for k, v in DEFAULT_AFTON_RULES.items() if v == "non_working"} == {
        "julafton",
        "midsommarafton",
        "nyarsafton",
    }


def test_add_working_days_over_christmas_and_new_year() -> None:
    assert CAL.add_working_days(date(2026, 12, 23), 4) == date(2027, 1, 4)
    assert _with_aftnar(nyarsafton="working").add_working_days(date(2026, 12, 23), 4) == date(
        2026, 12, 31
    )


def test_add_working_days_from_a_saturday() -> None:
    assert CAL.add_working_days(date(2026, 11, 28), 4) == date(2026, 12, 3)


def test_next_working_day_skips_julafton_and_christmas() -> None:
    assert CAL.next_working_day(date(2026, 12, 23)) == date(2026, 12, 28)
    assert CAL.next_working_day(date(2026, 12, 28)) == date(2026, 12, 29)


def test_working_days_between() -> None:
    assert CAL.working_days_between(date(2026, 11, 24), date(2026, 11, 30)) == 4
    assert CAL.working_days_between(date(2026, 11, 30), date(2026, 11, 24)) == 0
    assert CAL.working_days_between(date(2026, 11, 24), date(2026, 11, 24)) == 0


@pytest.mark.parametrize(
    ("day", "reason"),
    [
        (date(2026, 12, 24), NonWorkingReason("afton", key="julafton")),
        (date(2026, 12, 25), NonWorkingReason("holiday", key="juldagen")),
        (date(2026, 6, 19), NonWorkingReason("afton", key="midsommarafton")),
        (date(2026, 6, 20), NonWorkingReason("holiday", key="midsommardagen")),
        (date(2026, 11, 29), NonWorkingReason("weekend")),
        (date(2026, 4, 30), None),  # Valborgsmässoafton is a working day by default
        (date(2026, 1, 5), None),  # Trettondagsafton too
        (date(2026, 10, 30), None),  # Allhelgonaafton too
        (date(2026, 12, 2), None),
    ],
)
def test_reason_for_non_working(day: date, reason: NonWorkingReason | None) -> None:
    assert CAL.reason_for_non_working(day) == reason
    assert CAL.is_working_day(day) is (reason is None)


def test_afton_set_to_non_working() -> None:
    cal = _with_aftnar(valborgsmassoafton="non_working")
    assert cal.reason_for_non_working(date(2026, 4, 30)) == NonWorkingReason(
        "afton", key="valborgsmassoafton"
    )


def test_organization_range() -> None:
    summer = NonWorkingRange(date(2027, 7, 12), date(2027, 8, 6), "Industrisemester")
    cal = WorkingCalendar(CalendarConfig(non_working_ranges=(summer,)))

    for day in (date(2027, 7, 12), date(2027, 7, 21), date(2027, 8, 6)):
        assert not cal.is_working_day(day)
        assert cal.reason_for_non_working(day) == NonWorkingReason("org", label="Industrisemester")
    assert cal.is_working_day(date(2027, 7, 9))
    assert cal.is_working_day(date(2027, 8, 9))
    assert cal.next_working_day(date(2027, 7, 9)) == date(2027, 8, 9)
    # Weekends inside the range report the organization's reason.
    assert cal.reason_for_non_working(date(2027, 7, 17)).kind == "org"  # type: ignore[union-attr]


def test_custom_weekdays() -> None:
    six_days = WorkingCalendar(CalendarConfig(working_weekdays=frozenset({1, 2, 3, 4, 5, 6})))
    assert six_days.is_working_day(date(2026, 11, 28))  # a Saturday
    assert six_days.add_working_days(date(2026, 11, 27), 1) == date(2026, 11, 28)


@pytest.mark.parametrize("weekdays", [frozenset(), frozenset({0}), frozenset({8})])
def test_invalid_weekdays_raise(weekdays: frozenset[int]) -> None:
    with pytest.raises(ValueError):
        CalendarConfig(working_weekdays=weekdays)


def test_unknown_afton_key_raises() -> None:
    with pytest.raises(ValueError):
        CalendarConfig(afton_rules={"paskafton": "non_working"})  # type: ignore[dict-item]


def test_range_must_not_end_before_it_starts() -> None:
    with pytest.raises(ValueError):
        NonWorkingRange(date(2027, 8, 6), date(2027, 7, 12), "Fel")


def test_a_blocked_year_raises_instead_of_looping() -> None:
    year = NonWorkingRange(date(2027, 1, 1), date(2028, 6, 30), "Stängt")
    cal = WorkingCalendar(CalendarConfig(non_working_ranges=(year,)))

    with pytest.raises(CalendarExhaustedError):
        cal.add_working_days(date(2026, 12, 31), 1)


def test_n_must_be_positive() -> None:
    with pytest.raises(ValueError):
        CAL.add_working_days(date(2026, 12, 1), 0)


def test_days_lists_reasons_for_a_picker() -> None:
    days = CAL.days(date(2026, 12, 23), date(2026, 12, 28))

    assert [(d.date.day, d.is_working) for d in days] == [
        (23, True),
        (24, False),
        (25, False),
        (26, False),
        (27, False),
        (28, True),
    ]
    assert days[1].reason == NonWorkingReason("afton", key="julafton")


def test_days_limits() -> None:
    assert len(CAL.days(date(2026, 1, 1), date(2027, 2, 4))) == 400
    with pytest.raises(ValueError):
        CAL.days(date(2026, 1, 1), date(2027, 2, 5))
    with pytest.raises(ValueError):
        CAL.days(date(2026, 1, 2), date(2026, 1, 1))


@pytest.mark.parametrize(
    "call",
    [
        lambda: CAL.is_working_day(datetime(2026, 12, 2, 9, 0)),
        lambda: CAL.is_working_day(datetime(2026, 12, 2, 9, 0, tzinfo=UTC)),
        lambda: CAL.add_working_days(datetime(2026, 12, 2), 1),
        lambda: CAL.working_days_between(datetime(2026, 12, 2), date(2026, 12, 9)),
        lambda: CAL.days(date(2026, 12, 2), datetime(2026, 12, 9)),
        lambda: NonWorkingRange(datetime(2026, 12, 2), date(2026, 12, 9), "x"),
    ],
)
def test_datetimes_are_refused(call) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError):
        call()


def test_non_dates_are_refused() -> None:
    with pytest.raises(TypeError):
        CAL.is_working_day("2026-12-02")  # type: ignore[arg-type]


def test_working_days_between_each_matches_one_at_a_time() -> None:
    summer = NonWorkingRange(date(2027, 7, 12), date(2027, 8, 6), "Industrisemester")
    cal = WorkingCalendar(CalendarConfig(non_working_ranges=(summer,)))
    pairs = [
        (date(2026, 12, 23), date(2026, 12, 28)),  # Julafton, Juldagen and a weekend
        (date(2026, 12, 18), date(2026, 12, 21)),  # Friday to Monday
        (date(2027, 1, 5), date(2027, 1, 5)),  # the same day
        (date(2027, 1, 8), date(2027, 1, 4)),  # end before start
        (date(2027, 7, 1), date(2027, 8, 20)),  # across the organization's range
        (date(2026, 11, 30), date(2027, 9, 1)),
    ]
    assert cal.working_days_between_each(pairs) == [
        cal.working_days_between(start, end) for start, end in pairs
    ]
    assert cal.working_days_between_each(pairs)[:4] == [1, 1, 0, 0]
    assert cal.working_days_between_each([]) == []
