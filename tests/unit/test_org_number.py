"""Organisationsnummer rules (#34), on the shared vectors in tests/fixtures.

No real organisationsnummer or personnummer is hard-coded (public repo, R2): the vectors
hold fictional 9-digit bases and the check digit is computed here.
"""

import json
import random
from pathlib import Path
from typing import Any

import pytest

from crm.domain.org_number import (
    check_digit,
    format_org_number,
    luhn_valid,
    normalize_org_number,
    validate_org_number,
)
from crm.fictional.orgnr import fictional_valid_orgnr

CASES = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures/org_number_cases.json").read_text("utf-8")
)["cases"]


def expand(case: dict[str, Any]) -> tuple[str, str | None]:
    """The input with the check digit filled in, and the expected 10-digit value."""
    base = case.get("base")
    if base is None:
        return case["input"], None
    digit = check_digit(base)
    if case.get("check") == "wrong":
        digit = str((int(digit) + 1) % 10)
    full = base + digit
    text = case["input"].replace("{d10}", full).replace("{d6}", full[:6]).replace("{d4}", full[6:])
    return text, full


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_vector(case: dict[str, Any]) -> None:
    text, full = expand(case)
    result = validate_org_number(text)
    expect = case["expect"]

    assert result.ok is expect["ok"]
    if expect["ok"]:
        assert full is not None
        assert (result.value, result.formatted) == (full, format_org_number(full))
        assert (result.kind, result.group_key) == (expect["kind"], expect["group_key"])
        # Normalizing and formatting is idempotent.
        once = format_org_number(normalize_org_number(text) or "")
        assert format_org_number(normalize_org_number(once) or "") == once
    else:
        assert result.reason == expect["reason"]
        assert result.value is None


def test_none_is_empty() -> None:
    assert validate_org_number(None).reason == "empty"


def test_non_ascii_digits_are_not_digits() -> None:
    assert normalize_org_number("٤٦٢٠٠٠١٢٣٤") is None


def test_check_digit_makes_a_luhn_valid_number() -> None:
    for nine in ("462000123", "000000000", "999999999"):
        assert luhn_valid(nine + check_digit(nine))


def test_fictional_valid_numbers_validate_but_belong_to_no_group() -> None:
    rng = random.Random(7)
    for _ in range(50):
        result = validate_org_number(fictional_valid_orgnr(rng))
        assert result.ok and result.kind == "legal_entity" and result.group_key is None
