"""Swedish public holidays (helgdagar) and the de facto days off (aftnar), computed.

Never fetched from an API at runtime (reliability, R6). The current rules are applied to
every supported year (1900-2200): the CRM computes due dates in the present and future.
Display names live in the i18n catalogue under `calendar.holidays.<key>`; Python only
knows the stable keys.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Literal

HolidayKind = Literal["public", "afton"]

PublicHolidayKey = Literal[
    "nyarsdagen",
    "trettondedag_jul",
    "langfredagen",
    "paskdagen",
    "annandag_pask",
    "forsta_maj",
    "kristi_himmelsfardsdag",
    "pingstdagen",
    "nationaldagen",
    "midsommardagen",
    "alla_helgons_dag",
    "juldagen",
    "annandag_jul",
]

# Påskafton and Pingstafton are always Saturdays and need no entry.
AftonKey = Literal[
    "trettondagsafton",
    "valborgsmassoafton",
    "midsommarafton",
    "allhelgonaafton",
    "julafton",
    "nyarsafton",
]

AFTON_KEYS: tuple[AftonKey, ...] = (
    "trettondagsafton",
    "valborgsmassoafton",
    "midsommarafton",
    "allhelgonaafton",
    "julafton",
    "nyarsafton",
)

MIN_YEAR = 1900
MAX_YEAR = 2200

_SATURDAY = 5  # date.weekday()


@dataclass(frozen=True)
class Holiday:
    date: date
    key: PublicHolidayKey | AftonKey
    kind: HolidayKind


def _check_year(year: int) -> None:
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise ValueError(f"year {year} is outside the supported range {MIN_YEAR}-{MAX_YEAR}")


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous algorithm, Meeus/Jones/Butcher)."""
    _check_year(year)
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _first_saturday_from(start: date) -> date:
    return start + timedelta(days=(_SATURDAY - start.weekday()) % 7)


@lru_cache(maxsize=512)
def _holidays(year: int) -> tuple[Holiday, ...]:
    _check_year(year)
    easter = easter_sunday(year)
    midsommardagen = _first_saturday_from(date(year, 6, 20))  # Saturday 20-26 June
    alla_helgons_dag = _first_saturday_from(date(year, 10, 31))  # Saturday 31 Oct-6 Nov
    public: list[tuple[date, PublicHolidayKey]] = [
        (date(year, 1, 1), "nyarsdagen"),
        (date(year, 1, 6), "trettondedag_jul"),
        (easter - timedelta(days=2), "langfredagen"),
        (easter, "paskdagen"),
        (easter + timedelta(days=1), "annandag_pask"),
        (date(year, 5, 1), "forsta_maj"),
        (easter + timedelta(days=39), "kristi_himmelsfardsdag"),
        (easter + timedelta(days=49), "pingstdagen"),
        (date(year, 6, 6), "nationaldagen"),
        (midsommardagen, "midsommardagen"),
        (alla_helgons_dag, "alla_helgons_dag"),
        (date(year, 12, 25), "juldagen"),
        (date(year, 12, 26), "annandag_jul"),
    ]
    aftnar: list[tuple[date, AftonKey]] = [
        (date(year, 1, 5), "trettondagsafton"),
        (date(year, 4, 30), "valborgsmassoafton"),
        (midsommardagen - timedelta(days=1), "midsommarafton"),
        (alla_helgons_dag - timedelta(days=1), "allhelgonaafton"),
        (date(year, 12, 24), "julafton"),
        (date(year, 12, 31), "nyarsafton"),
    ]
    days = [Holiday(d, key, "public") for d, key in public]
    days += [Holiday(d, key, "afton") for d, key in aftnar]
    return tuple(sorted(days, key=lambda holiday: holiday.date))


def swedish_holidays(year: int) -> list[Holiday]:
    """Public holidays and aftnar of `year`, by date. Raises ValueError outside 1900-2200."""
    return list(_holidays(year))


@lru_cache(maxsize=512)
def holidays_by_date(year: int) -> dict[date, Holiday]:
    """`swedish_holidays(year)` keyed by date. Two public holidays can coincide (Kristi
    himmelsfärdsdag on Första maj, as in 2008); the date then maps to the first one listed,
    a public holiday before an afton."""
    by_date: dict[date, Holiday] = {}
    for holiday in sorted(_holidays(year), key=lambda h: (h.date, h.kind != "public")):
        by_date.setdefault(holiday.date, holiday)
    return by_date
