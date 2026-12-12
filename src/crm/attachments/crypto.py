"""Per-file encryption of stored attachments (#122).

Each file gets a fresh Fernet key. The file on disk is that key's token of the content (it
never starts with `%PDF-`); the key itself is stored in `attachments.key_enc`, encrypted
with the shared keyring (#108) and bound to the row. So:

- a copied disk or files backup is unreadable without the database and the keyring;
- key rotation re-encrypts one short column, not every file;
- deleting the row (a GDPR erasure, #116) makes the file unreadable at once.
"""

from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken

from crm.attachments.entity import FILE_KEY
from crm.security.keyring import Keyring


class AttachmentUnreadable(Exception):
    """The stored file cannot be decrypted with its key (tampered, or the wrong file)."""


def seal(keyring: Keyring, attachment_id: UUID, content: bytes) -> tuple[bytes, str]:
    """(the bytes to store, the encrypted key for `key_enc`)."""
    key = Fernet.generate_key()
    key_enc = keyring.encrypt(key.decode("ascii"), FILE_KEY.bind(attachment_id))
    return Fernet(key).encrypt(content), key_enc


def open_sealed(keyring: Keyring, attachment_id: UUID, key_enc: str, stored: bytes) -> bytes:
    key = keyring.decrypt(key_enc, FILE_KEY.bind(attachment_id))
    try:
        return Fernet(key.encode("ascii")).decrypt(stored)
    except (InvalidToken, ValueError) as error:
        raise AttachmentUnreadable("the stored file cannot be decrypted") from error
