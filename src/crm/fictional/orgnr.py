"""Organisationsnummer `NNNNNN-NNNN` with a deliberately **invalid** Luhn check digit, so a
fictional number can never match a real company."""

import random


def _luhn_check_digit(nine: str) -> int:
    total = 0
    for index, char in enumerate(nine):
        digit = int(char) * (2 if index % 2 == 0 else 1)
        total += digit - 9 if digit > 9 else digit
    return (10 - total % 10) % 10


def is_valid_orgnr_luhn(orgnr: str) -> bool:
    digits = orgnr.replace("-", "")
    if len(digits) != 10 or not digits.isdigit():
        return False
    return _luhn_check_digit(digits[:9]) == int(digits[9])


def fictional_orgnr(rng: random.Random) -> str:
    """`55NNNN-NNNN` (aktiebolag-like) whose last digit is never the valid check digit."""
    nine = "55" + "".join(str(rng.randint(0, 9)) for _ in range(7))
    wrong = (_luhn_check_digit(nine) + rng.randint(1, 9)) % 10
    return f"{nine[:6]}-{nine[6:]}{wrong}"


def fictional_valid_orgnr(rng: random.Random) -> str:
    """`4NNNNN-NNNN` with a **valid** check digit, for data that must pass validation (#34).

    No Swedish organisation number starts with 4 (the first digit is the legal-form group,
    and 4 is unallocated), so this can never be a real company either.
    """
    # Digits 3-4 of a legal entity are 20 or more.
    nine = "4" + str(rng.randint(0, 9)) + str(rng.randint(2, 9))
    nine += "".join(str(rng.randint(0, 9)) for _ in range(6))
    digit = _luhn_check_digit(nine)
    return f"{nine[:6]}-{nine[6:]}{digit}"
