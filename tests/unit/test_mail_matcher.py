"""Matching email participants to one organization's data (#77): primary and additional
contact emails (any case), IDN domains, company by domain and subdomain, free-mail
domains never matching a company, members tagged and never treated as contacts."""

import uuid

import pytest

from crm.mail import free_email_domains
from crm.mail.free_email_domains import is_free_email_domain
from crm.mail.ingest.matcher import OrgDirectory, is_relevant, match
from crm.mail.ingest.normalize import normalize_address, parent_domains
from crm.mail.provider import Address, ProviderMessage

BERTIL, BERTIL_CO = uuid.uuid4(), uuid.uuid4()
ANNA = uuid.uuid4()
GROSSISTEN = uuid.uuid4()
AKERI = uuid.uuid4()

DIRECTORY = OrgDirectory(
    contacts={
        "bertil.bok@exempel-grossisten.example": (BERTIL, BERTIL_CO),
        "bertil.privat@exempel.test": (BERTIL, BERTIL_CO),
        "info@xn--keri-poa.test": (AKERI, None),
    },
    members={"anna.berg@example.com": ANNA},
    company_domains={"exempel-grossisten.example": GROSSISTEN},
)


def message(sender: str, *to: str, cc: tuple[str, ...] = ()) -> ProviderMessage:
    return ProviderMessage(
        provider_message_id="m1",
        internet_message_id="<m1@exempel.example>",
        conversation_id="c1",
        is_draft=False,
        folder_id="inbox",
        subject="Hej",
        body_preview="",
        from_=Address(sender),
        to=tuple(Address(a) for a in to),
        cc=tuple(Address(a) for a in cc),
    )


def by_address(msg: ProviderMessage, directory: OrgDirectory = DIRECTORY) -> dict:
    return {p.address: p for p in match(msg, directory)}


def test_primary_and_additional_emails_match_in_any_case() -> None:
    found = by_address(message("Bertil.Bok@Exempel-Grossisten.EXAMPLE", "anna.berg@example.com"))
    bertil = found["bertil.bok@exempel-grossisten.example"]
    assert (bertil.contact_id, bertil.company_id, bertil.matched_by) == (
        BERTIL,
        BERTIL_CO,
        "contact",
    )
    other = by_address(message("  BERTIL.PRIVAT@exempel.test ", "anna.berg@example.com"))
    assert other["bertil.privat@exempel.test"].contact_id == BERTIL


def test_an_idn_domain_matches_its_ascii_form() -> None:
    assert normalize_address("Info@Åkeri.test") == "info@xn--keri-poa.test"
    found = by_address(message("info@åkeri.test", "anna.berg@example.com"))
    assert found["info@xn--keri-poa.test"].contact_id == AKERI


def test_plus_addressing_is_kept() -> None:
    found = by_address(
        message("bertil.bok+crm@exempel-grossisten.example", "anna.berg@example.com")
    )
    participant = found["bertil.bok+crm@exempel-grossisten.example"]
    assert participant.contact_id is None and participant.matched_by == "company_domain"


def test_company_by_domain_and_subdomain() -> None:
    found = by_address(message("lager@nord.exempel-grossisten.example", "anna.berg@example.com"))
    participant = found["lager@nord.exempel-grossisten.example"]
    assert (participant.company_id, participant.matched_by) == (GROSSISTEN, "company_domain")
    assert parent_domains("a.b.exempel.se") == ["a.b.exempel.se", "b.exempel.se", "exempel.se"]


def test_free_mail_domains_never_match_a_company(monkeypatch: pytest.MonkeyPatch) -> None:
    assert is_free_email_domain("Gmail.com") and is_free_email_domain("telia.com")
    # A reserved test domain stands in for a free-mail provider (R2: no real domains).
    monkeypatch.setattr(free_email_domains, "FREE_EMAIL_DOMAINS", frozenset({"gratispost.test"}))
    directory = OrgDirectory(
        members=DIRECTORY.members, company_domains={"gratispost.test": uuid.uuid4()}
    )
    sent = message("nisse@gratispost.test", "anna.berg@example.com")
    assert by_address(sent, directory)["nisse@gratispost.test"].matched_by is None
    assert not is_relevant(match(sent, directory))


def test_company_matching_can_be_turned_off() -> None:
    off = OrgDirectory(
        contacts=DIRECTORY.contacts,
        members=DIRECTORY.members,
        company_domains=DIRECTORY.company_domains,
        match_company_domain=False,
    )
    found = by_address(message("lager@exempel-grossisten.example", "anna.berg@example.com"), off)
    assert found["lager@exempel-grossisten.example"].matched_by is None


def test_members_are_tagged_and_never_contacts() -> None:
    with_member_contact = OrgDirectory(
        contacts={"anna.berg@example.com": (uuid.uuid4(), None)},
        members={"anna.berg@example.com": ANNA},
    )
    found = by_address(message("anna.berg@example.com", "kollega@example.com"), with_member_contact)
    anna = found["anna.berg@example.com"]
    assert anna.member_user_id == ANNA and anna.contact_id is None and anna.matched_by is None


def test_relevance() -> None:
    internal = message("anna.berg@example.com", "anna.berg@example.com")
    assert not is_relevant(match(internal, DIRECTORY))
    unknown = message("okand@exempel.test", "anna.berg@example.com")
    assert not is_relevant(match(unknown, DIRECTORY))
    known = message("anna.berg@example.com", cc=("bertil.bok@exempel-grossisten.example",))
    assert is_relevant(match(known, DIRECTORY))


def test_each_address_once_per_role_and_invalid_ones_dropped() -> None:
    msg = message("anna.berg@example.com", "x@exempel.test", "X@Exempel.test", "inte en adress")
    roles = [(p.role, p.address) for p in match(msg, DIRECTORY)]
    assert roles == [("from", "anna.berg@example.com"), ("to", "x@exempel.test")]
