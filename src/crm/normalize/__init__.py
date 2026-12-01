"""One normalization library (#53) for import (#54, #59), merge (#62), export (#64) and
quick-add (#65), so `070-123 45 67` and `+46701234567` are the same phone everywhere.

Pure Python: no database, network or file I/O, safe in the API, the worker and tests.
Every normalizer returns `NormalizeResult(value, issues)`; an issue's `code` is an i18n
key (R5), never Swedish text. The browser twins (CSV escaping, the personnummer detector)
live in frontend/src/lib/normalize/ and share tests/fixtures/normalize/vectors.json.
"""

from crm.normalize.amounts import Money, normalize_amount
from crm.normalize.booleans import normalize_boolean
from crm.normalize.csv_safety import escape_csv_cell, unescape_csv_cell
from crm.normalize.dates import excel_serial_to_date, normalize_date
from crm.normalize.email import display_email, normalize_email, normalize_emails
from crm.normalize.entities import validate_company, validate_contact, validate_deal
from crm.normalize.linkedin import normalize_linkedin
from crm.normalize.names import (
    LEGAL_SUFFIXES,
    PersonName,
    person_name_key,
    split_full_name,
    tidy_name,
)
from crm.normalize.org_number import normalize_org_number
from crm.normalize.personal_id import looks_like_personal_id
from crm.normalize.phone import display_phone, is_swedish_mobile, normalize_phone
from crm.normalize.result import Issue, NormalizeResult
from crm.normalize.text import normalize_text
from crm.normalize.web import normalize_domain

__all__ = [
    "LEGAL_SUFFIXES",
    "Issue",
    "Money",
    "NormalizeResult",
    "PersonName",
    "display_email",
    "display_phone",
    "escape_csv_cell",
    "excel_serial_to_date",
    "is_swedish_mobile",
    "looks_like_personal_id",
    "normalize_amount",
    "normalize_boolean",
    "normalize_date",
    "normalize_domain",
    "normalize_email",
    "normalize_emails",
    "normalize_linkedin",
    "normalize_org_number",
    "normalize_phone",
    "normalize_text",
    "person_name_key",
    "split_full_name",
    "tidy_name",
    "unescape_csv_cell",
    "validate_company",
    "validate_contact",
    "validate_deal",
]
