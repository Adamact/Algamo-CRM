"""GraphMailProvider (#69): Outlook / Microsoft 365 through Microsoft Graph.

This issue implements the connect part (authorization URL, code exchange, refresh) and
passes that part of the provider contract suite. Sync (#76) and drafts (#74) follow; until
then those methods raise NotImplementedError. Like every provider it cannot send (R1):
scopes go through `build_scope_param`, granted scopes through `assert_no_send_scope`, and
every HTTP call through `mail_http_client`.
"""

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from crm.core.config import Settings
from crm.mail.errors import ForbiddenMailScopeError
from crm.mail.graph.client import GraphClient, GraphError
from crm.mail.guards import assert_no_send_scope, mail_http_client
from crm.mail.provider import (
    CreatedDraft,
    DraftInput,
    DraftLink,
    DraftStatus,
    MailboxProfile,
    MessagePage,
    ProviderContext,
    ProviderMessage,
    ProviderTokenSet,
)
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES, build_scope_param

TOKEN_TIMEOUT_SECONDS = 15.0
READ_WRITE_SCOPE = "mail.readwrite"


# Microsoft's answers that mean "the user has to sign in again" (#70). The AADSTS codes
# are in error_description; only the code is ever logged, never the description.
REAUTH_CODES = {
    "AADSTS70008": "invalid_grant",  # the refresh token expired
    "AADSTS50173": "invalid_grant",  # the password changed
    "AADSTS700082": "invalid_grant",  # unused for 90 days
    "AADSTS50076": "interaction_required",  # MFA needed
    "AADSTS50079": "interaction_required",  # MFA registration needed
    "AADSTS65001": "consent_revoked",
}


def token_error_reason(response: httpx.Response) -> str:
    """`invalid_grant`, `interaction_required`, `consent_revoked`, `transient` (5xx) or
    `token_failed`."""
    if response.status_code >= 500:
        return "transient"
    try:
        body = response.json()
    except ValueError:
        body = {}
    description = str(body.get("error_description", "")) if isinstance(body, dict) else ""
    for code, reason in REAUTH_CODES.items():
        if code in description:
            return reason
    error = body.get("error") if isinstance(body, dict) else None
    if error in ("invalid_grant", "interaction_required"):
        return str(error)
    return "token_failed"


class MailConnectError(Exception):
    """Connecting or refreshing failed. `code` is shown to the user as a catalog message:
    `not_configured`, `token_failed`, `missing_scope`, `send_scope`, `no_mailbox`, and
    for refreshes `invalid_grant`, `interaction_required`, `consent_revoked`, `transient`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _tenant_from_id_token(id_token: str | None) -> str | None:
    """The `tid` claim. The token came straight from Microsoft's token endpoint over TLS,
    so the claims are read without verifying the signature; only the tenant id is used."""
    if not id_token or id_token.count(".") != 2:
        return None
    try:
        body = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, json.JSONDecodeError):
        return None
    tid = claims.get("tid") if isinstance(claims, dict) else None
    return str(tid) if tid else None


class GraphMailProvider:
    id = "microsoft"

    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def _authority(self) -> str:
        return self._settings.microsoft_authority.rstrip("/")

    # --- connect ---------------------------------------------------------------------

    def build_authorization_url(
        self,
        state: str,
        code_challenge: str,
        redirect_uri: str,
        login_hint: str | None = None,
    ) -> str:
        if not self._settings.microsoft_client_id:
            raise MailConnectError("not_configured")
        query = {
            "client_id": self._settings.microsoft_client_id,
            "response_type": "code",
            "response_mode": "query",
            "redirect_uri": redirect_uri,
            "scope": build_scope_param(MICROSOFT_MAIL_SCOPES),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        if login_hint:
            query["login_hint"] = login_hint
        return f"{self._authority}/oauth2/v2.0/authorize?{urlencode(query)}"

    async def _token(self, data: dict[str, str]) -> dict[str, Any]:
        secret = self._settings.microsoft_client_secret
        if not self._settings.microsoft_client_id or secret is None:
            raise MailConnectError("not_configured")
        async with mail_http_client(
            transport=self._transport, timeout=TOKEN_TIMEOUT_SECONDS, follow_redirects=False
        ) as http:
            try:
                response = await http.post(
                    f"{self._authority}/oauth2/v2.0/token",
                    data={
                        **data,
                        "client_id": self._settings.microsoft_client_id,
                        "client_secret": secret.get_secret_value(),
                        "scope": build_scope_param(MICROSOFT_MAIL_SCOPES),
                    },
                )
            except httpx.HTTPError:
                raise MailConnectError("transient") from None
        if response.status_code != 200:
            raise MailConnectError(token_error_reason(response))
        try:
            payload: dict[str, Any] = response.json()
        except ValueError:
            raise MailConnectError("token_failed") from None
        return payload

    def _token_set(self, payload: dict[str, Any]) -> ProviderTokenSet:
        """Checks the scopes Microsoft actually granted (the `scope` field: tokens of
        personal accounts are opaque): never a send scope, always Mail.ReadWrite."""
        granted = str(payload.get("scope", "")).split()
        try:
            assert_no_send_scope(granted)
        except ForbiddenMailScopeError:
            raise MailConnectError("send_scope") from None
        if not any(scope.lower().endswith(READ_WRITE_SCOPE) for scope in granted):
            raise MailConnectError("missing_scope")
        try:
            return ProviderTokenSet(
                access_token=str(payload["access_token"]),
                refresh_token=str(payload["refresh_token"]),
                expires_at=datetime.now(UTC) + timedelta(seconds=int(payload["expires_in"])),
                granted_scopes=tuple(granted),
            )
        except (KeyError, TypeError, ValueError):
            raise MailConnectError("token_failed") from None

    async def exchange_code(
        self, code: str, code_verifier: str, redirect_uri: str
    ) -> tuple[ProviderTokenSet, MailboxProfile]:
        payload = await self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            }
        )
        tokens = self._token_set(payload)
        async with GraphClient(tokens.access_token, transport=self._transport) as graph:
            try:
                me = await graph.get_json(
                    "/me", **{"$select": "id,displayName,mail,userPrincipalName"}
                )
            except GraphError:
                raise MailConnectError("token_failed") from None
            try:
                # Accounts without an Exchange Online mailbox fail here.
                await graph.get_json("/me/mailFolders/inbox", **{"$select": "id"})
            except GraphError:
                raise MailConnectError("no_mailbox") from None
        address = me.get("mail") or me.get("userPrincipalName")
        if not me.get("id") or not address:
            raise MailConnectError("no_mailbox")
        profile = MailboxProfile(
            provider_account_id=str(me["id"]),
            email_address=str(address),
            display_name=me.get("displayName"),
            provider_tenant_id=_tenant_from_id_token(payload.get("id_token")),
        )
        return tokens, profile

    async def refresh(self, refresh_token: str) -> ProviderTokenSet:
        payload = await self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})
        return self._token_set(payload)

    # --- sync (#76) and drafts (#74) -----------------------------------------------------

    async def list_messages(
        self,
        ctx: ProviderContext,
        folder_id: str,
        cursor: str | None,
        since: datetime | None,
    ) -> MessagePage:
        raise NotImplementedError("Graph sync arrives with #76")

    async def get_message(
        self,
        ctx: ProviderContext,
        provider_message_id: str,
        include_body: bool = False,
        include_headers: bool = False,
    ) -> ProviderMessage:
        raise NotImplementedError("Graph sync arrives with #76")

    async def create_draft(self, ctx: ProviderContext, draft: DraftInput) -> CreatedDraft:
        raise NotImplementedError("Graph drafts arrive with #74")

    async def get_draft_status(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftStatus:
        raise NotImplementedError("Graph drafts arrive with #74")

    async def get_draft_link(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftLink:
        raise NotImplementedError("Graph drafts arrive with #74")
