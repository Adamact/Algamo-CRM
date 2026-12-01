"""Organisationsnummer (#53): a thin adapter over crm.domain.org_number (#34), which owns
the rules and the check digit. This module only adds the import input forms the company
form does not need: the `16` prefix, a VAT number (`SE556000123401`) and numeric Excel
cells. Output `556000-1234`."""

import re

from crm.domain import org_number as rules
from crm.normalize.result import NormalizeResult, error, warning
from crm.normalize.text import clean

_VAT = re.compile(r"^SE(\d{10})01$", re.IGNORECASE)


def _input_text(value: str | int | float) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return f"{value:010d}"
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):010d}"
    text = clean(str(value)).replace(" ", "")
    vat = _VAT.match(text)
    return vat.group(1) if vat else text


def normalize_org_number(value: str | int | float | None) -> NormalizeResult[str]:
    if value is None or (isinstance(value, str) and not clean(value)):
        return NormalizeResult(None)
    result = rules.validate_org_number(_input_text(value))
    if not result.ok or result.formatted is None:
        return error("invalid_org_number", reason=result.reason)
    if result.kind == "personal_identity_number":
        # An enskild firma uses its owner's personnummer: sensitive personal data.
        return warning(result.formatted, "org_number_is_personal_id")
    return NormalizeResult(result.formatted)
