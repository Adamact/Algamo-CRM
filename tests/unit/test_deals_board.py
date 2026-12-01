"""The kanban board's Årsvärde and column cursors (#45)."""

import uuid

import pytest

from crm.domain.money import annualized_amount
from crm.kunder.deals_board import InvalidCursor, decode_cursor, encode_cursor


def test_arsvarde_sums_monthly_yearly_and_one_time_deals() -> None:
    deals = [(99_000, "monthly"), (1_000_000, "yearly"), (500_000, "one_time"), (None, "monthly")]
    values = [annualized_amount(amount, interval) for amount, interval in deals]
    # 990 kr/mån is 11 880 kr a year; a deal without an amount adds nothing.
    assert values == [1_188_000, 1_000_000, 500_000, None]
    assert sum(v for v in values if v is not None) == 2_688_000


def test_cursor_round_trip_and_garbage() -> None:
    row = uuid.uuid4()
    assert decode_cursor(encode_cursor("a0V", row)) == ("a0V", row)
    for garbage in ("", "inte-en-markör", encode_cursor("a0", row)[:-3]):
        with pytest.raises(InvalidCursor):
            decode_cursor(garbage)
