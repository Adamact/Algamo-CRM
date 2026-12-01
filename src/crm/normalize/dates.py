"""Dates (#53): ISO, `30/11/2026`, `30.11.2026`, `2026-11-30 14:00`, `30 nov 2026` /
`30 november 2026` (Swedish and English month names), and Excel serials in the 1900
system (with its fake 1900-02-29) and the 1904 system. `01/02/2026` is read as day/month
with `ambiguous_date`. Always a `datetime.date`: nothing is shifted by a time zone."""

import re
from datetime import date, datetime, timedelta
from typing import Literal

from crm.normalize.result import NormalizeResult, error, warning
from crm.normalize.text import clean

DateSystem = Literal["1900", "1904"]

MONTHS: dict[str, int] = {
    **{
        name: i
        for i, name in enumerate(
            ["jan", "feb", "mar", "apr", "maj", "jun", "jul", "aug", "sep", "okt", "nov", "dec"], 1
        )
    },
    **{
        name: i
        for i, name in enumerate(
            [
                "januari",
                "februari",
                "mars",
                "april",
                "maj",
                "juni",
                "juli",
                "augusti",
                "september",
                "oktober",
                "november",
                "december",
            ],
            1,
        )
    },
    **{
        name: i
        for i, name in enumerate(
            [
                "january",
                "february",
                "march",
                "april",
                "may",
                "june",
                "july",
                "august",
                "september",
                "october",
                "november",
                "december",
            ],
            1,
        )
    },
    "may": 5,
    "oct": 10,
    "sept": 9,
}

_ISO = re.compile(
    r"^(\d{4})-(\d{1,2})-(\d{1,2})"
    r"(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
_DMY = re.compile(r"^(\d{1,2})[/.](\d{1,2})[/.](\d{4})(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?$")
_WORDS = re.compile(r"^(\d{1,2})\.?\s+([a-zåäö]+)\.?\s+(\d{4})$")
_EXCEL_1900 = date(1899, 12, 30)
_EXCEL_1904 = date(1904, 1, 1)


def excel_serial_to_date(serial: float, system: DateSystem = "1900") -> date | None:
    """A spreadsheet date cell. Excel's 1900 system counts a 1900-02-29 that never was:
    serial 60 is that fake day (returned as 1900-02-28), serials above it are shifted."""
    whole = int(serial)
    if whole < 1 or whole > 2_958_465:
        return None
    if system == "1904":
        return _EXCEL_1904 + timedelta(days=whole)
    if whole < 60:
        return date(1899, 12, 31) + timedelta(days=whole)
    if whole == 60:
        return date(1900, 2, 28)
    return _EXCEL_1900 + timedelta(days=whole)


def _make(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def normalize_date(
    value: str | int | float | date | datetime | None, system: DateSystem = "1900"
) -> NormalizeResult[date]:
    if value is None:
        return NormalizeResult(None)
    if isinstance(value, datetime):
        return NormalizeResult(value.date())
    if isinstance(value, date):
        return NormalizeResult(value)
    if isinstance(value, int | float) and not isinstance(value, bool):
        parsed = excel_serial_to_date(float(value), system)
        return NormalizeResult(parsed) if parsed else error("invalid_date")
    text = clean(str(value)).lower()
    if not text:
        return NormalizeResult(None)
    if re.fullmatch(r"\d{3,7}(?:\.\d+)?", text):
        parsed = excel_serial_to_date(float(text), system)
        return NormalizeResult(parsed) if parsed else error("invalid_date")
    if match := _ISO.match(text):
        parsed = _make(int(match[1]), int(match[2]), int(match[3]))
        return NormalizeResult(parsed) if parsed else error("invalid_date")
    if match := _DMY.match(text):
        day, month, year = int(match[1]), int(match[2]), int(match[3])
        parsed = _make(year, month, day)
        if parsed is None:
            return error("invalid_date")
        if day <= 12 and month <= 12 and day != month:
            return warning(parsed, "ambiguous_date")
        return NormalizeResult(parsed)
    if match := _WORDS.match(text):
        month = MONTHS.get(match[2])
        parsed = _make(int(match[3]), month, int(match[1])) if month else None
        return NormalizeResult(parsed) if parsed else error("invalid_date")
    return error("invalid_date")
