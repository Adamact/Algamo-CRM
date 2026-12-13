"""Fortnox OAuth 2.0 (#129): the authorization URL, the code exchange and the token refresh.

    oauth = FortnoxOAuth(settings)
    url = oauth.authorization_url(state, code_challenge)
    tokens = await oauth.exchange_code(code, code_verifier)
    tokens = await oauth.refresh(refresh_token)   # single use: store the new pair at once
    await oauth.revoke(refresh_token)             # best effort, on disconnect

The client authenticates at the token endpoint with HTTP Basic (client id and secret) and
uses PKCE (S256) on top of the signed state. Access tokens last an hour and refresh tokens
45 days; refresh tokens rotate: every refresh returns a new one and the old one stops
working, with no grace period, so callers refresh under a row lock
(crm.integrations.fortnox.tokens) and store the new pair in the same transaction.
Facts and sources: docs/integrations/fortnox.md (checked 2026-12-12).

The scopes Fortnox offers cover reading and writing; the CRM only reads, which
`FortnoxClient` enforces in code (crm.integrations.fortnox.client). Errors carry a short
code, never a token or the provider's message.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx

from crm.core import clock
from crm.core.config import Settings

AUTH_URL = "https://apps.fortnox.se/oauth-v1/auth"
TOKEN_URL = "https://apps.fortnox.se/oauth-v1/token"  # noqa: S105 - a URL, not a secret
REVOKE_URL = "https://apps.fortnox.se/oauth-v1/revoke"
CALLBACK_PATH = "/api/integrations/fortnox/callback"
# Company information (to show which company is connected), customers (#130), invoices
# (#131) and articles (#131's plans).
SCOPES: tuple[str, ...] = ("companyinformation", "customer", "invoice", "article")
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
# Used when the token response has no `expires_in`.
DEFAULT_ACCESS_LIFETIME = timedelta(hours=1)


class FortnoxAuthError(Exception):
    """A token request failed. `code`:

    - `not_configured`: FORTNOX_CLIENT_ID or FORTNOX_CLIENT_SECRET is not set.
    - `invalid_grant`: the code or refresh token is expired, used or revoked; connect again.
    - `rejected`: another 4xx (wrong client, redirect URI, scope).
    - `transient`: network error or a 5xx; try again later.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TokenSet:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime
    scopes: tuple[str, ...]


def callback_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


class FortnoxOAuth:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._settings.fortnox_client_id and self._settings.fortnox_client_secret)

    def authorization_url(self, state: str, code_challenge: str) -> str:
        if not self.configured:
            raise FortnoxAuthError("not_configured")
        query = {
            "client_id": self._settings.fortnox_client_id,
            "redirect_uri": callback_uri(self._settings),
            "scope": " ".join(SCOPES),
            "state": state,
            "access_type": "offline",
            "response_type": "code",
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTH_URL}?{urlencode(query)}"

    async def exchange_code(self, code: str, code_verifier: str) -> TokenSet:
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": callback_uri(self._settings),
                "code_verifier": code_verifier,
            }
        )

    async def refresh(self, refresh_token: str) -> TokenSet:
        return await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    async def revoke(self, refresh_token: str) -> bool:
        """Ask Fortnox to revoke the refresh token; True when it confirmed. Best effort:
        disconnecting never depends on it, because the CRM deletes the tokens anyway."""
        try:
            response = await self._post(
                REVOKE_URL, {"token_type_hint": "refresh_token", "token": refresh_token}
            )
        except FortnoxAuthError:
            return False
        return response.is_success

    async def _post(self, url: str, form: dict[str, str]) -> httpx.Response:
        client_id = self._settings.fortnox_client_id
        secret = self._settings.fortnox_client_secret
        if not client_id or secret is None:
            raise FortnoxAuthError("not_configured")
        auth = httpx.BasicAuth(client_id, secret.get_secret_value())
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=TIMEOUT, follow_redirects=False
            ) as client:
                return await client.post(url, data=form, auth=auth)
        except httpx.HTTPError:
            raise FortnoxAuthError("transient") from None

    async def _token_request(self, form: dict[str, str]) -> TokenSet:
        response = await self._post(TOKEN_URL, form)
        if response.status_code >= 500 or response.status_code == 429:
            raise FortnoxAuthError("transient")
        try:
            body = response.json()
        except ValueError:
            raise FortnoxAuthError("transient" if response.is_success else "rejected") from None
        if not response.is_success:
            error = body.get("error") if isinstance(body, dict) else None
            raise FortnoxAuthError("invalid_grant" if error == "invalid_grant" else "rejected")
        return _token_set(body)


def _token_set(body: object) -> TokenSet:
    if not isinstance(body, dict):
        raise FortnoxAuthError("rejected")
    access, refresh = body.get("access_token"), body.get("refresh_token")
    if not isinstance(access, str) or not access or not isinstance(refresh, str) or not refresh:
        raise FortnoxAuthError("rejected")
    try:
        lifetime = timedelta(seconds=int(body["expires_in"]))
    except (KeyError, TypeError, ValueError):
        lifetime = DEFAULT_ACCESS_LIFETIME
    scope = body.get("scope")
    scopes = tuple(sorted(scope.split())) if isinstance(scope, str) and scope else SCOPES
    return TokenSet(
        access_token=access,
        refresh_token=refresh,
        expires_at=clock.now() + lifetime,
        scopes=scopes,
    )
