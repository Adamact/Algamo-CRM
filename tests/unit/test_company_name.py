"""Company name normalization and the free-mail list (#42)."""

import pytest

from crm.domain.company_name import normalize_company_name
from crm.domain.free_mail_domains import is_free_mail_domain

# Shared with the SQL comparison in tests/integration/kunder/test_duplicates.py.
NAMES = {
    "Exempel Bygg AB": "exempel bygg",
    "EXEMPEL BYGG (publ)": "exempel bygg",
    "Exempel-Bygg i Sverige AB": "exempel bygg",
    "Åkesson Trä AB": "akesson tra",
    "Ängsbacka Ek. För.": "angsbacka",
    "Café Öresund ekonomisk förening": "cafe oresund",
    "Nordic Group Sweden": "nordic",
    "Koncernbolaget HB": "koncernbolaget",
    "Bygg & Måleri KB": "bygg maleri",
    "AB": "",
    "Abba Konsult": "abba konsult",
    "Sverigehuset Aktiebolag": "sverigehuset",
    "  Ö-vik   Data  ": "o vik data",
}


@pytest.mark.parametrize(("name", "expected"), NAMES.items())
def test_normalize_company_name(name: str, expected: str) -> None:
    assert normalize_company_name(name) == expected


def test_the_three_spellings_normalize_alike() -> None:
    spellings = {"Exempel Bygg AB", "EXEMPEL BYGG (publ)", "Exempel-Bygg i Sverige AB"}
    assert len({normalize_company_name(s) for s in spellings}) == 1


@pytest.mark.parametrize(
    ("domain", "free"),
    [
        ("gmail.com", True),
        ("Hotmail.SE", True),
        ("mail.telia.com", True),
        ("exempel.test", False),
        ("gmail.com.exempel.test", False),
        (None, False),
    ],
)
def test_free_mail_domains(domain: str | None, free: bool) -> None:
    assert is_free_mail_domain(domain) is free
