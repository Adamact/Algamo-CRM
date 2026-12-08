"""Match keys for companies, contacts and deals (#59): pure functions, no database.

The import planner (crm.imports.planner) builds them for staged rows, the batched
matcher (crm.dedupe.matcher) looks them up among existing records, and the Dubbletter
page (#63) and quick-add (#65) can reuse them.

Companies
- organisationsnummer: strong. Staged values keep `NNNNNN-NNNN` (#53); the key is the
  10 digits the `companies` table stores.
- domain, from Webbplats/Domän or from a contact's work email: strong only when neither
  side has a conflicting organisationsnummer. A corporate group often runs several AB
  on one domain, so the same domain with a different organisationsnummer is weak.
- the normalized name (crm.domain.company_name, mirrors `f_normalize_company_name`):
  weak.

Contacts
- any email, primary or extra, case-insensitive: strong.
- the LinkedIn profile (`linkedin.com/in/<slug>`): strong.
- first and last name at the same company: weak.

Deals
- the same company and the normalized deal name: weak.

Free-mail and ISP domains, plus the organization's own ignored domains
(crm.dedupe.settings), never become company keys.
"""

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from crm.dedupe.settings import is_ignored_domain
from crm.domain.company_name import normalize_company_name, unaccent
from crm.domain.contact_fields import FieldInvalid, normalize_domain
from crm.domain.org_number import normalize_org_number

_LINKEDIN_SLUG = re.compile(r"linkedin\.com/in/([^/?#\s]+)", re.IGNORECASE)
_SPACES = re.compile(r"\s+")


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def org_number_key(value: Any) -> str | None:
    """`556036-0793` → `5560360793`; None for anything that is not an org.nr."""
    text = _text(value)
    if not text:
        return None
    try:
        return normalize_org_number(text)
    except (FieldInvalid, ValueError):
        return None


def domain_key(value: Any, ignored: Collection[str] = ()) -> str | None:
    """The lowercase domain of a website or domain value; None for free-mail and
    ignored domains."""
    text = _text(value)
    if not text:
        return None
    try:
        domain = normalize_domain(text)
    except (FieldInvalid, ValueError):
        return None
    if not domain:
        return None
    domain = domain.lower()
    return None if is_ignored_domain(domain, ignored) else domain


def email_key(value: Any) -> str | None:
    text = _text(value)
    if not text or "@" not in text:
        return None
    return text.lower()


def email_domain(email: str | None, ignored: Collection[str] = ()) -> str | None:
    """The work domain of an email (`anna@exempel.example` → `exempel.example`); None for a
    free-mail or ignored domain."""
    if not email or "@" not in email:
        return None
    return domain_key(email.rsplit("@", 1)[1], ignored)


def linkedin_key(value: Any) -> str | None:
    """`https://www.linkedin.com/in/Anna-B/` → `anna-b`."""
    text = _text(value)
    if not text:
        return None
    match = _LINKEDIN_SLUG.search(text)
    return match.group(1).lower().rstrip("/") if match else None


def company_name_key(value: Any) -> str | None:
    return normalize_company_name(_text(value)) or None


def person_name_key(first: Any, last: Any) -> str | None:
    """ "Åsa Öberg" → "asa oberg"; None without a name."""
    parts = [p for p in (_text(first), _text(last)) if p]
    if not parts:
        return None
    return _SPACES.sub(" ", unaccent(" ".join(parts))).strip() or None


def deal_name_key(value: Any) -> str | None:
    text = _text(value)
    return _SPACES.sub(" ", unaccent(text)).strip() if text else None


@dataclass(frozen=True)
class CompanyKeys:
    org_number: str | None = None
    domain: str | None = None
    name: str | None = None

    def conflicts_with(self, org_number: str | None) -> bool:
        """Both sides have an organisationsnummer and they differ."""
        return bool(self.org_number and org_number and self.org_number != org_number)


@dataclass(frozen=True)
class ContactKeys:
    emails: tuple[str, ...] = ()
    linkedin: str | None = None
    name: str | None = None


def company_keys(
    values: Mapping[str, Any],
    ignored: Collection[str] = (),
    work_emails: Iterable[str | None] = (),
) -> CompanyKeys:
    """A company's keys. Without Webbplats/Domän, the first work-email domain of a contact
    on the same source row stands in for the domain."""
    domain = domain_key(values.get("domain"), ignored) or domain_key(
        values.get("website_url"), ignored
    )
    if domain is None:
        domain = next((d for d in (email_domain(e, ignored) for e in work_emails) if d), None)
    return CompanyKeys(
        org_number=org_number_key(values.get("org_number")),
        domain=domain,
        name=company_name_key(values.get("name")),
    )


def contact_emails(values: Mapping[str, Any]) -> tuple[str, ...]:
    """Every address of a staged contact, primary first, lowercase, without repeats."""
    found: list[str] = []
    for field in ("email", "extra_email"):
        raw = values.get(field)
        items = raw if isinstance(raw, list | tuple) else [raw]
        for item in items:
            key = email_key(item)
            if key and key not in found:
                found.append(key)
    return tuple(found)


def contact_keys(values: Mapping[str, Any]) -> ContactKeys:
    return ContactKeys(
        emails=contact_emails(values),
        linkedin=linkedin_key(values.get("linkedin_url")),
        name=person_name_key(values.get("first_name"), values.get("last_name")),
    )
