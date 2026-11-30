from urllib.parse import parse_qs, urlsplit

import pytest

from crm.auth.microsoft import (
    PERSONAL_TENANT_ID,
    ForbiddenScopeError,
    build_authorize_url,
    build_scopes,
    consent_error_code,
    identity_from_claims,
    is_configured,
)
from crm.core.config import get_settings
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES

WORK_TENANT = "11111111-2222-4333-8444-555555555555"


def test_sign_in_uses_exactly_the_four_scopes() -> None:
    assert build_scopes("sign_in") == "openid profile email User.Read"


# Taken from the single list, so the R1 guardrail stays green (no literal send scopes).
@pytest.mark.parametrize("scope", FORBIDDEN_MAIL_SCOPES)
def test_scope_builder_rejects_forbidden_scopes(scope: str) -> None:
    with pytest.raises(ForbiddenScopeError):
        build_scopes("sign_in", [scope])


def test_scope_builder_rejects_graph_prefixed_send_scope() -> None:
    graph_send = "https://graph.microsoft.com/" + FORBIDDEN_MAIL_SCOPES[0]
    with pytest.raises(ForbiddenScopeError):
        build_scopes("sign_in", [graph_send])


def test_authorize_url_uses_pkce_and_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-0000-4000-8000-0000000c11e7")
    get_settings.cache_clear()
    url = build_authorize_url(
        get_settings(), purpose="sign_in", state="s.t", nonce="n0nce", code_challenge="ch"
    )

    parts = urlsplit(url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert parts.netloc == "login.microsoftonline.com"
    assert parts.path == "/common/oauth2/v2.0/authorize"
    assert query == {
        "client_id": "00000000-0000-4000-8000-0000000c11e7",
        "response_type": "code",
        "redirect_uri": "http://localhost:5173/api/auth/microsoft/callback",
        "response_mode": "query",
        "scope": "openid profile email User.Read",
        "state": "s.t",
        "nonce": "n0nce",
        "code_challenge": "ch",
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }


def test_not_configured_without_client_id_and_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not is_configured(get_settings())
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-0000-4000-8000-0000000c11e7")
    get_settings.cache_clear()
    assert not is_configured(get_settings())
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "dummy")
    get_settings.cache_clear()
    assert is_configured(get_settings())


@pytest.mark.parametrize(
    ("error", "description", "expected"),
    [
        ("consent_required", None, "consent_required"),
        (
            "invalid_client",
            "AADSTS65001: The user or administrator has not consented",
            "consent_required",
        ),
        ("access_denied", "AADSTS90094: Admin consent is required", "consent_required"),
        ("access_denied", "AADSTS50105: user not assigned to a role", "consent_required"),
        ("access_denied", "AADSTS65004: User declined to consent", "microsoft_failed"),
        ("access_denied", None, "microsoft_failed"),
        ("server_error", "AADSTS50000", "microsoft_failed"),
    ],
)
def test_microsoft_errors_map_to_login_codes(
    error: str, description: str | None, expected: str
) -> None:
    assert consent_error_code(error, description) == expected


def _claims(**overrides: object) -> dict[str, object]:
    return {"tid": WORK_TENANT, "oid": "oid-1", "email": "Kalle@Example.test", **overrides}


def test_email_is_verified_only_with_xms_edov_or_personal_tenant() -> None:
    assert identity_from_claims(_claims(xms_edov=True)).email_verified
    assert identity_from_claims(_claims(xms_edov="1")).email_verified
    assert not identity_from_claims(_claims(xms_edov=False)).email_verified
    assert not identity_from_claims(_claims()).email_verified
    assert identity_from_claims(_claims(tid=PERSONAL_TENANT_ID)).email_verified


def test_preferred_username_is_never_used_as_email() -> None:
    identity = identity_from_claims(
        {"tid": WORK_TENANT, "oid": "oid-1", "preferred_username": "kalle@example.test"}
    )
    assert identity.email is None
