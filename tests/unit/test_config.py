from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from crm.core.config import ConfigError, get_settings, load_settings

PROD_SECRET = "a-real-looking-production-secret-0123456789abcdef"  # noqa: S105


def _prod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_BASE_URL", "https://crm.example.test")
    monkeypatch.setenv("SESSION_SECRET", PROD_SECRET)


def test_loads_test_environment() -> None:
    settings = load_settings(env_file=None)

    assert settings.app_env == "test"
    assert settings.enable_test_login is False
    assert settings.microsoft_authority == "https://login.microsoftonline.com/common"
    assert settings.fernet_keys == []


def test_missing_database_url_names_variable_without_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL")

    with pytest.raises(ConfigError) as excinfo:
        load_settings(env_file=None)

    message = str(excinfo.value)
    assert "DATABASE_URL" in message
    assert "test-session-secret" not in message
    assert "crm_owner:test" not in message


def test_enable_test_login_false_string_parses_to_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "false")

    assert load_settings(env_file=None).enable_test_login is False


def test_production_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    _prod(monkeypatch)

    assert load_settings(env_file=None).app_env == "production"


def test_production_rejects_test_login(monkeypatch: pytest.MonkeyPatch) -> None:
    _prod(monkeypatch)
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")

    with pytest.raises(ConfigError, match="ENABLE_TEST_LOGIN"):
        load_settings(env_file=None)


def test_production_requires_https(monkeypatch: pytest.MonkeyPatch) -> None:
    _prod(monkeypatch)
    monkeypatch.setenv("APP_BASE_URL", "http://crm.example.test")

    with pytest.raises(ConfigError, match="APP_BASE_URL"):
        load_settings(env_file=None)


def test_production_rejects_placeholder_session_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    _prod(monkeypatch)
    monkeypatch.setenv("SESSION_SECRET", "replace-me-with-python-secrets-token-urlsafe-48")

    with pytest.raises(ConfigError, match="SESSION_SECRET"):
        load_settings(env_file=None)


def test_short_session_secret_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "too-short")

    with pytest.raises(ConfigError, match="SESSION_SECRET") as excinfo:
        load_settings(env_file=None)
    assert "too-short" not in str(excinfo.value)


def test_console_log_format_only_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_FORMAT", "console")
    with pytest.raises(ConfigError, match="LOG_FORMAT"):
        load_settings(env_file=None)

    monkeypatch.setenv("APP_ENV", "development")
    assert load_settings(env_file=None).log_format == "console"


def test_token_encryption_keys_valid_newest_first(monkeypatch: pytest.MonkeyPatch) -> None:
    newest, older = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", f"{newest}, {older}")

    assert load_settings(env_file=None).fernet_keys == [newest, older]


def test_invalid_token_encryption_key_does_not_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    good = Fernet.generate_key().decode()
    bad = "not-a-fernet-key-but-very-secret"
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", f"{good},{bad}")

    with pytest.raises(ConfigError) as excinfo:
        load_settings(env_file=None)

    message = str(excinfo.value)
    assert "TOKEN_ENCRYPTION_KEYS" in message
    assert "entry 2" in message
    assert bad not in message
    assert good not in message


def test_empty_optional_values_are_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", "")

    settings = load_settings(env_file=None)

    assert settings.microsoft_client_id is None
    assert settings.token_encryption_keys is None


def test_secrets_not_in_repr() -> None:
    settings = load_settings(env_file=None)

    assert "test-session-secret" not in repr(settings)
    assert "crm_app:test" not in repr(settings)


def test_get_settings_ignores_local_env_file_in_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("LOG_LEVEL=DEBUG\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()

    assert get_settings().log_level == "INFO"
