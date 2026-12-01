"""Personnummer detector (#53): does a value look like a Swedish personal identity number?
10 or 12 digits, with `-`/`+` or without, samordningsnummer (day + 60), a plausible date
and a valid check digit. Used by the import column guard (#54, #57) and quick-add (#65);
the browser twin is frontend/src/lib/normalize/personalId.ts (shared vectors in
tests/fixtures/normalize/vectors.json)."""

import re
from datetime import date

from crm.domain.org_number import luhn_valid

_SHAPE = re.compile(r"^(?:(19|20))?(\d{2})(\d{2})(\d{2})[-+]?(\d{4})$")


def _real_date(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def looks_like_personal_id(value: object) -> bool:
    text = str(value).strip().replace(" ", "") if value is not None else ""
    match = _SHAPE.match(text)
    if not match:
        return False
    century, yy, mm, dd, tail = match.groups()
    month, day = int(mm), int(dd)
    if day > 60:  # samordningsnummer
        day -= 60
    years = [int(century + yy)] if century else [1900 + int(yy), 2000 + int(yy)]
    if not any(_real_date(year, month, day) for year in years):
        return False
    return luhn_valid(yy + mm + dd + tail)
