"""Quote numbers, default titles and list cursors (#119)."""

import pytest

from crm.core.errors import ApiError
from crm.kunder import quotes


def test_quote_numbers_are_padded_to_four_digits_and_grow_past_them() -> None:
    assert quotes.format_quote_number(2026, 7) == "OFF-2026-0007"
    assert quotes.format_quote_number(2026, 12345) == "OFF-2026-12345"


def test_the_default_title_uses_an_en_dash() -> None:
    assert quotes.default_title("Attestro Kontroll") == "Attestro Kontroll \N{EN DASH} offert"


def test_cursors_round_trip_and_reject_garbage() -> None:
    from uuid import uuid4

    id_ = uuid4()
    for value in ("infinity", "2026-12-08", "2026-12-08 10:00:00+01", "-1", "Ängsbacka"):
        assert quotes.decode_cursor(quotes.encode_cursor(value, id_)) == (value, id_)
    for garbage in ("", "not-a-cursor", "W10", quotes.encode_cursor("x", id_)[:-3]):
        with pytest.raises(ApiError):
            quotes.decode_cursor(garbage)


def test_every_sort_key_is_a_quote_column() -> None:
    assert set(quotes.SORTS) <= set(quotes.QUOTE.fields) | {"created_at", "updated_at"}
