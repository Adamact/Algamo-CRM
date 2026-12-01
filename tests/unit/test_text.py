import unicodedata

import pytest

from crm.core.text import is_email_address, normalize_email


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


@pytest.mark.parametrize(
    "value",
    [
        "kalle@exempel.test",
        "åsa.öberg@exempel.test",
        "k+crm@sub.exempel.test",
        "o'neil@exempel.test",
    ],
)
def test_single_addresses_are_accepted(value: str) -> None:
    assert is_email_address(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "kalle",
        "@exempel.test",
        "kalle@",
        "kalle@exempel",
        "kalle@.test",
        "kalle@exempel..test",
        "kalle@@exempel.test",
        "a@exempel.test,b@exempel.test",
        "a@exempel.test;b@exempel.test",
        "a@exempel.test b@exempel.test",
        "kalle @exempel.test",
        "Kalle <kalle@exempel.test>",
        "kalle@exempel.test" + chr(10) + "Bcc: b@exempel.test",
        "kalle@exempel.test" + chr(0),
        "kalle@exempel.test" + chr(0x2028),
        '"a b"@exempel.test',
        "x" * 65 + "@exempel.test",
        "kalle@" + "x" * 250 + ".test",
    ],
)
def test_lists_separators_and_malformed_addresses_are_refused(value: str) -> None:
    assert not is_email_address(value)
