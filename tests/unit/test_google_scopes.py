"""The Google scope policy (#124, docs/adr/0004-gmail-scopes.md): what the CRM may request
from Google and what a Google token response may grant.

The send-capable Gmail scopes are built from crm.security.forbidden_scopes here too, so
this file never names them (the R1 guardrail would fail it).
"""

from urllib.parse import parse_qs, urlsplit

import pytest

from crm.auth import google
from crm.core.config import Settings
from crm.mail.errors import ForbiddenMailScopeError
from crm.mail.google.scopes import (
    ALLOWED_GOOGLE_SCOPES,
    FORBIDDEN_GOOGLE_SCOPES,
    GMAIL_METADATA_SCOPE,
    GOOGLE_SCOPE_PREFIX,
    SIGN_IN_SCOPES,
    GoogleScopeError,
    assert_granted_google_scopes,
    assert_requested_google_scopes,
    is_forbidden_google_scope,
)
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES

# The R1 list's Gmail entries, as Google writes them in a token response.
SEND_CAPABLE = sorted(
    GOOGLE_SCOPE_PREFIX + s if s.startswith("gmail.") else s
    for s in FORBIDDEN_MAIL_SCOPES
    if s.startswith("gmail.") or "google" in s
)
RESTRICTED = [GOOGLE_SCOPE_PREFIX + "gmail.readonly", GOOGLE_SCOPE_PREFIX + "gmail.insert"]
# What Google's token endpoint answers for `openid email profile`.
SIGN_IN_GRANT = (
    "openid https://www.googleapis.com/auth/userinfo.email"
    " https://www.googleapis.com/auth/userinfo.profile"
)


def test_the_policy_is_exactly_this() -> None:
    # Changing a scope needs a new ADR: this test fails on purpose.
    assert SIGN_IN_SCOPES == ("openid", "email", "profile")
    assert {
        "openid",
        "email",
        "profile",
        GOOGLE_SCOPE_PREFIX + "userinfo.email",
        GOOGLE_SCOPE_PREFIX + "userinfo.profile",
        GMAIL_METADATA_SCOPE,
    } == ALLOWED_GOOGLE_SCOPES
    assert len(SEND_CAPABLE) == 4
    assert set(SEND_CAPABLE) | set(RESTRICTED) <= FORBIDDEN_GOOGLE_SCOPES


def test_allowed_and_forbidden_never_overlap() -> None:
    assert not ALLOWED_GOOGLE_SCOPES & FORBIDDEN_GOOGLE_SCOPES
    assert not any(is_forbidden_google_scope(scope) for scope in ALLOWED_GOOGLE_SCOPES)


@pytest.mark.parametrize(
    "granted", ["openid email profile", SIGN_IN_GRANT, f"{SIGN_IN_GRANT} {GMAIL_METADATA_SCOPE}"]
)
def test_allowed_grants_pass(granted: str) -> None:
    assert assert_granted_google_scopes(granted) == tuple(granted.split())


def test_an_empty_grant_passes() -> None:
    assert assert_granted_google_scopes(None) == ()
    assert assert_granted_google_scopes("") == ()


@pytest.mark.parametrize("scope", [*SEND_CAPABLE, *RESTRICTED])
def test_each_forbidden_scope_alone_raises(scope: str) -> None:
    with pytest.raises(GoogleScopeError, match="forbidden"):
        assert_granted_google_scopes(scope)


@pytest.mark.parametrize("scope", [*SEND_CAPABLE, *RESTRICTED])
def test_a_forbidden_scope_mixed_into_an_allowed_grant_raises(scope: str) -> None:
    with pytest.raises(GoogleScopeError, match="forbidden"):
        assert_granted_google_scopes(f"{SIGN_IN_GRANT} {scope} {GMAIL_METADATA_SCOPE}")


def test_the_short_form_of_a_gmail_scope_is_the_same_scope() -> None:
    short = SEND_CAPABLE[1].removeprefix(GOOGLE_SCOPE_PREFIX)
    assert short.startswith("gmail.")
    with pytest.raises(GoogleScopeError):
        assert_granted_google_scopes(f"openid {short.upper()}")


def test_any_scope_naming_send_is_forbidden() -> None:
    with pytest.raises(GoogleScopeError, match="forbidden"):
        assert_granted_google_scopes(GOOGLE_SCOPE_PREFIX + "gmail.sendas")


def test_a_scope_outside_the_policy_raises() -> None:
    with pytest.raises(GoogleScopeError, match="outside the policy"):
        assert_granted_google_scopes(f"{SIGN_IN_GRANT} {GOOGLE_SCOPE_PREFIX}drive.readonly")


def test_the_error_is_an_r1_scope_error() -> None:
    assert issubclass(GoogleScopeError, ForbiddenMailScopeError)


def test_requested_scopes_are_checked_too() -> None:
    assert assert_requested_google_scopes(SIGN_IN_SCOPES) == "openid email profile"
    for scope in (*SEND_CAPABLE, *RESTRICTED):
        with pytest.raises(GoogleScopeError):
            assert_requested_google_scopes(["openid", scope])
    with pytest.raises(GoogleScopeError):
        assert_requested_google_scopes(["openid", GOOGLE_SCOPE_PREFIX + "calendar"])


def test_the_sign_in_authorization_url_asks_for_openid_email_profile_only() -> None:
    settings = Settings(
        app_env="test",
        app_base_url="https://crm.example.com",
        database_url="postgresql://x@localhost/x",
        redis_url="redis://localhost/0",
        session_secret="s" * 48,
        google_client_id="client-id.apps.example.com",
        google_client_secret="dummy",  # noqa: S106 - a test value
    )
    url = google.build_authorize_url(settings, state="st", nonce="nn", code_challenge="cc")
    query = parse_qs(urlsplit(url).query)
    assert query["scope"] == ["openid email profile"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["access_type"] == ["online"]
    assert query["redirect_uri"] == ["https://crm.example.com/api/auth/google/callback"]
    assert "include_granted_scopes" not in query
