"""Microsoft identity platform (Entra ID) OAuth client (#7).

- `build_scopes(purpose)`: the scopes for a purpose. Sign-in asks for exactly
  `openid profile email User.Read`. Any scope in FORBIDDEN_MAIL_SCOPES raises (R1), so the
  mail epic cannot add a send scope through this builder either.
- `build_authorize_url(...)`: authorization code flow with PKCE (S256),
  `response_mode=query`, `prompt=select_account` and the flow's nonce.
- `MicrosoftClient`: exchanges the code at the token endpoint and validates the ID token
  (signature via the cached Microsoft JWKS, `aud`, `iss` for the token's own `tid`, `exp`,
  `nonce`). Access and refresh tokens are discarded: sign-in persists no token.

Tests inject an `httpx.MockTransport`, so nothing here talks to Microsoft in CI.
"""

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWK

from crm.auth.oauth_state import Purpose
from crm.core.config import Settings
from crm.security.forbidden_scopes import forbidden_scopes_in

logger = logging.getLogger("crm.auth.microsoft")

LOGIN_HOST = "https://login.microsoftonline.com"
# Tenant id of personal Microsoft accounts (outlook.com, hotmail.com, live.com).
PERSONAL_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"
CALLBACK_PATH = "/api/auth/microsoft/callback"

SIGN_IN_SCOPES: tuple[str, ...] = ("openid", "profile", "email", "User.Read")
# Joining through an invitation (#25) signs in with exactly the sign-in scopes: no mail
# consent is ever needed to join.
PURPOSE_SCOPES: dict[Purpose, tuple[str, ...]] = {
    "sign_in": SIGN_IN_SCOPES,
    "invite": SIGN_IN_SCOPES,
}

HTTP_TIMEOUT_SECONDS = 10.0
JWKS_MAX_AGE_SECONDS = 24 * 3600
# An unknown `kid` refetches the key set (key rollover), at most this often.
JWKS_MIN_REFRESH_SECONDS = 300
CLOCK_SKEW_SECONDS = 120


class ForbiddenScopeError(ValueError):
    """A forbidden (send-capable) scope was requested (R1)."""


class MicrosoftError(Exception):
    """The token exchange or ID token validation failed. `reason` is for logs only."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class MicrosoftIdentity:
    tenant_id: str
    object_id: str
    email: str | None
    # True when Microsoft vouches for the email: `xms_edov` (email domain owner verified)
    # or a personal Microsoft account.
    email_verified: bool

    # `user_identities.provider` (a class attribute, not a field).
    provider = "microsoft"


def build_scopes(purpose: Purpose, extra: Sequence[str] = ()) -> str:
    """Space-separated scopes for `purpose`. Raises ForbiddenScopeError for R1 scopes."""
    if purpose not in PURPOSE_SCOPES:
        raise ValueError(f"no scopes defined for purpose {purpose!r}")
    scopes = [*PURPOSE_SCOPES[purpose], *extra]
    forbidden = forbidden_scopes_in(scopes)
    if forbidden:
        raise ForbiddenScopeError(f"forbidden scopes requested: {forbidden}")
    return " ".join(dict.fromkeys(scopes))


def redirect_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


def is_configured(settings: Settings) -> bool:
    return bool(settings.microsoft_client_id) and settings.microsoft_client_secret is not None


def build_authorize_url(
    settings: Settings,
    *,
    purpose: Purpose,
    state: str,
    nonce: str,
    code_challenge: str,
    extra_scopes: Sequence[str] = (),
) -> str:
    params = {
        "client_id": settings.microsoft_client_id or "",
        "response_type": "code",
        "redirect_uri": redirect_uri(settings),
        "response_mode": "query",
        "scope": build_scopes(purpose, extra_scopes),
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{settings.microsoft_authority.rstrip('/')}/oauth2/v2.0/authorize?{urlencode(params)}"


def _is_true(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.lower() in ("true", "1"))


def identity_from_claims(claims: dict[str, Any]) -> MicrosoftIdentity:
    tenant_id = str(claims["tid"])
    email = claims.get("email")
    # Never `preferred_username`: in a multi-tenant app any tenant admin can set it.
    return MicrosoftIdentity(
        tenant_id=tenant_id,
        object_id=str(claims["oid"]),
        email=email if isinstance(email, str) and email.strip() else None,
        email_verified=tenant_id == PERSONAL_TENANT_ID or _is_true(claims.get("xms_edov")),
    )


class MicrosoftClient:
    """One per API process (`app.state.microsoft`), closed in the lifespan."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._transport = transport
        self._http: httpx.AsyncClient | None = None
        self._keys: dict[str, PyJWK] = {}
        self._keys_fetched_at = 0.0

    @property
    def configured(self) -> bool:
        return is_configured(self._settings)

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                transport=self._transport, timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False
            )
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    @property
    def _authority(self) -> str:
        return self._settings.microsoft_authority.rstrip("/")

    async def exchange_code(self, code: str, code_verifier: str) -> str:
        """Redeem the authorization code; returns the ID token only."""
        secret = self._settings.microsoft_client_secret
        if not self._settings.microsoft_client_id or secret is None:
            raise MicrosoftError("not_configured")
        try:
            response = await self._client().post(
                f"{self._authority}/oauth2/v2.0/token",
                data={
                    "client_id": self._settings.microsoft_client_id,
                    "client_secret": secret.get_secret_value(),
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri(self._settings),
                    "code_verifier": code_verifier,
                    "scope": build_scopes("sign_in"),
                },
            )
        except httpx.HTTPError as error:
            raise MicrosoftError(f"token_http_{type(error).__name__}") from None
        if response.status_code != 200:
            # The body may name an AADSTS code; log the code only, never the description.
            try:
                body = response.json()
            except ValueError:
                body = {}
            raise MicrosoftError(f"token_status_{response.status_code}_{body.get('error', '')}")
        try:
            id_token = response.json()["id_token"]
        except (ValueError, KeyError, TypeError):
            raise MicrosoftError("token_no_id_token") from None
        # access_token / refresh_token are deliberately dropped here.
        return str(id_token)

    async def _fetch_keys(self) -> None:
        try:
            response = await self._client().get(f"{self._authority}/discovery/v2.0/keys")
            response.raise_for_status()
            keys = response.json()["keys"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise MicrosoftError("jwks_unavailable") from None
        parsed: dict[str, PyJWK] = {}
        for key in keys:
            try:
                parsed[str(key["kid"])] = PyJWK(key)
            except (jwt.PyJWTError, KeyError, ValueError):
                continue
        self._keys = parsed
        self._keys_fetched_at = time.monotonic()

    async def _signing_key(self, kid: str) -> PyJWK:
        age = time.monotonic() - self._keys_fetched_at
        stale = not self._keys or age > JWKS_MAX_AGE_SECONDS
        rollover = kid not in self._keys and age > JWKS_MIN_REFRESH_SECONDS
        if stale or rollover:
            await self._fetch_keys()
        try:
            return self._keys[kid]
        except KeyError:
            raise MicrosoftError("unknown_kid") from None

    async def validate_id_token(self, id_token: str, nonce: str) -> MicrosoftIdentity:
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError:
            raise MicrosoftError("id_token_malformed") from None
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise MicrosoftError("id_token_alg")
        key = await self._signing_key(str(header["kid"]))
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=key.key,
                algorithms=["RS256"],
                audience=self._settings.microsoft_client_id,
                leeway=CLOCK_SKEW_SECONDS,
                options={"require": ["exp", "iat", "aud", "iss", "tid", "oid", "nonce"]},
            )
        except jwt.PyJWTError as error:
            raise MicrosoftError(f"id_token_{type(error).__name__}") from None
        # With the `common` authority the issuer names the user's own tenant.
        if claims["iss"] != f"{LOGIN_HOST}/{claims['tid']}/v2.0":
            raise MicrosoftError("id_token_issuer")
        if claims["nonce"] != nonce:
            raise MicrosoftError("id_token_nonce")
        return identity_from_claims(claims)


def consent_error_code(error: str | None, description: str | None) -> str:
    """Map Microsoft's redirect error to a login page code. The description is never shown."""
    text = description or ""
    if error == "consent_required" or "AADSTS65001" in text or "AADSTS90094" in text:
        return "consent_required"
    # access_denied with an AADSTS code comes from a tenant policy (admin approval needed,
    # user not assigned), except AADSTS65004: the user declined consent themselves.
    if error == "access_denied" and "AADSTS" in text and "AADSTS65004" not in text:
        return "consent_required"
    return "microsoft_failed"
