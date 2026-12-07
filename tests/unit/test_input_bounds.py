"""Input bounds that keep one request from stalling the API (security review 2026-12-06,
findings 3 and 4)."""

import time
from typing import Any

import pytest

from crm.core.errors import ApiError
from crm.domain.money import MAX_MINOR, InvalidAmount, parse_swedish_amount
from crm.kunder.custom_fields import _clean_value
from crm.quick_add.signature import parse_signature

NUMBER = {"key": "antal", "type": "number"}
MONEY = {"key": "belopp", "type": "money"}


async def clean(definition: dict[str, Any], value: Any) -> Any:
    # Number and money values never touch the connection or the context.
    return await _clean_value(None, None, definition, value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["1e10000000", "1e16", "-1e16", "1e-16", "1" * 51, 1e300])
async def test_number_fields_reject_huge_or_tiny_magnitudes_quickly(value: Any) -> None:
    started = time.perf_counter()
    with pytest.raises(ApiError):
        await clean(NUMBER, value)
    assert time.perf_counter() - started < 0.1


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1e15", 10**15), ("123,5", 123.5), ("1 000", 1000), (-42, -42), ("0.001", 0.001)],
)
async def test_number_fields_still_accept_ordinary_values(value: Any, expected: Any) -> None:
    assert await clean(NUMBER, value) == expected


async def test_money_fields_are_bounded_to_bigint_safe_ore() -> None:
    assert await clean(MONEY, MAX_MINOR) == MAX_MINOR
    with pytest.raises(ApiError):
        await clean(MONEY, MAX_MINOR + 1)


def test_parsed_amounts_are_bounded() -> None:
    assert parse_swedish_amount("10 000 000 000 000 kr") == MAX_MINOR
    with pytest.raises(InvalidAmount):
        parse_swedish_amount("10 000 000 000 001 kr")
    with pytest.raises(InvalidAmount):
        parse_swedish_amount("9" * 5000)


@pytest.mark.parametrize(
    "text",
    [
        "a" * 20_000,
        "a" + " " * 20_000 + "b",
        ("a" * 299 + "\n") * 68,
        ("a." * 150 + "\n") * 68,
        ("a@" * 150 + "\n") * 68,
        ("x | " * 75 + "\n") * 68,
    ],
)
def test_signature_parse_stays_fast_on_hostile_input(text: str) -> None:
    started = time.perf_counter()
    parse_signature(text)
    # Before the fix a single 20 KB line took ~12 s per pattern.
    assert time.perf_counter() - started < 1.5


def test_long_lines_still_yield_their_contact_details() -> None:
    result = parse_signature("Anna Berg\nanna.berg@exempelbygg.test " + "x" * 1000)
    assert result.contact["email"] == "anna.berg@exempelbygg.test"
