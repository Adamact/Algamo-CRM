"""API key format and hashing (#135). Pure functions; the database side is in
crm.public_api.key_admin (settings) and crm.public_api.auth (requests).

A key is `algcrm_<prefix>_<secret>`:

- `prefix`: 8 base62 characters, unique across organizations, shown in Inställningar → API
  so an admin can tell keys apart (and find one in a script's configuration);
- `secret`: 32 random bytes from `secrets`, in base62, always 43 characters.

Only `hash_key(key)`, the SHA-256 of the whole key, is stored. The key has 256 bits of
entropy, so a fast hash is fine (no password hashing needed), and the lookup by prefix
followed by `hmac.compare_digest` keeps the comparison constant-time.
"""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

KEY_PREFIX = "algcrm"
PREFIX_LENGTH = 8
SECRET_BYTES = 32
# 62**43 > 2**256, so every 32-byte value fits in 43 base62 digits.
SECRET_LENGTH = 43
BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

KEY_PATTERN = re.compile(
    rf"^{KEY_PREFIX}_(?P<prefix>[0-9A-Za-z]{{{PREFIX_LENGTH}}})"
    rf"_(?P<secret>[0-9A-Za-z]{{{SECRET_LENGTH}}})$"
)


def base62(data: bytes, length: int) -> str:
    """`data` as a big-endian number in base62, left-padded with "0" to `length`."""
    number = int.from_bytes(data, "big")
    digits = []
    while number:
        number, remainder = divmod(number, 62)
        digits.append(BASE62[remainder])
    encoded = "".join(reversed(digits)).rjust(length, "0")
    if len(encoded) > length:
        raise ValueError("value does not fit in the requested length")
    return encoded


def new_prefix() -> str:
    return "".join(secrets.choice(BASE62) for _ in range(PREFIX_LENGTH))


@dataclass(frozen=True)
class NewKey:
    key: str
    prefix: str
    hash: bytes


def generate_key(prefix: str | None = None) -> NewKey:
    """A new key; the caller stores `prefix` and `hash` and shows `key` once."""
    prefix = prefix or new_prefix()
    secret = base62(secrets.token_bytes(SECRET_BYTES), SECRET_LENGTH)
    key = f"{KEY_PREFIX}_{prefix}_{secret}"
    return NewKey(key=key, prefix=prefix, hash=hash_key(key))


def hash_key(key: str) -> bytes:
    return hashlib.sha256(key.encode("ascii")).digest()


def parse_prefix(key: str) -> str | None:
    """The prefix of a well-formed key, or None."""
    match = KEY_PATTERN.fullmatch(key)
    return match.group("prefix") if match else None


def matches(key: str, stored_hash: bytes) -> bool:
    """Constant-time comparison of the key's hash with the stored one."""
    return hmac.compare_digest(hash_key(key), bytes(stored_hash))
