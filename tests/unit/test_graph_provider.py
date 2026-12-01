"""GraphMailProvider, connect part (#69), against a mocked Microsoft: the authorization
URL, the token exchange with its scope checks, the mailbox probe and Graph retries."""

import base64
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from crm.core.config import get_settings
from crm.mail.graph.client import GraphClient
from crm.mail.graph.provider import GraphMailProvider, MailConnectError
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES

GRANTED = " ".join(MICROSOFT_MAIL_SCOPES)
# A send scope, named only through the shared list (R1 scanner, #68).
SEND_SCOPE = "https://graph.microsoft.com/" + FORBIDDEN_MAIL_SCOPES[0]


def _settings() -> Any:
    return get_settings().model_copy(
        update={
            "microsoft_client_id": "00000000-1111-2222-3333-444444444444",
            "microsoft_client_secret": SecretStr("fiktiv-klienthemlighet"),
        }
    )


def _id_token(tid: str) -> str:
    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'none'})}.{part({'tid': tid})}.c2ln"


def microsoft(
    *,
    scope: str = GRANTED,
    inbox_status: int = 200,
    me: dict[str, Any] | None = None,
    calls: list[str] | None = None,
) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(
                200,
                json={
                    "access_token": "fiktiv-access",
                    "refresh_token": "fiktiv-refresh",
                    "expires_in": 3600,
                    "scope": scope,
                    "id_token": _id_token("tenant-abc"),
                },
            )
        if request.url.path == "/v1.0/me":
            assert request.headers["Prefer"] == 'IdType="ImmutableId"'
            return httpx.Response(
                200,
                json=me
                or {"id": "oid-123", "displayName": "Anna Berg", "mail": "Anna.Berg@example.com"},
            )
        if request.url.path == "/v1.0/me/mailFolders/inbox":
            if inbox_status != 200:
                return httpx.Response(
                    inbox_status, json={"error": {"code": "MailboxNotEnabledForRESTAPI"}}
                )
            return httpx.Response(200, json={"id": "inbox-id"})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


def test_the_authorization_url_asks_for_exactly_the_allowed_scopes_with_pkce() -> None:
    provider = GraphMailProvider(_settings())
    url = provider.build_authorization_url(
        "state-1",
        "challenge-1",
        "https://crm.example.test/api/mail/microsoft/callback",
        login_hint="anna.berg@example.com",
    )
    parts = urlsplit(url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert parts.netloc == "login.microsoftonline.com"
    assert parts.path == "/common/oauth2/v2.0/authorize"
    assert set(query["scope"].split()) == set(MICROSOFT_MAIL_SCOPES)
    assert query["code_challenge_method"] == "S256" and query["code_challenge"] == "challenge-1"
    assert query["response_type"] == "code" and query["prompt"] == "select_account"
    assert query["login_hint"] == "anna.berg@example.com" and query["state"] == "state-1"


async def test_the_code_exchange_returns_tokens_and_the_mailbox() -> None:
    provider = GraphMailProvider(_settings(), transport=microsoft())
    tokens, profile = await provider.exchange_code("kod", "verifier", "https://cb.test")
    assert (tokens.access_token, tokens.refresh_token) == ("fiktiv-access", "fiktiv-refresh")
    assert profile.provider_account_id == "oid-123"
    assert profile.email_address == "Anna.Berg@example.com"
    assert profile.provider_tenant_id == "tenant-abc"


@pytest.mark.parametrize(
    ("transport", "code"),
    [
        (microsoft(scope=GRANTED + " " + SEND_SCOPE), "send_scope"),
        (
            microsoft(scope="openid offline_access https://graph.microsoft.com/User.Read"),
            "missing_scope",
        ),
        (microsoft(inbox_status=404), "no_mailbox"),
    ],
)
async def test_the_code_exchange_refuses(transport: httpx.MockTransport, code: str) -> None:
    provider = GraphMailProvider(_settings(), transport=transport)
    with pytest.raises(MailConnectError) as refused:
        await provider.exchange_code("kod", "verifier", "https://cb.test")
    assert refused.value.code == code


async def test_refresh_checks_the_granted_scopes_too() -> None:
    sneaky = microsoft(scope=GRANTED + " " + FORBIDDEN_MAIL_SCOPES[1])
    with pytest.raises(MailConnectError, match="send_scope"):
        await GraphMailProvider(_settings(), transport=sneaky).refresh("fiktiv-refresh")


def test_not_configured_without_a_client_id() -> None:
    settings = get_settings().model_copy(update={"microsoft_client_id": None})
    with pytest.raises(MailConnectError, match="not_configured"):
        GraphMailProvider(settings).build_authorization_url("s", "c", "https://cb.test")


async def test_graph_honours_retry_after_on_429() -> None:
    answers = iter(
        [
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(503, headers={"Retry-After": "1"}),
            httpx.Response(200, json={"id": "x"}),
        ]
    )
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    transport = httpx.MockTransport(lambda request: next(answers))
    async with GraphClient("token", transport=transport, sleep=sleep) as graph:
        assert await graph.get_json("/me") == {"id": "x"}
    assert slept == [2.0, 1.0]


def test_the_graph_provider_cannot_send() -> None:
    assert [n for n in dir(GraphMailProvider) if "send" in n.lower()] == []


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (
            400,
            {"error": "invalid_grant", "error_description": "AADSTS70008: expired"},
            "invalid_grant",
        ),
        (400, {"error": "invalid_grant", "error_description": "AADSTS50173: pw"}, "invalid_grant"),
        (
            400,
            {"error": "invalid_grant", "error_description": "AADSTS700082: idle"},
            "invalid_grant",
        ),
        (
            400,
            {"error": "invalid_grant", "error_description": "AADSTS50076: mfa"},
            "interaction_required",
        ),
        (
            400,
            {"error": "invalid_grant", "error_description": "AADSTS50079: mfa"},
            "interaction_required",
        ),
        (
            400,
            {"error": "invalid_grant", "error_description": "AADSTS65001: consent"},
            "consent_revoked",
        ),
        (400, {"error": "interaction_required"}, "interaction_required"),
        (400, {"error": "invalid_client"}, "token_failed"),
        (503, {}, "transient"),
        (400, None, "token_failed"),
    ],
)
async def test_refresh_errors_map_to_reasons(
    status: int, body: dict[str, Any] | None, reason: str
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(status, text="<html>")
        return httpx.Response(status, json=body)

    provider = GraphMailProvider(_settings(), transport=httpx.MockTransport(handle))
    with pytest.raises(MailConnectError) as raised:
        await provider.refresh("fiktiv")
    assert raised.value.code == reason


async def test_a_network_error_on_refresh_is_transient() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nere")

    provider = GraphMailProvider(_settings(), transport=httpx.MockTransport(handle))
    with pytest.raises(MailConnectError) as raised:
        await provider.refresh("fiktiv")
    assert raised.value.code == "transient"
