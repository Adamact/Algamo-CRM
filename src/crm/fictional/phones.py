"""Phone numbers only from PTS's series reserved for fiction ("nummer för fiktiv
användning"). The R2 guardrail (scripts/guardrails/r2_data.py) imports
FICTION_PHONE_RANGES from here.
"""

import random

# National numbers (leading 0, no separators), inclusive ranges.
FICTION_PHONE_RANGES: tuple[tuple[str, str], ...] = (
    ("0701740605", "0701740699"),  # mobile
    ("0846500400", "0846500499"),  # Stockholm
    ("0313900600", "0313900699"),  # Göteborg
    ("0406280400", "0406280499"),  # Malmö
    ("0980319200", "0980319299"),  # Kiruna
)

_AREA_CODES = ("0980", "070", "031", "040", "08")


def is_fiction_phone(national: str) -> bool:
    """`national`: digits only, with the leading 0 (e.g. `0701740605`)."""
    return any(
        len(national) == len(low) and low <= national <= high for low, high in FICTION_PHONE_RANGES
    )


def _format(national: str) -> str:
    area = next(code for code in _AREA_CODES if national.startswith(code))
    rest = national[len(area) :]
    groups = [rest[:-4], rest[-4:-2], rest[-2:]]
    return f"{area}-{' '.join(group for group in groups if group)}"


def fiction_phone(rng: random.Random, *, mobile: bool | None = None) -> str:
    """A formatted fiction number, e.g. `070-174 06 42` or `08-4650 04 17`."""
    if mobile is None:
        mobile = rng.random() < 0.6
    low, high = FICTION_PHONE_RANGES[0] if mobile else rng.choice(FICTION_PHONE_RANGES[1:])
    number = str(rng.randint(int(low), int(high))).zfill(len(low))
    return _format(number)
