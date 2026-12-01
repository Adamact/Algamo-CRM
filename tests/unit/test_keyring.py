"""The keyring (#108): MultiFernet with row/column binding, rotation and the startup check."""

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from crm.core.config import get_settings
from crm.security.keyring import (
    Keyring,
    KeyringBindingError,
    KeyringError,
    KeyringNotConfigured,
    assert_excluded_from_history,
    bind_for,
    check_keyring_at_startup,
    encrypted_columns,
    register_encrypted_column,
    unregister_encrypted_column,
)

SECRET = "fiktiv-refresh-token-abcdefghij"  # noqa: S105 - fictional test secret
BIND = bind_for("mailbox_credentials", "6f1c0d6e-0000-4000-8000-000000000001", "refresh_token")
KEY_A = Fernet.generate_key().decode()
KEY_B = Fernet.generate_key().decode()


def test_round_trip_and_no_plaintext_in_the_token() -> None:
    keyring = Keyring([KEY_A])
    token = keyring.encrypt(SECRET, BIND)
    assert SECRET not in token
    assert keyring.decrypt(token, BIND) == SECRET


def test_a_tampered_token_fails_without_leaking_anything() -> None:
    keyring = Keyring([KEY_A])
    token = keyring.encrypt(SECRET, BIND)
    tampered = token[:-6] + ("A" if token[-6] != "A" else "B") + token[-5:]
    with pytest.raises(KeyringError) as caught:
        keyring.decrypt(tampered, BIND)
    message = str(caught.value)
    assert SECRET not in message and tampered not in message and KEY_A not in message


def test_another_binding_fails() -> None:
    keyring = Keyring([KEY_A])
    token = keyring.encrypt(SECRET, BIND)
    other_row = bind_for("mailbox_credentials", "6f1c0d6e-0000-4000-8000-000000000002", "x")
    with pytest.raises(KeyringBindingError):
        keyring.decrypt(token, other_row)


def test_old_keys_still_decrypt_after_a_new_key_is_prepended() -> None:
    token = Keyring([KEY_A]).encrypt(SECRET, BIND)
    rotated_ring = Keyring([KEY_B, KEY_A])
    assert rotated_ring.decrypt(token, BIND) == SECRET
    assert not rotated_ring.is_current(token)

    rotated = rotated_ring.rotate(token)
    assert rotated_ring.is_current(rotated)
    assert Keyring([KEY_B]).decrypt(rotated, BIND) == SECRET  # the binding survives
    with pytest.raises(KeyringError):
        Keyring([KEY_A]).decrypt(rotated, BIND)


def test_unknown_keys_cannot_decrypt() -> None:
    token = Keyring([KEY_A]).encrypt(SECRET, BIND)
    with pytest.raises(KeyringError):
        Keyring([KEY_B]).decrypt(token, BIND)


def test_a_keyring_needs_valid_keys() -> None:
    with pytest.raises(KeyringNotConfigured):
        Keyring([])
    with pytest.raises(KeyringError) as caught:
        Keyring(["not-a-fernet-key"])
    assert "not-a-fernet-key" not in str(caught.value)


@pytest.mark.parametrize("env", ["production", "staging"])
@pytest.mark.parametrize("value", [None, "", " , "])
def test_production_and_staging_refuse_to_start_without_keys(env: str, value: str | None) -> None:
    settings = get_settings().model_copy(
        update={
            "app_env": env,
            "token_encryption_keys": SecretStr(value) if value is not None else None,
        }
    )
    with pytest.raises(KeyringNotConfigured, match="TOKEN_ENCRYPTION_KEYS"):
        check_keyring_at_startup(settings)


def test_an_invalid_key_is_refused_without_printing_it() -> None:
    bad = "ZZZZ-not-a-real-key"
    settings = get_settings().model_copy(
        update={"app_env": "production", "token_encryption_keys": SecretStr(f"{KEY_A},{bad}")}
    )
    with pytest.raises(KeyringError) as caught:
        check_keyring_at_startup(settings)
    assert "TOKEN_ENCRYPTION_KEYS" in str(caught.value)
    assert bad not in str(caught.value) and KEY_A not in str(caught.value)


def test_development_starts_without_keys() -> None:
    settings = get_settings().model_copy(
        update={"app_env": "development", "token_encryption_keys": None}
    )
    check_keyring_at_startup(settings)


def test_valid_keys_pass_the_startup_check() -> None:
    settings = get_settings().model_copy(
        update={"app_env": "production", "token_encryption_keys": SecretStr(f"{KEY_B},{KEY_A}")}
    )
    check_keyring_at_startup(settings)


def test_registered_columns_must_be_excluded_from_history() -> None:
    register_encrypted_column("example_secrets", "id", "api_key")
    try:
        assert any(spec.table == "example_secrets" for spec in encrypted_columns())
        assert_excluded_from_history({"api_key"}, "example_secrets")
        with pytest.raises(AssertionError, match="api_key"):
            assert_excluded_from_history(set(), "example_secrets")
    finally:
        unregister_encrypted_column("example_secrets", "api_key")
