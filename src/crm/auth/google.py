"""Sign in with Google (#124): an OpenID Connect client mirroring crm.auth.microsoft (#7).

- Scopes: exactly `openid email profile` (`SIGN_IN_SCOPES`), checked against the Google
  scope policy (crm.mail.google.scopes, docs/adr/0004-gmail-scopes.md) when the URL is
  built and again on the token response, which must grant nothing else.
- `build_authorize_url(...)`: authorization code flow with PKCE (S256), the flow's nonce,
  `prompt=select_account` and `access_type=online` (no refresh token is ever issued).
- `GoogleClient`: exchanges the code at Google's token endpoint and validates the ID token
  (signature via Google's cached JWKS, `iss`, `aud`, `exp`, `nonce`). The access token is
  discarded: sign-in persists no Google token.

Tests inject an `httpx.MockTransport`, so nothing here talks to Google in CI.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWK

from crm.core.config import Settings
from crm.mail.google.scopes import (
    SIGN_IN_SCOPES,
    GoogleScopeError,
    assert_granted_google_scopes,
    assert_requested_google_scopes,
)

logger = logging.getLogger("crm.auth.google")

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
# Google documents both forms of its issuer.
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
# `user_identities.tenant_id` of every Google account: `sub` is unique across Google.
TENANT = "https://accounts.google.com"
CALLBACK_PATH = "/api/auth/google/callback"

HTTP_TIMEOUT_SECONDS = 10.0
JWKS_MAX_AGE_SECONDS = 24 * 3600
JWKS_MIN_REFRESH_SECONDS = 300
CLOCK_SKEW_SECONDS = 120


class GoogleError(Exception):
    """The token exchange or ID token validation failed. `reason` is for logs only."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# The addresses Google itself issues: for these Google is the owner of the mailbox.
GOOGLE_MAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})


@dataclass(frozen=True)
class GoogleIdentity:
    """A Google account as crm.auth.identities links it."""

    subject: str
    email: str | None
    # Google vouches for the address **and is authoritative for it** (`email_authoritative`):
    # only then may the address link or create a CRM account. Google's bare `email_verified`
    # is not enough (see `email_authoritative`).
    email_verified: bool
    # The Workspace domain (`hd`), None for a consumer account.
    hosted_domain: str | None = None
    # The `name` claim (scope `profile`): the display name of a user created on joining.
    name: str | None = None
    # Google said `email_verified` but is not authoritative for the address: a consumer
    # Google account registered on an outside address. Refused as `unverified_domain`.
    outside_domain: bool = False

    provider = "google"
    tenant_id = TENANT

    @property
    def object_id(self) -> str:
        return self.subject


def sign_in_scope() -> str:
    """The `scope` parameter: `openid email profile`, checked against the policy."""
    return assert_requested_google_scopes(SIGN_IN_SCOPES)


def redirect_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


def is_configured(settings: Settings) -> bool:
    return bool(settings.google_client_id) and settings.google_client_secret is not None


def build_authorize_url(settings: Settings, *, state: str, nonce: str, code_challenge: str) -> str:
    params = {
        "client_id": settings.google_client_id or "",
        "response_type": "code",
        "redirect_uri": redirect_uri(settings),
        "scope": sign_in_scope(),
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
        "access_type": "online",
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _is_true(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


def email_authoritative(email: str, hosted_domain: str | None) -> bool:
    """Whether Google is authoritative for `email`, so its `email_verified` proves that the
    account owns the mailbox today (Google's OpenID Connect guidance):

    - a Google Workspace account (`hd` present): its organization verified the domain, and
      Workspace cannot hold an address outside its own domains;
    - an address Google issues itself (@gmail.com, @googlemail.com).

    Anything else is a consumer Google account registered on an outside address, such as
    anna@company.example whose mailbox is on Microsoft 365. Google checked that address once, at
    sign-up, and never again: whoever read one email there at some point would get a
    lasting login past the mailbox's own MFA. The same reason the Microsoft path requires
    `xms_edov` (security review 2026-12-06). docs/adr/0004-gmail-scopes.md.
    """
    if hosted_domain:
        return True
    domain = email.rsplit("@", 1)[-1].strip().lower()
    return domain in GOOGLE_MAIL_DOMAINS


def identity_from_claims(claims: dict[str, Any]) -> GoogleIdentity:
    raw_email = claims.get("email")
    email = raw_email if isinstance(raw_email, str) and raw_email.strip() else None
    hosted = claims.get("hd")
    hosted_domain = hosted if isinstance(hosted, str) and hosted else None
    name = claims.get("name")
    google_verified = email is not None and _is_true(claims.get("email_verified"))
    authoritative = email is not None and email_authoritative(email, hosted_domain)
    return GoogleIdentity(
        subject=str(claims["sub"]),
        email=email,
        email_verified=google_verified and authoritative,
        hosted_domain=hosted_domain,
        name=name.strip()[:200] if isinstance(name, str) and name.strip() else None,
        outside_domain=google_verified and not authoritative,
    )


class GoogleClient:
    """One per API process (`app.state.google`), closed in the lifespan."""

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

    async def exchange_code(self, code: str, code_verifier: str) -> str:
        """Redeem the authorization code; returns the ID token only."""
        secret = self._settings.google_client_secret
        if not self._settings.google_client_id or secret is None:
            raise GoogleError("not_configured")
        try:
            response = await self._client().post(
                TOKEN_URL,
                data={
                    "client_id": self._settings.google_client_id,
                    "client_secret": secret.get_secret_value(),
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri(self._settings),
                    "code_verifier": code_verifier,
                },
            )
        except httpx.HTTPError as error:
            raise GoogleError(f"token_http_{type(error).__name__}") from None
        if response.status_code != 200:
            # Log Google's error code only, never its description.
            try:
                body = response.json()
            except ValueError:
                body = {}
            error_code = body.get("error", "") if isinstance(body, dict) else ""
            raise GoogleError(f"token_status_{response.status_code}_{error_code}")
        try:
            payload = response.json()
            id_token = payload["id_token"]
        except (ValueError, KeyError, TypeError):
            raise GoogleError("token_no_id_token") from None
        # The grant must stay within the policy (R1): sign-in never holds a Gmail scope.
        try:
            assert_granted_google_scopes(payload.get("scope"))
        except GoogleScopeError:
            logger.error("google granted a scope outside the policy")
            raise GoogleError("token_scope") from None
        # access_token (and a refresh_token, which access_type=online never asks for) are
        # deliberately dropped here.
        return str(id_token)

    async def _fetch_keys(self) -> None:
        try:
            response = await self._client().get(JWKS_URL)
            response.raise_for_status()
            keys = response.json()["keys"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise GoogleError("jwks_unavailable") from None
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
            raise GoogleError("unknown_kid") from None

    async def validate_id_token(self, id_token: str, nonce: str) -> GoogleIdentity:
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError:
            raise GoogleError("id_token_malformed") from None
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise GoogleError("id_token_alg")
        key = await self._signing_key(str(header["kid"]))
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=key.key,
                algorithms=["RS256"],
                audience=self._settings.google_client_id,
                leeway=CLOCK_SKEW_SECONDS,
                options={"require": ["exp", "iat", "aud", "iss", "sub", "nonce"]},
            )
        except jwt.PyJWTError as error:
            raise GoogleError(f"id_token_{type(error).__name__}") from None
        if claims["iss"] not in ISSUERS:
            raise GoogleError("id_token_issuer")
        if claims["nonce"] != nonce:
            raise GoogleError("id_token_nonce")
        return identity_from_claims(claims)


def error_code(error: str | None) -> str:
    """Google's redirect error as a login page code. Its description is never shown."""
    return "google_denied" if error == "access_denied" else "google_failed"
