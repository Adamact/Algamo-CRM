"""E-mail addresses as GDPR subjects (#115): one normal form, and a keyed hash for the
audit log.

    normalize_email(" Anna@Exempel-Å.example ")  # "anna@xn--exempel--h0a.example"

NFC, trimmed, lowercased, the domain in punycode, so `anna@exempel-å.example` and its
punycode form are the same subject. `email_hmac` gives the audit log a per-organization
identifier for an e-mail-only subject without storing the address (#116 reuses it).
"""

import hashlib
import hmac
import unicodedata
from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

if TYPE_CHECKING:
    from crm.core.config import Settings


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


# --- the suppression list (#116) ----------------------------------------------------------

_DEV_LABEL = b"crm:gdpr-suppression:dev-key"


class SuppressionKeyMissing(Exception):
    """`GDPR_SUPPRESSION_KEY` is not set on a staging or production server: nothing that
    needs a suppression hash (a permanent erasure, a replay) may run until it is."""


def suppression_key(settings: "Settings") -> bytes:
    """`GDPR_SUPPRESSION_KEY`. In development and tests a key derived from SESSION_SECRET
    stands in for a missing one; in staging and production a missing key raises
    SuppressionKeyMissing, so no erasure is ever recorded under a throwaway key."""
    configured = settings.gdpr_suppression_key
    if configured is not None:
        return configured.get_secret_value().encode()
    if settings.app_env not in ("development", "test"):
        raise SuppressionKeyMissing
    secret = settings.session_secret.get_secret_value().encode()
    return hmac.new(secret, _DEV_LABEL, hashlib.sha256).digest()


def email_hash(settings: "Settings", org_id: UUID, email: str) -> str:
    """How the suppression list recognises an address without storing it: HMAC-SHA256 of
    the normalized address with a per-organization key derived by HKDF from
    `GDPR_SUPPRESSION_KEY` and the organization id (hex, 64 chars). The same address in
    two organizations gives unrelated hashes. Raises ValueError for a non-address."""
    normal = normalize_email(email)
    if normal is None:
        raise ValueError("not an e-mail address")
    return hmac.new(_org_key(settings, org_id), normal.encode(), hashlib.sha256).hexdigest()


def _org_key(settings: "Settings", org_id: UUID) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"crm:gdpr-suppression:v1:" + str(org_id).encode(),
    ).derive(suppression_key(settings))


def email_hasher(settings: "Settings", org_id: UUID) -> Callable[[str], str | None]:
    """`email_hash` for many addresses of one organization, deriving its key once (#139:
    every address of an organization). The function gives None for a non-address."""
    key = _org_key(settings, org_id)

    def hash_one(email: str) -> str | None:
        normal = normalize_email(email)
        if normal is None:
            return None
        return hmac.new(key, normal.encode(), hashlib.sha256).hexdigest()

    return hash_one
