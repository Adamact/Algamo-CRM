from datetime import date

import holidays
import pytest

from crm.calendar import MAX_YEAR, MIN_YEAR, easter_sunday, swedish_holidays
from crm.calendar.holidays_se import holidays_by_date


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2028, date(2028, 4, 16)),
        (2029, date(2029, 4, 1)),
        (2030, date(2030, 4, 21)),
        (2031, date(2031, 4, 13)),
        (2032, date(2032, 3, 28)),
        (2033, date(2033, 4, 17)),
        (2034, date(2034, 4, 9)),
        (2035, date(2035, 3, 25)),
    ],
)
def test_easter_sunday(year: int, expected: date) -> None:
    assert easter_sunday(year) == expected


def _by_key(year: int) -> dict[str, date]:
    return {h.key: h.date for h in swedish_holidays(year)}


@pytest.mark.parametrize(
    ("year", "key", "expected"),
    [
        (2026, "midsommarafton", date(2026, 6, 19)),
        (2027, "midsommarafton", date(2027, 6, 25)),
        (2026, "midsommardagen", date(2026, 6, 20)),
        (2026, "alla_helgons_dag", date(2026, 10, 31)),
        (2026, "allhelgonaafton", date(2026, 10, 30)),
        (2027, "kristi_himmelsfardsdag", date(2027, 5, 6)),
        (2026, "langfredagen", date(2026, 4, 3)),
        (2026, "annandag_pask", date(2026, 4, 6)),
        (2026, "pingstdagen", date(2026, 5, 24)),
        (2026, "julafton", date(2026, 12, 24)),
        (2026, "nyarsafton", date(2026, 12, 31)),
        (2026, "trettondagsafton", date(2026, 1, 5)),
        (2026, "valborgsmassoafton", date(2026, 4, 30)),
    ],
)
def test_holiday_dates(year: int, key: str, expected: date) -> None:
    assert _by_key(year)[key] == expected


def test_each_year_has_thirteen_public_holidays_and_six_aftnar() -> None:
    for year in range(MIN_YEAR, MAX_YEAR + 1):
        days = swedish_holidays(year)
        assert sum(h.kind == "public" for h in days) == 13
        assert sum(h.kind == "afton" for h in days) == 6
        assert len(days) == 19
        # Only public holidays can coincide (e.g. Kristi himmelsfärdsdag on Första maj).
        aftnar = [h.date for h in days if h.kind == "afton"]
        assert not set(aftnar) & {h.date for h in days if h.kind == "public"}
        assert [h.date for h in days] == sorted(h.date for h in days)


def test_midsommar_and_alla_helgon_are_saturdays_in_their_windows() -> None:
    for year in range(MIN_YEAR, MAX_YEAR + 1):
        days = _by_key(year)
        assert days["midsommardagen"].weekday() == 5
        assert date(year, 6, 20) <= days["midsommardagen"] <= date(year, 6, 26)
        assert days["midsommarafton"].weekday() == 4
        assert days["alla_helgons_dag"].weekday() == 5
        assert date(year, 10, 31) <= days["alla_helgons_dag"] <= date(year, 11, 6)


@pytest.mark.parametrize("year", [MIN_YEAR - 1, MAX_YEAR + 1])
def test_years_outside_the_range_raise(year: int) -> None:
    with pytest.raises(ValueError):
        swedish_holidays(year)
    with pytest.raises(ValueError):
        easter_sunday(year)


def test_coinciding_holidays_keep_one_entry_per_date() -> None:
    # 2008: Easter on 23 March puts Kristi himmelsfärdsdag on 1 May.
    keys = {h.key: h.date for h in swedish_holidays(2008)}
    assert keys["kristi_himmelsfardsdag"] == keys["forsta_maj"] == date(2008, 5, 1)
    assert holidays_by_date(2008)[date(2008, 5, 1)].key == "forsta_maj"


def test_holidays_by_date_and_cache() -> None:
    assert holidays_by_date(2026)[date(2026, 12, 24)].key == "julafton"
    assert swedish_holidays(2026) == swedish_holidays(2026)
    assert swedish_holidays(2026) is not swedish_holidays(2026)  # callers get their own list


def test_public_holidays_match_the_holidays_package_2020_2040() -> None:
    reference = holidays.country_holidays("SE", years=range(2020, 2041), include_sundays=False)
    aftnar = ("afton",)
    expected = {d for d, name in reference.items() if not name.lower().endswith(aftnar)}
    ours = {
        h.date for year in range(2020, 2041) for h in swedish_holidays(year) if h.kind == "public"
    }
    assert ours == expected


def test_every_key_has_a_name_in_the_catalogue() -> None:
    import json
    from pathlib import Path

    catalogue = Path(__file__).resolve().parents[3] / "frontend/src/i18n/locales/sv.json"
    names = json.loads(catalogue.read_text(encoding="utf-8"))["calendar"]["holidays"]
    assert set(names) == {h.key for h in swedish_holidays(2026)}
