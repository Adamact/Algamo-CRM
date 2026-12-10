"""Match keys, ignored domains and the update policy of the import planner (#59)."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from crm.dedupe.match_keys import (
    CompanyKeys,
    company_keys,
    company_name_key,
    contact_keys,
    deal_name_key,
    domain_key,
    email_domain,
    linkedin_key,
    org_number_key,
    person_name_key,
)
from crm.dedupe.settings import DedupeSettings, is_ignored_domain
from crm.imports.update_policy import FieldChange, apply_diff, field_diff, is_empty

# A free-mail address, built at run time (R2: no real address in the repository).
FREE_MAIL = "@" + "gmail.com"


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("432101-2348", "4321012348"),
        ("4321012348", "4321012348"),
        ("16432101-2348", "4321012348"),
        ("", None),
        (None, None),
        ("12", None),
    ],
)
def test_org_number_key(value: str | None, key: str | None) -> None:
    assert org_number_key(value) == key


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("https://www.Grossisten.example/om-oss", "grossisten.example"),
        ("www.grossisten.example", "grossisten.example"),
        ("grossisten.example", "grossisten.example"),
        ("gmail.com", None),
        ("https://www.hotmail.se", None),
        ("gmx.de", None),
        ("", None),
    ],
)
def test_domain_key_never_a_free_mail_domain(value: str, key: str | None) -> None:
    assert domain_key(value) == key


def test_ignored_domains_cover_subdomains() -> None:
    ignored = frozenset({"exempel.example"})
    assert is_ignored_domain("exempel.example", ignored)
    assert is_ignored_domain("stud.exempel.example", ignored)
    assert not is_ignored_domain("annatexempel.example", ignored)
    assert is_ignored_domain("gmail.com")
    assert domain_key("www.stud.exempel.example", ignored) is None
    assert email_domain("lisa@stud.exempel.example", ignored) is None
    assert email_domain("lisa@grossisten.example", ignored) == "grossisten.example"


def test_dedupe_settings_normalize_domains() -> None:
    found = DedupeSettings(
        ignored_domains=["https://Stud.Exempel.example/", "stud.exempel.example"]
    )
    assert found.ignored_domains == ["stud.exempel.example"]
    with pytest.raises(ValueError, match="not a domain"):
        DedupeSettings(ignored_domains=["inte en domän"])


def test_name_keys() -> None:
    assert company_name_key("Exempel Grossisten AB") == company_name_key(
        "Exempel Grossisten Aktiebolag"
    )
    assert person_name_key("Åsa", "Öberg") == person_name_key("Asa", "Oberg") == "asa oberg"
    assert person_name_key(None, "") is None
    assert deal_name_key("  Sponsring   2025 ") == "sponsring 2025"
    assert linkedin_key("https://www.linkedin.com/in/Anna-B/") == "anna-b"
    assert linkedin_key("https://www.linkedin.com/company/exempel") is None


def test_company_keys_take_the_domain_from_work_emails() -> None:
    keys = company_keys(
        {"name": "Exempel Grossisten AB"},
        frozenset(),
        ["asa" + FREE_MAIL, "asa.oberg@grossisten.example"],
    )
    assert keys.domain == "grossisten.example" and keys.org_number is None
    assert keys.name == company_name_key("Exempel Grossisten AB")


def test_a_different_org_number_conflicts() -> None:
    keys = CompanyKeys("4321012348", "grossisten.example", None)
    assert keys.conflicts_with("4555024688")
    assert not keys.conflicts_with("4321012348")
    assert not keys.conflicts_with(None)
    assert not CompanyKeys(None, "grossisten.example", None).conflicts_with("4555024688")


def test_contact_keys() -> None:
    keys = contact_keys(
        {
            "first_name": "Åsa",
            "last_name": "Öberg",
            "email": "Asa.Oberg@Grossisten.example",
            "extra_email": ["asa" + FREE_MAIL],
            "linkedin_url": "https://www.linkedin.com/in/asa-oberg",
        }
    )
    assert keys.emails == ("asa.oberg@grossisten.example", "asa" + FREE_MAIL)
    assert keys.linkedin == "asa-oberg" and keys.name == "asa oberg"


# --- the update policy -------------------------------------------------------------------


def test_fill_empty_only_fills() -> None:
    current = {"name": "Exempel Grossisten AB", "phone": None, "city": ""}
    incoming = {"name": "Exempel Grossisten Aktiebolag", "phone": "+46701740605", "city": "Örebro"}
    assert field_diff(current, incoming, "fill_empty") == [
        FieldChange("phone", None, "+46701740605"),
        FieldChange("city", "", "Örebro"),
    ]


def test_overwrite_replaces_but_never_clears() -> None:
    current = {"name": "Exempel Grossisten AB", "phone": "+46701740605", "city": "Örebro"}
    incoming = {"name": "Exempel Grossisten Aktiebolag", "phone": None, "city": "  "}
    assert field_diff(current, incoming, "overwrite") == [
        FieldChange("name", "Exempel Grossisten AB", "Exempel Grossisten Aktiebolag")
    ]


def test_overwrite_ignores_formatting_of_org_number_and_website() -> None:
    current = {"org_number": "4321012348", "website_url": "https://www.grossisten.example"}
    incoming = {"org_number": "432101-2348", "website_url": "grossisten.example"}
    assert field_diff(current, incoming, "overwrite") == []


def test_emails_are_only_added_and_notes_always_new() -> None:
    changes = field_diff(
        {},
        {
            "email": "ASA.OBERG@grossisten.example",
            "extra_email": ["asa" + FREE_MAIL],
            "import_note": "Från mässan",
            "company_name": "Exempel Grossisten AB",
            "company_group_key": "x:2",
        },
        "overwrite",
        current_emails=["asa.oberg@grossisten.example"],
    )
    assert changes == [
        FieldChange(
            "emails",
            ["asa.oberg@grossisten.example"],
            ["asa.oberg@grossisten.example", "asa" + FREE_MAIL],
        ),
        FieldChange("import_note", None, "Från mässan"),
    ]


FIELDS = st.sampled_from(["name", "phone", "city", "job_title", "description"])
VALUES = st.one_of(st.none(), st.just(""), st.just("  "), st.text(max_size=8), st.integers())
RECORDS = st.dictionaries(FIELDS, VALUES, max_size=5)


@settings(max_examples=300, deadline=None)
@given(current=RECORDS, incoming=RECORDS, policy=st.sampled_from(["fill_empty", "overwrite"]))
def test_the_policy_never_loses_a_value(current: dict, incoming: dict, policy: str) -> None:
    """Whatever the policy: a non-empty value is never cleared, an empty field the row
    fills is always filled, and fill_empty never touches a non-empty field."""
    result = apply_diff(current, field_diff(current, incoming, policy))  # type: ignore[arg-type]
    for field, old in current.items():
        if not is_empty(old):
            assert not is_empty(result[field])
            if policy == "fill_empty":
                assert result[field] == old
    for field, new in incoming.items():
        if not is_empty(new) and is_empty(current.get(field)):
            assert result[field] == new
        if is_empty(new):
            assert result.get(field) == current.get(field)
