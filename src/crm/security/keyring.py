"""The keyring (#108): one shared way to store secrets encrypted at rest (Microsoft refresh
tokens in #67, later API keys, webhook secrets and integration credentials).

- `cryptography`'s MultiFernet over `TOKEN_ENCRYPTION_KEYS` (comma-separated Fernet keys,
  newest first): encryption always uses the newest key, decryption tries every key, so a
  new key can be prepended without logging anyone out or disconnecting a mailbox.
- **Binding.** Fernet has no associated data, so the plaintext is a small JSON envelope
  `{"bind": "<table>:<row id>:<column>", "v": "<secret>"}`. Decrypting with another
  binding raises KeyringBindingError: a ciphertext copied into another row or column is
  useless.
- **Registry.** Every encrypted column is registered with one line,
  `register_encrypted_column("mailbox_credentials", "id", "refresh_token")`, so
  `crm secrets-reencrypt` (crm.security.reencrypt) can rotate all of them.
- Errors never contain plaintext, ciphertext or key material.

Encrypted columns must be excluded from field history (`crm_track_history(..., exclude =>
'{refresh_token}')`): later issues call `assert_excluded_from_history` (a list) or
`crm.security.reencrypt.history_exclusion_problems(conn)` (the live trigger) in their tests.
"""

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from crm.core.config import Settings
from crm.core.errors import ApiError

SETTING = "TOKEN_ENCRYPTION_KEYS"


class KeyringError(Exception):
    """Encryption or decryption failed. The message never contains values or keys."""


class KeyringNotConfigured(KeyringError):
    pass


class KeyringBindingError(KeyringError):
    """The ciphertext belongs to another row or column."""


def bind_for(table: str, row_id: object, column: str) -> str:
    return f"{table}:{row_id}:{column}"


class Keyring:
    def __init__(self, keys: list[str]) -> None:
        if not keys:
            raise KeyringNotConfigured(f"{SETTING} is not set")
        try:
            self._fernets = [Fernet(key.encode()) for key in keys]
        except (ValueError, TypeError):
            raise KeyringError(f"{SETTING} contains an invalid Fernet key") from None
        self._multi = MultiFernet(self._fernets)

    def encrypt(self, value: str, bind: str) -> str:
        """Encrypt with the newest key; returns the token as text for a `text` column."""
        envelope = json.dumps({"bind": bind, "v": value}, separators=(",", ":"))
        return self._multi.encrypt(envelope.encode()).decode("ascii")

    def decrypt(self, token: str, bind: str) -> str:
        """Decrypt with any key; raises KeyringError (tampered, unknown key) or
        KeyringBindingError (another row or column)."""
        try:
            raw = self._multi.decrypt(token.encode("ascii"))
            envelope = json.loads(raw)
            stored_bind, value = envelope["bind"], envelope["v"]
        except (InvalidToken, ValueError, TypeError, KeyError, UnicodeError):
            raise KeyringError("the value cannot be decrypted with the configured keys") from None
        if stored_bind != bind:
            raise KeyringBindingError("the value belongs to another row or column")
        if not isinstance(value, str):
            raise KeyringError("the decrypted value has an unexpected shape")
        return value

    def is_current(self, token: str) -> bool:
        """Whether the token is already encrypted with the newest key."""
        try:
            self._fernets[0].decrypt(token.encode("ascii"))
        except (InvalidToken, ValueError, UnicodeError):
            return False
        return True

    def rotate(self, token: str) -> str:
        """Re-encrypt with the newest key (keeps the envelope, and so the binding)."""
        try:
            return self._multi.rotate(token.encode("ascii")).decode("ascii")
        except (InvalidToken, ValueError, UnicodeError):
            raise KeyringError("the value cannot be decrypted with the configured keys") from None


def keyring_from_settings(settings: Settings) -> Keyring:
    return _cached(tuple(settings.fernet_keys))


def keyring_or_unavailable(settings: Settings, purpose: str) -> Keyring:
    """The keyring for a request that stores a secret (an inbound form's, a webhook's).
    No or invalid TOKEN_ENCRYPTION_KEYS is the server's problem: 503 `unavailable`, logged
    with `purpose` and never a value, not a 500."""
    try:
        return keyring_from_settings(settings)
    except KeyringError:
        logging.getLogger("crm.security.keyring").error(
            "%s cannot be encrypted: check %s", purpose, SETTING
        )
        raise ApiError(503, "unavailable") from None


@lru_cache(maxsize=4)
def _cached(keys: tuple[str, ...]) -> Keyring:
    return Keyring(list(keys))


def check_keyring_at_startup(settings: Settings) -> None:
    """Production and staging refuse to start without valid keys; development and test may
    run without them until a registered column is used. The message names the variable,
    never a value."""
    if settings.app_env not in ("production", "staging"):
        return
    raw = settings.token_encryption_keys
    keys = [k.strip() for k in raw.get_secret_value().split(",")] if raw else []
    if not keys or not all(keys):
        raise KeyringNotConfigured(
            f"{SETTING} must be set to one or more Fernet keys in {settings.app_env}"
        )
    Keyring(keys)  # raises KeyringError on an invalid key, without printing it


# --- Registry of encrypted columns ------------------------------------------------------


Scope = Literal["org", "user", "global"]


@dataclass(frozen=True)
class EncryptedColumn:
    table: str
    id_column: str
    column: str
    # How `crm secrets-reencrypt` reaches the rows as crm_app: per organization
    # (`organization_id`, RLS), per user (`user_id`, the user-level context) or globally.
    scope: Scope = "org"
    # The binding is "<bind_prefix>:<row id>:<column>"; the table name by default.
    bind_prefix: str | None = None

    @property
    def prefix(self) -> str:
        return self.bind_prefix or self.table

    def bind(self, row_id: object) -> str:
        return bind_for(self.prefix, row_id, self.column)


_REGISTRY: dict[tuple[str, str], EncryptedColumn] = {}


def register_encrypted_column(
    table: str,
    id_column: str,
    column: str,
    bind_prefix: str | None = None,
    *,
    scope: Scope = "org",
) -> EncryptedColumn:
    spec = EncryptedColumn(table, id_column, column, scope, bind_prefix)
    _REGISTRY[(table, column)] = spec
    return spec


def unregister_encrypted_column(table: str, column: str) -> None:
    """For tests."""
    _REGISTRY.pop((table, column), None)


def encrypted_columns() -> list[EncryptedColumn]:
    return list(_REGISTRY.values())


def assert_excluded_from_history(excluded: set[str] | frozenset[str], table: str) -> None:
    """Raise AssertionError when a registered encrypted column of `table` is not in the
    history trigger's exclude list: secrets never go to record_events."""
    missing = sorted(
        spec.column
        for spec in _REGISTRY.values()
        if spec.table == table and spec.column not in excluded
    )
    if missing:
        raise AssertionError(f"{table}: encrypted columns not excluded from history: {missing}")
