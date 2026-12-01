"""The signature parser (#65) against a corpus of fictional signatures, plus edge cases."""

import json
import string
from pathlib import Path

import pytest

from crm.domain.org_number import luhn_valid
from crm.quick_add.signature import parse_signature

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "quick_add" / "signatures"
EXPECTED: dict[str, dict] = json.loads((CORPUS / "expected.json").read_text(encoding="utf-8"))
FIELDS = ("first_name", "last_name", "email", "phone", "mobile_phone", "company", "job_title")


def actual(name: str) -> dict:
    result = parse_signature((CORPUS / f"{name}.txt").read_text(encoding="utf-8"))
    return {**result.contact, "company": result.company.get("name"), **{
        "org_number": result.company.get("org_number")
    }}  # fmt: skip


def test_the_corpus_hit_rate_is_at_least_90_percent(capsys: pytest.CaptureFixture[str]) -> None:
    checks = hits = 0
    misses = []
    for name, expected in EXPECTED.items():
        got = actual(name)
        for key, value in expected.items():
            if key not in (*FIELDS, "org_number"):
                continue
            checks += 1
            if got.get(key) == value:
                hits += 1
            else:
                misses.append(f"{name}.{key}: {got.get(key)!r} != {value!r}")
    rate = hits / checks
    with capsys.disabled():
        print(
            f"\nsignature corpus: {hits}/{checks} fields ({rate:.0%}), {len(EXPECTED)} signatures"
        )
    assert len(EXPECTED) >= 20
    assert rate >= 0.9, misses


def personnummer() -> str:
    for digit in string.digits:
        candidate = f"811218-987{digit}"
        if luhn_valid(candidate.replace("-", "")):
            return candidate
    raise AssertionError


def test_a_personnummer_is_dropped_unless_labelled_org_nr() -> None:
    pnr = personnummer()
    unlabelled = parse_signature(f"Mvh\nNils Ek\nEk Konsult\n{pnr}\nnils@ekkonsult.test")
    labelled = parse_signature(f"Mvh\nNils Ek\nEnskild firma\nOrg.nr {pnr}\nnils@ekkonsult.test")

    assert "org_number" not in unlabelled.company
    assert labelled.company["org_number"] == pnr


def test_free_mail_never_becomes_a_company_domain() -> None:
    address = "karin.soderberg" + "@" + "gmail.com"
    result = parse_signature(f"Mvh\nKarin Söderberg\n070-174 06 10\n{address}")

    assert result.contact["email"] == address
    assert "domain" not in result.company and "name" not in result.company


def test_a_company_from_the_domain_is_marked_to_check() -> None:
    result = parse_signature("Hälsningar\nPer Holm\nper@holmsbygg.test")

    assert result.company == {"domain": "holmsbygg.test", "name": "Holmsbygg"}
    assert "company.name" in result.check


def test_quoted_replies_and_disclaimers_are_ignored() -> None:
    text = (
        "Mvh\nAnna Berg\nanna@exempel.test\n\nFrån: Erik Lund <erik@annat.test>\n"
        "Erik Lund\nVD\n070-174 06 20"
    )
    result = parse_signature(text)

    assert result.contact == {
        "email": "anna@exempel.test",
        "first_name": "Anna",
        "last_name": "Berg",
    }


def test_linkedin_company_and_profile_urls() -> None:
    result = parse_signature(
        "Mvh\nIda Wallin\nse.linkedin.com/in/ida-wallin-1a2b3c?trk=x\n"
        "https://www.linkedin.com/company/wallins-grossist/"
    )

    assert result.contact["linkedin_url"].endswith("/in/ida-wallin-1a2b3c")
    assert result.company["linkedin_url"].endswith("/company/wallins-grossist")
