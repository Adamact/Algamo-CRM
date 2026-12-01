"""Matching an email's participants to one organization's contacts, companies and
members (#77). Pure: the ingestor loads that organization's `OrgDirectory` first.

Per address, in this order:
1. **Member**: a member's login or connected-mailbox address. Tagged with
   `member_user_id`, never treated as a contact.
2. **Contact**: the primary or an additional email of a Kontaktperson (with the contact's
   company).
3. **Company**: when the organization matches on company domains (default on), the
   address's domain or a parent domain is a Företag's domain. Free-mail domains
   (gmail.com, telia.com, ...) never match.

`is_relevant` decides whether the organization stores the message at all: at least one
participant who is not a member matched a contact or a company.
"""

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from crm.mail.free_email_domains import is_free_email_domain
from crm.mail.ingest.normalize import domain_of, normalize_address, parent_domains
from crm.mail.provider import Address, ProviderMessage

Role = Literal["from", "to", "cc", "bcc"]
MatchedBy = Literal["contact", "company_domain", "conversation"]


@dataclass(frozen=True)
class OrgDirectory:
    """What one organization knows about the addresses on a page of messages. Keys are
    normalized addresses (ASCII domains) and domains."""

    contacts: dict[str, tuple[UUID, UUID | None]] = field(default_factory=dict)
    members: dict[str, UUID] = field(default_factory=dict)
    company_domains: dict[str, UUID] = field(default_factory=dict)
    match_company_domain: bool = True


@dataclass(frozen=True)
class Participant:
    role: Role
    address: str
    display_name: str | None
    contact_id: UUID | None = None
    company_id: UUID | None = None
    member_user_id: UUID | None = None
    matched_by: MatchedBy | None = None


def participants(message: ProviderMessage) -> list[tuple[Role, str, str | None]]:
    """(role, normalized address, display name), each address once per role."""
    entries: list[tuple[Role, Address | None]] = [("from", message.from_)]
    entries += [("to", a) for a in message.to]
    entries += [("cc", a) for a in message.cc]
    entries += [("bcc", a) for a in message.bcc]
    seen: set[tuple[str, str]] = set()
    found: list[tuple[Role, str, str | None]] = []
    for role, entry in entries:
        if entry is None:
            continue
        address = normalize_address(entry.address)
        if address is None or (role, address) in seen:
            continue
        seen.add((role, address))
        found.append((role, address, entry.name))
    return found


def company_for_domain(domain: str, directory: OrgDirectory) -> UUID | None:
    if not directory.match_company_domain or is_free_email_domain(domain):
        return None
    for candidate in parent_domains(domain):
        if is_free_email_domain(candidate):
            return None
        if candidate in directory.company_domains:
            return directory.company_domains[candidate]
    return None


def match(message: ProviderMessage, directory: OrgDirectory) -> list[Participant]:
    matched: list[Participant] = []
    for role, address, name in participants(message):
        member = directory.members.get(address)
        if member is not None:
            matched.append(Participant(role, address, name, member_user_id=member))
            continue
        contact = directory.contacts.get(address)
        if contact is not None:
            contact_id, company_id = contact
            matched.append(
                Participant(role, address, name, contact_id, company_id, None, "contact")
            )
            continue
        company = company_for_domain(domain_of(address), directory)
        if company is not None:
            matched.append(Participant(role, address, name, None, company, None, "company_domain"))
            continue
        matched.append(Participant(role, address, name))
    return matched


def is_relevant(matched: list[Participant]) -> bool:
    return any(p.member_user_id is None and p.matched_by is not None for p in matched)


def all_addresses(messages: list[ProviderMessage]) -> set[str]:
    return {address for message in messages for _, address, _ in participants(message)}
