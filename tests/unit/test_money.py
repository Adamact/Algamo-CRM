"""Swedish amounts (#37) on the vectors shared with frontend/src/lib/money.test.ts."""

import json
from pathlib import Path

import pytest

from crm.domain.money import InvalidAmount, annualized_amount, parse_swedish_amount

VECTORS = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures/money_cases.json").read_text("utf-8")
)


@pytest.mark.parametrize(("text", "ore"), VECTORS["parse"])
def test_parse(text: str, ore: int | None) -> None:
    if ore is None:
        with pytest.raises(InvalidAmount):
            parse_swedish_amount(text)
    else:
        assert parse_swedish_amount(text) == ore


@pytest.mark.parametrize(("args", "ore"), VECTORS["annualized"])
def test_annualized(args: list, ore: int | None) -> None:  # type: ignore[type-arg]
    assert annualized_amount(*args) == ore
