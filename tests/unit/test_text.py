import unicodedata

import pytest

from crm.core.text import normalize_email


def test_normalize_email_trims_and_lowercases_swedish_letters() -> None:
    assert normalize_email(" Åsa.Öberg@Exempel.TEST ") == "åsa.öberg@exempel.test"


def test_normalize_email_composes_decomposed_characters() -> None:
    decomposed = unicodedata.normalize("NFD", "Åsa@exempel.test")

    assert normalize_email(decomposed) == "åsa@exempel.test"


@pytest.mark.parametrize(
    "value", ["kalle@exempel.test", "KALLE@EXEMPEL.TEST", "\tkalle@exempel.test\n"]
)
def test_normalize_email_is_idempotent(value: str) -> None:
    once = normalize_email(value)

    assert normalize_email(once) == once == "kalle@exempel.test"
