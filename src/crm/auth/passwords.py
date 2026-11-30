"""Password hashing (argon2id with library defaults) and the password policy."""

import secrets
from dataclasses import dataclass
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from crm.core.text import normalize_email

MIN_LENGTH = 12
MAX_LENGTH = 256

_hasher = PasswordHasher()


class PasswordPolicyError(ValueError):
    """The password breaks the policy. `code` is an API error code, never a sentence."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check_policy(password: str, email: str | None = None) -> None:
    """Raise PasswordPolicyError unless 12 to 256 characters and not equal to the email."""
    if len(password) < MIN_LENGTH:
        raise PasswordPolicyError("password_too_short")
    if len(password) > MAX_LENGTH:
        raise PasswordPolicyError("password_too_long")
    if email is not None and normalize_email(password) == normalize_email(email):
        raise PasswordPolicyError("password_equals_email")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    needs_rehash: bool = False


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    # Hashed once per process with the same parameters as real hashes, so verifying
    # against it costs the same time as verifying a real user's password.
    return _hasher.hash(secrets.token_urlsafe(24))


def verify_password(password_hash: str | None, password: str) -> VerifyResult:
    """Verify `password`. With no hash (unknown user, Microsoft-only user) a dummy hash is
    verified instead, so the response time does not reveal whether the account exists."""
    if len(password) > MAX_LENGTH:
        # Never feed unbounded input to argon2; still spend the same time.
        password = password[:MAX_LENGTH]
        password_hash = None
    target = password_hash if password_hash is not None else _dummy_hash()
    try:
        _hasher.verify(target, password)
    except (VerificationError, InvalidHashError):
        return VerifyResult(ok=False)
    if password_hash is None:
        return VerifyResult(ok=False)
    return VerifyResult(ok=True, needs_rehash=_hasher.check_needs_rehash(password_hash))
