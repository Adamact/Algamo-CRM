"""The OAuth client of "Anslut Gmail" (#125): one scope, `gmail.metadata`.

- `authorization_url(...)`: the authorization code flow with PKCE (S256) for exactly
  `gmail.metadata` (headers and labels; no bodies; it cannot send), checked against the
  Google scope policy (crm.mail.google.scopes, ADR 0004) before the URL is built.
  `access_type=offline` and `prompt=consent` (a refresh token every time),
  `include_granted_scopes=false` (no scope granted to the CRM before comes along).
- `exchange_code` / `refresh`: Google's token endpoint. Every response passes
  `assert_granted_google_scopes`; a grant outside the policy raises `ForbiddenGrant` with
  the token, so the caller revokes it and stores nothing. A grant without
  `gmail.metadata` (the member unticked it on Google's consent screen) is
  `MailConnectError("missing_scope")`, and the token is revoked here.
- `revoke(token)`: Google's revocation endpoint, on "Koppla från Gmail" and after a
  refused grant. Best effort: Google may already have forgotten the token.

Refresh errors use the codes of crm.mail.tokens (#70): `invalid_grant` (revoked or
expired: the member connects again), `transient` (network, 5xx; retried with backoff).
Google does not rotate refresh tokens: a refresh keeps the stored one.
"""

import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx

from crm.core import clock
from crm.core.config import Settings
from crm.mail.google.client import http_client
from crm.mail.google.scopes import (
    GMAIL_METADATA_SCOPE,
    GoogleScopeError,
    assert_granted_google_scopes,
    assert_requested_google_scopes,
    canonical_google_scope,
)
from crm.mail.graph.provider import MailConnectError
from crm.mail.provider import ProviderTokenSet

logger = logging.getLogger("crm.mail.google")

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CALLBACK_PATH = "/api/mail/google/callback"
# The flow cookie must reach the callback only.
COOKIE_PATH = "/api/mail/google"
CONNECT_SCOPES: tuple[str, ...] = (GMAIL_METADATA_SCOPE,)


class ForbiddenGrant(Exception):
    """Google granted a scope outside the policy (R1). `token` is revoked by the caller;
    nothing is stored."""

    def __init__(self, token: str) -> None:
        super().__init__("forbidden_scope")
        self.token = token

    def __repr__(self) -> str:  # the token never reaches a log
        return "ForbiddenGrant()"


def callback_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


def is_enabled(settings: Settings) -> bool:
    """ "Anslut Gmail" is offered: the Google client exists and the owner turned it on."""
    return (
        settings.gmail_sync_enabled
        and bool(settings.google_client_id)
        and settings.google_client_secret is not None
    )


def connect_scope() -> str:
    return assert_requested_google_scopes(CONNECT_SCOPES)


def authorization_url(
    settings: Settings, *, state: str, code_challenge: str, login_hint: str | None
) -> str:
    params = {
        "client_id": settings.google_client_id or "",
        "response_type": "code",
        "redirect_uri": callback_uri(settings),
        "scope": connect_scope(),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "false",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _credentials(settings: Settings) -> tuple[str, str]:
    secret = settings.google_client_secret
    if not settings.google_client_id or secret is None:
        raise MailConnectError("not_configured")
    return settings.google_client_id, secret.get_secret_value()


def _error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("error") or "") if isinstance(body, dict) else ""


async def _token_request(data: dict[str, str]) -> dict[str, object]:
    try:
        async with http_client() as http:
            response = await http.post(TOKEN_URL, data=data)
    except httpx.HTTPError:
        raise MailConnectError("transient") from None
    if response.status_code >= 500:
        raise MailConnectError("transient")
    if response.status_code != 200:
        # Google's error code only, never its description.
        code = _error_code(response)
        raise MailConnectError("invalid_grant" if code == "invalid_grant" else "token_failed")
    try:
        payload = response.json()
    except ValueError:
        raise MailConnectError("token_failed") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("access_token"), str):
        raise MailConnectError("token_failed")
    return payload


def _checked_scopes(payload: dict[str, object]) -> tuple[str, ...]:
    token = str(payload["access_token"])
    try:
        granted = assert_granted_google_scopes(str(payload.get("scope") or ""))
    except GoogleScopeError:
        logger.error("google granted a scope outside the policy")
        raise ForbiddenGrant(str(payload.get("refresh_token") or token)) from None
    return granted


def _expires_at(payload: dict[str, object]) -> datetime:
    try:
        seconds = int(str(payload.get("expires_in") or 3600))
    except ValueError:
        seconds = 3600
    return clock.now() + timedelta(seconds=max(seconds, 60))


async def exchange_code(settings: Settings, code: str, code_verifier: str) -> ProviderTokenSet:
    client_id, secret = _credentials(settings)
    payload = await _token_request(
        {
            "client_id": client_id,
            "client_secret": secret,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": callback_uri(settings),
            "code_verifier": code_verifier,
        }
    )
    granted = _checked_scopes(payload)
    refresh_token = payload.get("refresh_token")
    if GMAIL_METADATA_SCOPE not in {canonical_google_scope(s) for s in granted}:
        await revoke(str(refresh_token or payload["access_token"]))
        raise MailConnectError("missing_scope")
    if not isinstance(refresh_token, str) or not refresh_token:
        await revoke(str(payload["access_token"]))
        raise MailConnectError("token_failed")
    return ProviderTokenSet(
        access_token=str(payload["access_token"]),
        refresh_token=refresh_token,
        expires_at=_expires_at(payload),
        granted_scopes=granted,
    )


async def refresh(settings: Settings, refresh_token: str) -> ProviderTokenSet:
    client_id, secret = _credentials(settings)
    payload = await _token_request(
        {
            "client_id": client_id,
            "client_secret": secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
    )
    try:
        granted = _checked_scopes(payload)
    except ForbiddenGrant:
        await revoke(refresh_token)
        raise MailConnectError("send_scope") from None
    if GMAIL_METADATA_SCOPE not in {canonical_google_scope(s) for s in granted}:
        raise MailConnectError("missing_scope")
    rotated = payload.get("refresh_token")
    return ProviderTokenSet(
        access_token=str(payload["access_token"]),
        refresh_token=rotated if isinstance(rotated, str) and rotated else refresh_token,
        expires_at=_expires_at(payload),
        granted_scopes=granted,
    )


async def revoke(token: str) -> bool:
    """Revoke the grant (a refresh token revokes the whole grant). True when Google said
    so; False on any failure, which never stops a disconnect."""
    try:
        async with http_client() as http:
            response = await http.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        logger.warning("google token revocation failed", extra={"reason": "network"})
        return False
    if response.status_code != 200:
        # 400 invalid_token: already revoked or expired, which is the goal anyway.
        logger.info("google token revocation answered", extra={"status": response.status_code})
        return response.status_code == 400
    return True
