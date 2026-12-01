"""Properties of the normalization library (#53), checked with Hypothesis: every normalizer
is idempotent (normalizing a normalized value changes nothing) and never raises on
arbitrary text."""

import string
from collections.abc import Callable
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from crm.normalize import (
    escape_csv_cell,
    looks_like_personal_id,
    normalize_amount,
    normalize_boolean,
    normalize_date,
    normalize_domain,
    normalize_email,
    normalize_emails,
    normalize_linkedin,
    normalize_org_number,
    normalize_phone,
    normalize_text,
    person_name_key,
    split_full_name,
    tidy_name,
    unescape_csv_cell,
    validate_company,
    validate_contact,
    validate_deal,
)

# Text shaped like spreadsheet cells: digits, separators, letters incl. å/ä/ö, @, URLs.
CELL = st.text(
    alphabet=st.sampled_from(
        list(string.digits)
        + list(" -+().,:;/@_%=#'\"<>")
        + list("abcdeåäöABCÅÄÖxyz")
        + [chr(0xA0), chr(9)]
    ),
    max_size=40,
)
ANY_TEXT = st.one_of(st.text(max_size=60), CELL)

STRING_NORMALIZERS: dict[str, Callable[[Any], Any]] = {
    "text": normalize_text,
    "email": normalize_email,
    "phone": normalize_phone,
    "org_number": normalize_org_number,
    "domain": normalize_domain,
    "linkedin": normalize_linkedin,
}


@settings(max_examples=300, deadline=None)
@given(ANY_TEXT)
def test_string_normalizers_are_idempotent(value: str) -> None:
    for name, normalize in STRING_NORMALIZERS.items():
        first = normalize(value).value
        if first is not None:
            assert normalize(first).value == first, (name, value, first)


@settings(max_examples=300, deadline=None)
@given(ANY_TEXT)
def test_nothing_raises_on_arbitrary_text(value: str) -> None:
    for normalize in (
        *STRING_NORMALIZERS.values(),
        normalize_emails,
        normalize_date,
        normalize_amount,
        normalize_boolean,
        looks_like_personal_id,
        split_full_name,
        tidy_name,
        escape_csv_cell,
        unescape_csv_cell,
    ):
        normalize(value)
    validate_company({"name": value, "phone": value, "org_number": value, "domain": value})
    validate_contact({"full_name": value, "email": value, "linkedin_url": value})
    validate_deal({"name": value, "amount": value, "expected_close_date": value})


@settings(max_examples=300, deadline=None)
@given(ANY_TEXT)
def test_dates_and_names_are_idempotent(value: str) -> None:
    parsed = normalize_date(value).value
    if parsed is not None:
        assert normalize_date(parsed).value == parsed
    tidied = tidy_name(value)
    assert tidy_name(tidied) == tidied
    key = person_name_key(value, None)
    assert person_name_key(key, None) == key


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=40))
def test_csv_escaping_round_trips(value: str) -> None:
    assert unescape_csv_cell(escape_csv_cell(value)) == value


@pytest.mark.parametrize("value", ["'@anna", "''=1+1", "'-5", "'" * 5 + "+46", "'\tx", "'", "''"])
def test_csv_escaping_round_trips_text_that_starts_with_an_apostrophe(value: str) -> None:
    escaped = escape_csv_cell(value)

    assert unescape_csv_cell(escaped) == value
    # Still never a formula for the spreadsheet: an escaped cell starts with an apostrophe.
    assert escaped.startswith("'")
