import pytest
from argon2 import PasswordHasher

from crm.auth import passwords
from crm.auth.passwords import PasswordPolicyError


def test_hash_verifies_and_is_argon2id() -> None:
    hashed = passwords.hash_password("correct horse battery")

    assert hashed.startswith("$argon2id$")
    assert passwords.verify_password(hashed, "correct horse battery").ok
    assert not passwords.verify_password(hashed, "wrong horse battery").ok


def test_same_password_hashes_differently() -> None:
    assert passwords.hash_password("correct horse battery") != passwords.hash_password(
        "correct horse battery"
    )


def test_missing_hash_never_verifies() -> None:
    # Unknown or Microsoft-only users are checked against the dummy hash and always fail.
    assert passwords.verify_password(None, "anything at all").ok is False


def test_garbage_hash_does_not_raise() -> None:
    assert passwords.verify_password("not-a-hash", "anything at all").ok is False


def test_overlong_password_is_rejected_without_error() -> None:
    hashed = passwords.hash_password("a" * passwords.MAX_LENGTH)

    assert passwords.verify_password(hashed, "a" * (passwords.MAX_LENGTH + 1)).ok is False


def test_weak_parameters_need_rehash() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("correct horse battery")

    result = passwords.verify_password(weak, "correct horse battery")

    assert result.ok
    assert result.needs_rehash


def test_current_parameters_need_no_rehash() -> None:
    result = passwords.verify_password(
        passwords.hash_password("correct horse battery"), "correct horse battery"
    )

    assert result.ok
    assert not result.needs_rehash


@pytest.mark.parametrize(
    ("password", "code"),
    [
        ("short", "password_too_short"),
        ("a" * 11, "password_too_short"),
        ("a" * 257, "password_too_long"),
        ("anna.berg@example.com", "password_equals_email"),
        ("  ANNA.BERG@example.com ", "password_equals_email"),
    ],
)
def test_policy_rejects(password: str, code: str) -> None:
    with pytest.raises(PasswordPolicyError) as error:
        passwords.check_policy(password, "anna.berg@example.com")

    assert error.value.code == code


@pytest.mark.parametrize("password", ["a" * 12, "a" * 256, "lång lösenfras med åäö"])
def test_policy_accepts(password: str) -> None:
    passwords.check_policy(password, "anna.berg@example.com")
