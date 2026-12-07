"""Swedish amounts (#37): parse what people type or paste, and annualize deal values.

Amounts are stored as integer öre (minor units), never floats. The frontend mirror is
frontend/src/lib/money.ts; both pass tests/fixtures/money_cases.json.

    parse_swedish_amount("1 990,50 kr") -> 199050
    annualized_amount(99000, "monthly") -> 1188000
"""

import re
from typing import Literal

Interval = Literal["one_time", "monthly", "yearly"]

# Group separators people paste back from Intl.NumberFormat('sv-SE'): space, U+00A0, U+202F.
_GROUPS = re.compile("[ \u00a0\u202f]")
_CURRENCY = re.compile(r"(?:kr|sek|:-)\.?$", re.IGNORECASE)
_NUMBER = re.compile(r"^(\d+)(?:[,.](\d{1,2}))?$")


# The largest amount in öre the CRM stores (10 000 000 000 000 kr): every column is a
# Postgres bigint, and an unbounded Python int would only fail later, in SQL, with a 500.
MAX_MINOR = 10**15
# Longer input is never a real amount; `int()` on huge digit strings is also slow.
_MAX_INPUT_LENGTH = 40


class InvalidAmount(ValueError):
    pass


def parse_swedish_amount(value: str) -> int:
    """Öre from `990`, `990,50`, `1 990`, `1 990 kr`, `1 990,50` (any of the three
    spaces as group separator). Rejects negatives, letters and `990.50.1`."""
    if len(value) > _MAX_INPUT_LENGTH:
        raise InvalidAmount(value[:_MAX_INPUT_LENGTH])
    text = value.strip()
    text = _CURRENCY.sub("", text).strip()
    text = _GROUPS.sub("", text)
    match = _NUMBER.fullmatch(text)
    if not text or match is None or not text.isascii():
        raise InvalidAmount(value)
    whole, fraction = match.group(1), match.group(2) or ""
    amount = int(whole) * 100 + int(fraction.ljust(2, "0") or 0)
    if amount > MAX_MINOR:
        raise InvalidAmount(value)
    return amount


def annualized_amount(amount_minor: int | None, interval: str) -> int | None:
    """The yearly value for kanban and list sums: monthly x 12, yearly and one-time x 1."""
    if amount_minor is None:
        return None
    return amount_minor * 12 if interval == "monthly" else amount_minor
