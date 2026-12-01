"""Phone numbers (#53) with `phonenumbers`, default region SE: stored as E.164
(`070-123 45 67` -> `+46701234567`), displayed internationally (`+46 70 123 45 67`).
Handles `+46 (0)70…` and a leading zero Excel dropped (`701234567`). Unparsable values are
kept as they are with `phone_unparsed`."""

import re

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat, PhoneNumberType

from crm.normalize.result import NormalizeResult, warning
from crm.normalize.text import clean

DEFAULT_REGION = "SE"
_TRUNK_IN_INTERNATIONAL = re.compile(r"^(\+\d{1,3})\s*\(0\)\s*")
_DIGITS = re.compile(r"\D")


def _parse(text: str, region: str) -> phonenumbers.PhoneNumber | None:
    try:
        number = phonenumbers.parse(text, region)
    except NumberParseException:
        return None
    return number if phonenumbers.is_possible_number(number) else None


def normalize_phone(value: str | int | None, region: str = DEFAULT_REGION) -> NormalizeResult[str]:
    if value is None:
        return NormalizeResult(None)
    text = clean(str(value))
    if not text:
        return NormalizeResult(None)
    text = _TRUNK_IN_INTERNATIONAL.sub(r"\1 ", text)
    number = _parse(text, region)
    digits = _DIGITS.sub("", text)
    lost_zero = region == "SE" and not text.startswith(("+", "0")) and len(digits) in (8, 9)
    if number is not None and phonenumbers.is_valid_number(number):
        e164 = phonenumbers.format_number(number, PhoneNumberFormat.E164)
        # Swedish national numbers start with 0; Excel drops it from a number cell.
        return warning(e164, "phone_leading_zero_restored") if lost_zero else NormalizeResult(e164)
    # Excel stored the number as a number and lost its leading zero: 701234567.
    if region == "SE" and not text.startswith("+") and len(digits) in (8, 9) and digits[0] != "0":
        restored = _parse("0" + digits, region)
        if restored is not None and phonenumbers.is_valid_number(restored):
            e164 = phonenumbers.format_number(restored, PhoneNumberFormat.E164)
            return warning(e164, "phone_leading_zero_restored")
    # Possible but not valid numbers are kept as typed: converting them would not be stable.
    return warning(text, "phone_unparsed")


def display_phone(e164: str) -> str:
    """`+46 70 123 45 67`; anything unparsable as it is."""
    try:
        number = phonenumbers.parse(e164, None)
    except NumberParseException:
        return e164
    return phonenumbers.format_number(number, PhoneNumberFormat.INTERNATIONAL)


def is_swedish_mobile(e164: str) -> bool:
    try:
        number = phonenumbers.parse(e164, None)
    except NumberParseException:
        return False
    return (
        phonenumbers.region_code_for_number(number) == "SE"
        and phonenumbers.number_type(number) == PhoneNumberType.MOBILE
    )
