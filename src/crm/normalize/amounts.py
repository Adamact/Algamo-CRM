"""Amounts (#53): thousand separators as space, NBSP (U+00A0) or narrow NBSP (U+202F);
suffixes `kr`, `SEK`, `:-`, `€`, `EUR`; decimal comma. `Decimal` only; the result is
integer minor units plus an ISO 4217 code (SEK by default). `1,200` / `1.200` are
ambiguous; negative amounts warn."""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from crm.normalize.result import Issue, NormalizeResult, error

CURRENCY_WORDS: dict[str, str] = {
    "kr": "SEK",
    "sek": "SEK",
    ":-": "SEK",
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "$": "USD",
    "usd": "USD",
    "nok": "NOK",
    "dkk": "DKK",
}
MAX_AMOUNT = Decimal(10) ** 15
_SEPARATORS = str.maketrans("", "", " \u00a0\u202f\u2007'")
_CURRENCY = re.compile(r"(?i)(kr\.?|sek|:-|€|eur|euro|\$|usd|nok|dkk)")


@dataclass(frozen=True)
class Money:
    minor: int
    currency: str


def normalize_amount(
    value: str | int | float | Decimal | None, currency: str = "SEK"
) -> NormalizeResult[Money]:
    if value is None:
        return NormalizeResult(None)
    if isinstance(value, bool):
        return error("invalid_amount")
    issues: list[Issue] = []
    if isinstance(value, int | float | Decimal):
        number = Decimal(str(value))
    else:
        text = str(value).strip()
        if not text:
            return NormalizeResult(None)
        for match in _CURRENCY.findall(text):
            currency = CURRENCY_WORDS.get(match.lower().rstrip("."), currency)
        text = _CURRENCY.sub("", text).translate(_SEPARATORS).strip()
        if text.endswith("-"):  # "1 200:-" leaves "1200-" only if ":" was eaten elsewhere
            text = text[:-1]
        if "," in text and "." in text:
            # "1.234,50" (Swedish/German) or "1,234.50" (English): the last one is decimal.
            if text.rfind(",") > text.rfind("."):
                text = text.replace(".", "").replace(",", ".")
            else:
                text = text.replace(",", "")
        elif re.fullmatch(r"-?\d{1,3}[,.]\d{3}", text):
            issues.append(Issue("ambiguous_amount", "warning", {}))
            text = text.replace(",", "").replace(".", "")
        else:
            text = text.replace(",", ".")
        try:
            number = Decimal(text)
        except InvalidOperation:
            return error("invalid_amount")
    # Beyond any real deal value (and beyond Decimal's default precision in minor units).
    if not number.is_finite() or abs(number) >= MAX_AMOUNT:
        return error("invalid_amount")
    if number < 0:
        issues.append(Issue("negative_amount", "warning", {}))
    minor = int((number * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return NormalizeResult(Money(minor, currency.upper()), tuple(issues))
