"""Normalizing contact fields (#34): phone, domain, URL, postal code.

Shared by companies, contacts (#36) and the import (IMP). Each normalizer returns the
stored form or raises `FieldInvalid` with a reason code; empty input is None.
"""

from urllib.parse import urlsplit

import phonenumbers


class FieldInvalid(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _blank(value: str | None) -> bool:
    return value is None or not value.strip()


def normalize_phone(value: str | None, region: str = "SE") -> str | None:
    """E.164 (`+46812345678`); `region` applies to national numbers like `08-123 456 78`."""
    if value is None or _blank(value):
        return None
    try:
        number = phonenumbers.parse(value, region)
    except phonenumbers.NumberParseException:
        raise FieldInvalid("phone") from None
    if not phonenumbers.is_possible_number(number):
        raise FieldInvalid("phone")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def phone_display(e164: str | None, region: str = "SE") -> str | None:
    """National format for numbers in `region` (`08-123 456 78`), international otherwise."""
    if not e164:
        return None
    try:
        number = phonenumbers.parse(e164, None)
    except phonenumbers.NumberParseException:
        return e164
    if phonenumbers.region_code_for_number(number) == region:
        return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.NATIONAL)
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL)


def _host(value: str) -> str:
    text = value.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
    except ValueError:
        raise FieldInvalid("domain") from None
    if "xn--" in host:
        try:
            host = host.encode("ascii").decode("idna")
        except UnicodeError:
            raise FieldInvalid("domain") from None
    host = host.lower().removeprefix("www.")
    labels = host.split(".")
    if len(labels) < 2 or not all(labels) or any(c.isspace() for c in host):
        raise FieldInvalid("domain")
    return host


def normalize_domain(value: str | None) -> str | None:
    """`https://www.Exempel.test/om-oss` -> `exempel.test`; IDN kept as Unicode."""
    if value is None or _blank(value):
        return None
    return _host(value)


def normalize_url(value: str | None, reason: str = "url") -> str | None:
    """An http(s) URL; `https://` is added when the scheme is missing."""
    if value is None or _blank(value):
        return None
    text = value.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        hostname = parts.hostname
    except ValueError:  # e.g. an unclosed "[" in the host
        raise FieldInvalid(reason) from None
    if parts.scheme not in ("http", "https") or not hostname or " " in text:
        raise FieldInvalid(reason)
    try:
        _host(text)
    except FieldInvalid:
        raise FieldInvalid(reason) from None
    return text


def normalize_postal_code(value: str | None, country: str = "SE") -> str | None:
    """Swedish codes as `NNN NN`; other countries trimmed (at most 10 characters)."""
    if value is None or _blank(value):
        return None
    text = " ".join(value.split())
    if country == "SE":
        digits = text.replace(" ", "").upper().removeprefix("SE-").removeprefix("S-")
        if len(digits) != 5 or not digits.isdigit() or not digits.isascii():
            raise FieldInvalid("postal_code")
        return f"{digits[:3]} {digits[3:]}"
    if len(text) > 10:
        raise FieldInvalid("postal_code")
    return text
