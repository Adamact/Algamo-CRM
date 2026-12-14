"""The CRM as the OAuth authorization server of the Claude connector (#391), behind the MCP
SDK's handlers (`mcp.server.auth`): they parse and validate the requests (client
authentication, PKCE S256, redirect URI and expiry checks); this provider stores and
checks everything against migration 0088's tables.

- **Registration** (RFC 7591, which Claude's connectors require): only redirect URIs in
  `MCP_ALLOWED_REDIRECT_URIS` (plus loopback in development). A client whose redirect URIs
  have since left the allowlist is unknown from then on.
- **Authorization:** the request is stored and the member is sent to the consent page
  (`/connect/claude`); `crm.mcp.grants` creates the grant and the single-use code.
- **Tokens:** opaque, only their SHA-256 stored. Access tokens live an hour; refresh
  tokens rotate (30 days idle). A used code or refresh token that comes back revokes the
  whole grant (it may have been stolen). Every access token is checked against the live
  grant, the connector switch and the member's active membership on every request.
"""

import logging
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from crm.audit.service import log_audit_as
from crm.auth.permissions import permissions_for
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.logging import request_id_var
from crm.mcp import storage, tokens, urls
from crm.security.keyring import Keyring, keyring_from_settings, keyring_or_unavailable
from crm.tenant.tx import Connection, mcp_tx

logger = logging.getLogger("crm.mcp")

# PKCE S256: base64url of a SHA-256, 43 characters (RFC 7636 allows up to 128).
CODE_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43,128}")
STATE_MAX = 2000
GRANT_TYPES = frozenset({"authorization_code", "refresh_token"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class McpAuthorizationCode(AuthorizationCode):
    organization_id: UUID
    grant_id: UUID
    user_id: UUID


class McpRefreshToken(RefreshToken):
    organization_id: UUID
    grant_id: UUID
    user_id: UUID


def _timestamp(value: datetime) -> int:
    return int(value.astimezone(UTC).timestamp())


class CrmOAuthProvider(
    OAuthAuthorizationServerProvider[McpAuthorizationCode, McpRefreshToken, AccessToken]
):
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.resource_url = urls.resource_url(settings)

    # --- clients --------------------------------------------------------------------------

    def redirect_allowed(self, uri: str) -> bool:
        if uri in self.settings.mcp_redirect_uris:
            return True
        if self.settings.app_env != "development":
            return False
        # Development: a local MCP client (the SDK's, an inspector) on any loopback port.
        parts = urlsplit(uri)
        return parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS and not parts.fragment

    def _keyring(self) -> Keyring | None:
        try:
            return keyring_from_settings(self.settings)
        except Exception:
            return None

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with self.db.transaction() as conn:
            row = await storage.client_row(conn, client_id)
        if row is None:
            return None
        info = storage.client_info(row, self._keyring() if row["client_secret_enc"] else None)
        uris = [str(uri) for uri in info.redirect_uris or []]
        if not uris or not all(self.redirect_allowed(uri) for uri in uris):
            # The allowlist changed since it registered: never redirect there again.
            return None
        # Which scopes a client may ask for is the server's to decide, not its
        # registration's: a client registered before `crm.write` existed may ask for it
        # too. What is granted stays the member's choice on the consent page.
        return info.model_copy(update={"scope": " ".join(tokens.SCOPES)})

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(uri) for uri in client_info.redirect_uris or []]
        if not uris or not all(self.redirect_allowed(uri) for uri in uris):
            raise RegistrationError(
                "invalid_redirect_uri", "redirect_uris must be in the server's allowlist"
            )
        if not set(client_info.grant_types) <= GRANT_TYPES:
            raise RegistrationError(
                "invalid_client_metadata",
                "grant_types may only be authorization_code and refresh_token",
            )
        keyring = None
        if client_info.client_secret:
            # 503 `unavailable` when TOKEN_ENCRYPTION_KEYS is missing: the server's problem.
            keyring = keyring_or_unavailable(self.settings, "an MCP client secret")
        async with self.db.transaction() as conn:
            await storage.insert_client(conn, client_info, keyring)
        logger.info("mcp_client_registered", extra={"client_id": client_info.client_id})

    # --- authorization --------------------------------------------------------------------

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource is not None and not urls.same_resource(
            params.resource, self.resource_url
        ):
            raise AuthorizeError("invalid_target", "this server issues tokens for its MCP only")
        if not CODE_CHALLENGE.fullmatch(params.code_challenge):
            raise AuthorizeError("invalid_request", "code_challenge must be an S256 challenge")
        if params.state is not None and len(params.state) > STATE_MAX:
            raise AuthorizeError("invalid_request", "state is too long")
        scopes = tokens.grantable(params.scopes)
        request = storage.NewRequest(
            client_id=client.client_id,
            redirect_uri=str(params.redirect_uri),
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            code_challenge=params.code_challenge,
            state=params.state,
            scopes=scopes,
            resource=params.resource,
        )
        async with self.db.transaction() as conn:
            token = await storage.create_request(conn, request, clock.now())
        return urls.consent_url(self.settings, token)

    # --- codes ----------------------------------------------------------------------------

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> McpAuthorizationCode | None:
        row = await self._lookup(authorization_code, "code", client.client_id)
        if row is None:
            return None
        if row["used_at"] is not None:
            await self._revoke_reused(row)
            return None
        return McpAuthorizationCode(
            code=authorization_code,
            scopes=row["scopes"],
            expires_at=row["expires_at"].timestamp(),
            client_id=row["client_id"],
            code_challenge=row["code_challenge"],
            redirect_uri=row["redirect_uri"],
            redirect_uri_provided_explicitly=row["redirect_uri_provided_explicitly"],
            resource=row["resource"],
            subject=str(row["user_id"]),
            organization_id=row["organization_id"],
            grant_id=row["grant_id"],
            user_id=row["user_id"],
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: McpAuthorizationCode
    ) -> OAuthToken:
        return await self._exchange(
            authorization_code.code,
            org_id=authorization_code.organization_id,
            grant_id=authorization_code.grant_id,
            user_id=authorization_code.user_id,
            scopes=authorization_code.scopes,
        )

    # --- refresh tokens -------------------------------------------------------------------

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> McpRefreshToken | None:
        row = await self._lookup(refresh_token, "refresh", client.client_id)
        if row is None:
            return None
        if row["used_at"] is not None:
            await self._revoke_reused(row)
            return None
        if not await self._member_may_read(row["organization_id"], row["user_id"]):
            return None
        return McpRefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            scopes=row["scopes"],
            expires_at=_timestamp(row["expires_at"]),
            resource=row["resource"],
            subject=str(row["user_id"]),
            organization_id=row["organization_id"],
            grant_id=row["grant_id"],
            user_id=row["user_id"],
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: McpRefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        return await self._exchange(
            refresh_token.token,
            org_id=refresh_token.organization_id,
            grant_id=refresh_token.grant_id,
            user_id=refresh_token.user_id,
            scopes=scopes,
        )

    # --- access tokens --------------------------------------------------------------------

    async def load_access_token(self, token: str) -> AccessToken | None:
        """Every MCP request: the grant is live (not revoked, the connector on, the
        organization not archived) and the member is still an active member who may read."""
        if not token.startswith(tokens.PREFIXES["access"]):
            return None
        row = await self._lookup(token, "access", None)
        if row is None or row["expires_at"] <= clock.now():
            return None
        org_id, user_id = row["organization_id"], row["user_id"]
        async with mcp_tx(self.db, org_id, user_id, request_id_var.get()) as conn:
            if not await self._may_read(conn, org_id, user_id):
                return None
            await storage.touch_grant(conn, row["grant_id"], clock.now())
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=row["scopes"],
            expires_at=_timestamp(row["expires_at"]),
            resource=self.resource_url,
            subject=str(user_id),
            claims={
                "organization_id": str(org_id),
                "user_id": str(user_id),
                "grant_id": str(row["grant_id"]),
            },
        )

    async def revoke_token(self, token: AccessToken | McpRefreshToken) -> None:
        """RFC 7009: the client revokes a token; the whole grant goes with it."""
        if isinstance(token, McpRefreshToken):
            org_id, grant_id, user_id = token.organization_id, token.grant_id, token.user_id
        else:
            claims = token.claims or {}
            org_id = UUID(claims["organization_id"])
            grant_id = UUID(claims["grant_id"])
            user_id = UUID(claims["user_id"])
        async with mcp_tx(self.db, org_id, user_id, request_id_var.get()) as conn:
            await revoke(conn, org_id, grant_id, reason="client", actor_user_id=user_id)

    # --- helpers --------------------------------------------------------------------------

    async def _lookup(
        self, token: str, kind: tokens.Kind, client_id: str | None
    ) -> dict[str, Any] | None:
        async with self.db.transaction() as conn:
            row = await storage.lookup(conn, token)
        if row is None or row["kind"] != kind or not row["live"]:
            return None
        if client_id is not None and row["client_id"] != client_id:
            return None
        return row

    async def _may_read(self, conn: Connection, org_id: UUID, user_id: UUID) -> bool:
        role = await storage.member_role(conn, org_id, user_id)
        return role is not None and "records.read" in permissions_for(role)

    async def _member_may_read(self, org_id: UUID, user_id: UUID) -> bool:
        async with mcp_tx(self.db, org_id, user_id) as conn:
            return await self._may_read(conn, org_id, user_id)

    async def _exchange(
        self,
        used: str,
        *,
        org_id: UUID,
        grant_id: UUID,
        user_id: UUID,
        scopes: list[str],
    ) -> OAuthToken:
        """Use the code or refresh token once and issue a new access and refresh token.
        Lost a race against another request with the same token: the grant is revoked."""
        now = clock.now()
        issued: OAuthToken | None = None
        async with mcp_tx(self.db, org_id, user_id, request_id_var.get()) as conn:
            if await storage.mark_used(conn, used, now):
                issued = await issue_tokens(conn, org_id, grant_id, scopes, self.resource_url)
            else:
                await revoke(conn, org_id, grant_id, reason="token_reuse", actor_user_id=None)
        if issued is None:
            raise TokenError("invalid_grant", "the grant was revoked: a token was reused")
        return issued

    async def _revoke_reused(self, row: dict[str, Any]) -> None:
        logger.warning(
            "mcp_token_reuse",
            extra={"grant_id": str(row["grant_id"]), "kind": row["kind"]},
        )
        async with mcp_tx(self.db, row["organization_id"], None) as conn:
            await revoke(
                conn,
                row["organization_id"],
                row["grant_id"],
                reason="token_reuse",
                actor_user_id=None,
            )


async def issue_tokens(
    conn: Connection, org_id: UUID, grant_id: UUID, scopes: list[str], resource: str
) -> OAuthToken:
    now = clock.now()
    access = await storage.insert_token(
        conn,
        org_id=org_id,
        grant_id=grant_id,
        kind="access",
        scopes=scopes,
        expires_at=now + tokens.ACCESS_TTL,
        resource=resource,
    )
    refresh = await storage.insert_token(
        conn,
        org_id=org_id,
        grant_id=grant_id,
        kind="refresh",
        scopes=scopes,
        expires_at=now + tokens.REFRESH_TTL,
        resource=resource,
    )
    return OAuthToken(
        access_token=access,
        token_type="Bearer",  # noqa: S106 (the token type, not a secret)
        expires_in=int(tokens.ACCESS_TTL.total_seconds()),
        refresh_token=refresh,
        scope=" ".join(scopes),
    )


async def revoke(
    conn: Connection,
    org_id: UUID,
    grant_id: UUID | None,
    *,
    reason: str,
    actor_user_id: UUID | None,
) -> int:
    """Revoke one grant (or, with `grant_id=None`, every grant of the organization) and
    audit each: `mcp_grant.revoked` with the reason. Returns how many were revoked."""
    revoked = await storage.revoke_grants(
        conn, org_id, reason=reason, by_user_id=actor_user_id, grant_id=grant_id
    )
    for grant in revoked:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=actor_user_id,
            actor_type="user" if actor_user_id is not None else "system",
            request_id=request_id_var.get(),
            action="mcp_grant.revoked",
            target=("mcp_grant", grant["id"]),
            metadata={
                "client_name": grant["client_name"],
                "scopes": grant["scopes"],
                "reason": reason,
            },
        )
    return len(revoked)
