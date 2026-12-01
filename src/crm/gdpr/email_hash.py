"""E-mail addresses as GDPR subjects (#115): one normal form, and a keyed hash for the
audit log.

    normalize_email(" Anna@Exempel-Å.example ")  # "anna@xn--exempel--ywa.example"

NFC, trimmed, lowercased, the domain in punycode, so `anna@exempel-å.example` and its
punycode form are the same subject. `email_hmac` gives the audit log a per-organization
identifier for an e-mail-only subject without storing the address (#116 reuses it).
"""

import hashlib
import hmac
import unicodedata
from uuid import UUID


def normalize_email(value: str | None) -> str | None:
    """The address in normal form, or None when it is not an address."""
    if not value:
        return None
    text = unicodedata.normalize("NFC", value).strip().lower()
    local, at, domain = text.rpartition("@")
    if not at or not local or not domain or " " in text:
        return None
    try:
        ascii_domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return f"{local}@{ascii_domain}"


def unicode_email(value: str) -> str:
    """The same address with a Unicode domain (how person_emails may store it)."""
    local, _, domain = value.rpartition("@")
    try:
        return f"{local}@{domain.encode('ascii').decode('idna')}"
    except UnicodeError:
        return value


def email_hmac(secret: bytes, org_id: UUID, email: str) -> str:
    """A per-organization keyed hash of a normalized address (hex, 64 chars)."""
    key = hmac.new(secret, f"gdpr:{org_id}".encode(), hashlib.sha256).digest()
    return hmac.new(key, email.encode(), hashlib.sha256).hexdigest()
