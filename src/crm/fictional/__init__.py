"""Fictional data (R2): names, emails, phone numbers, organisationsnummer and company names
that can never belong to a real person or company. Shared by the seeders (`crm.seed`) and
the test factories (`tests/factories`). Rules: docs/seeding.md.

Every generator takes a `random.Random` (usually `faker.random` of a seeded Faker), never
the global `random` module, so output is deterministic for a given seed.
"""

from crm.fictional.companies import company_domain, company_name
from crm.fictional.emails import email_for, is_reserved_domain, transliterate
from crm.fictional.names import has_swedish_letter, person_name
from crm.fictional.orgnr import fictional_orgnr, is_valid_orgnr_luhn
from crm.fictional.phones import FICTION_PHONE_RANGES, fiction_phone, is_fiction_phone

__all__ = [
    "FICTION_PHONE_RANGES",
    "company_domain",
    "company_name",
    "email_for",
    "fiction_phone",
    "fictional_orgnr",
    "has_swedish_letter",
    "is_fiction_phone",
    "is_reserved_domain",
    "is_valid_orgnr_luhn",
    "person_name",
    "transliterate",
]
