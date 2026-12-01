"""Swedish organisationsnummer (#34): normalize, validate, format. Standard library only.

One set of rules for the company form, inline edit, the duplicate check (#42) and the
Excel/CSV import (IMP), which should import this module rather than re-implement it. The
frontend mirror (frontend/src/lib/orgNumber.ts) gives instant feedback; the server
decides.

Accepted shapes: `556677-8899`, `5566778899`, with spaces, non-breaking spaces or an en
dash, 12 digits with the `16` prefix, and 12-digit personnummer (`19`/`20` century). An
enskild firma uses its owner's personnummer: that validates as `personal_identity_number`
and callers must ask before storing it (sensitive personal data).
"""

from dataclasses import dataclass
from typing import Literal

Kind = Literal["legal_entity", "personal_identity_number"]
Reason = Literal["empty", "format", "checksum"]

# Spaces, non-breaking spaces (U+00A0, U+202F), hyphen, en dash (U+2013) and plus.
_STRIP = str.maketrans("", "", " \u00a0\u202f-\u2013+")

# First digit of a legal entity's number -> catalogue key of its group (not stored).
GROUP_KEYS: dict[str, str] = {
    "1": "companies.orgGroup.estate",
    "2": "companies.orgGroup.public",
    "3": "companies.orgGroup.foreign",
    "5": "companies.orgGroup.limited",
    "6": "companies.orgGroup.simple",
    "7": "companies.orgGroup.economic",
    "8": "companies.orgGroup.nonprofit",
    "9": "companies.orgGroup.partnership",
}


@dataclass(frozen=True)
class OrgNumberResult:
    ok: bool
    value: str | None = None
    formatted: str | None = None
    kind: Kind | None = None
    group_key: str | None = None
    reason: Reason | None = None


def normalize_org_number(value: str) -> str | None:
    """The 10-digit form, or None when `value` cannot be one."""
    digits = value.strip().translate(_STRIP)
    if not digits.isdigit() or not digits.isascii():
        return None
    if len(digits) == 12 and digits[:2] in ("16", "19", "20"):
        digits = digits[2:]
    return digits if len(digits) == 10 else None


def luhn_valid(digits: str) -> bool:
    """Weights 2,1,2,1,…; the digits of each product summed; the total divisible by 10."""
    total = 0
    for index, char in enumerate(digits):
        product = int(char) * (2 if index % 2 == 0 else 1)
        total += product - 9 if product > 9 else product
    return total % 10 == 0


def check_digit(nine: str) -> str:
    """The check digit that makes `nine` + it Luhn-valid (for tests and fictional data)."""
    return next(d for d in "0123456789" if luhn_valid(nine + d))


def format_org_number(value: str) -> str:
    """`NNNNNN-NNNN` from a 10-digit normalized number."""
    return f"{value[:6]}-{value[6:]}"


def _kind(digits: str) -> Kind | None:
    month = int(digits[2:4])
    if month >= 20:
        return "legal_entity"
    day = int(digits[4:6])
    # A personnummer, or a samordningsnummer (day + 60).
    if 1 <= month <= 12 and (1 <= day <= 31 or 61 <= day <= 91):
        return "personal_identity_number"
    return None


def validate_org_number(value: str | None) -> OrgNumberResult:
    if value is None or not value.strip():
        return OrgNumberResult(ok=False, reason="empty")
    digits = normalize_org_number(value)
    if digits is None:
        return OrgNumberResult(ok=False, reason="format")
    kind = _kind(digits)
    if kind is None:
        return OrgNumberResult(ok=False, reason="format")
    if not luhn_valid(digits):
        return OrgNumberResult(ok=False, reason="checksum")
    return OrgNumberResult(
        ok=True,
        value=digits,
        formatted=format_org_number(digits),
        kind=kind,
        group_key=GROUP_KEYS.get(digits[0]) if kind == "legal_entity" else None,
    )
