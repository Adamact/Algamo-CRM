"""The people's side of the Claude connector (#391): the admin's switch, the member's
consent and the list of connections ("Anslutna appar").

- **The switches** are the organization settings `claudeConnector.enabled` and
  `claudeConnector.write_enabled`, both off by default (owner decisions 2026-12-14:
  Anthropic processes what Claude reads and writes; Claude may change records only where
  an admin allows it). Only `PUT /claude-connector` changes them (server keys, so the
  generic settings PATCH cannot). Switching the connector off revokes every grant in the
  organization at once; switching changes off stops every write tool at its next call,
  and the grants keep reading.
- **Consent:** the authorization request's link brings the member to `/connect/claude`.
  They pick one of their organizations where the connector is on, and, where changes are
  allowed and their role may write, whether Claude may change records too (`crm.write`).
  Approving creates the grant and a single-use code (60 s) and sends the browser back to
  Claude.
- **Revocation:** a member revokes their own grants, an admin anyone's.
"""

from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from mcp.server.auth.provider import construct_redirect_uri
from pydantic import BaseModel

from crm.audit.service import log_audit, log_audit_as
from crm.auth.deps import CurrentUser
from crm.auth.permissions import can, forbidden, permissions_for
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.mcp import provider, storage, tokens, urls
from crm.tenant.context import OrgContext
from crm.tenant.settings import get_org_settings, register_settings_section, update_org_settings
from crm.tenant.tx import Connection, mcp_tx, user_tx

SECTION = "claudeConnector"


class ClaudeConnectorSettings(BaseModel):
    # Off by default; an admin switches it on per organization.
    enabled: bool = False
    # Whether connections may create and change records (`crm.write`); off by default.
    write_enabled: bool = False


CLAUDE_CONNECTOR_SETTINGS = register_settings_section(
    SECTION, ClaudeConnectorSettings, server_keys=frozenset({"enabled", "write_enabled"})
)

REVOKE_REASONS = ("member", "admin", "connector_disabled", "client", "token_reuse", "expired")

# Field history of the grants (R4): approval and revocation.
REGISTRY.register(
    EntityType(
        entity_type="mcp_grant",
        table="mcp_grants",
        label_key="entities.mcp_grant",
        display_sql="client_name",
        href_template="/o/{org_slug}/settings/claude",
        fields={
            "user_id": FieldSpec("fields.mcp_grant.user", "user"),
            "client_id": FieldSpec("fields.mcp_grant.client_id", "text"),
            "client_name": FieldSpec("fields.mcp_grant.client_name", "text"),
            "scopes": FieldSpec("fields.mcp_grant.scopes", "json"),
            "revoked_at": FieldSpec("fields.mcp_grant.revoked_at", "date"),
            "revoked_by_user_id": FieldSpec("fields.mcp_grant.revoked_by", "user"),
            "revoke_reason": FieldSpec("fields.mcp_grant.revoke_reason", "select", REVOKE_REASONS),
        },
    )
)


def request_gone() -> ApiError:
    """Unknown, expired or already decided: the member starts again from Claude."""
    return ApiError(404, "claude_request_not_found")


# --- consent ----------------------------------------------------------------------------


async def member_organizations(db: Database, user: CurrentUser) -> list[dict[str, Any]]:
    """The member's active memberships in organizations that are not archived, with
    whether the connector is on there, whether it may change records there, and whether
    their role may read and write."""
    async with user_tx(db, user.id) as conn:
        cur = await conn.execute(
            "select o.id, o.slug, o.name, m.role,"
            " coalesce((o.settings -> %s ->> 'enabled')::boolean, false) as enabled,"
            " coalesce((o.settings -> %s ->> 'write_enabled')::boolean, false)"
            " as write_enabled"
            " from memberships m join organizations o on o.id = m.organization_id"
            " where m.user_id = %s and m.status = 'active' and o.archived_at is null"
            " order by o.name, o.id",
            (SECTION, SECTION, user.id),
        )
        rows = await cur.fetchall()
    return [
        {
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "enabled": bool(row["enabled"]),
            "write_enabled": bool(row["enabled"]) and bool(row["write_enabled"]),
            "can_read": "records.read" in permissions_for(row["role"]),
            "can_write": "records.write" in permissions_for(row["role"]),
        }
        for row in rows
    ]


async def consent_details(db: Database, user: CurrentUser, request_token: str) -> dict[str, Any]:
    async with db.transaction() as conn:
        request = await storage.open_request(conn, request_token, clock.now())
    if request is None:
        raise request_gone()
    return {
        "client_name": request["client_name"],
        # Where the browser goes afterwards, so the member sees it is Claude's own site.
        "redirect_host": urlsplit(request["redirect_uri"]).hostname,
        "scopes": request["scopes"],
        "expires_at": request["expires_at"],
        "organizations": [
            {
                **{key: org[key] for key in ("id", "slug", "name", "enabled")},
                # Claude may be allowed to change records here: changes are on and the
                # member's role may write.
                "write_available": org["write_enabled"] and org["can_write"],
            }
            for org in await member_organizations(db, user)
            if org["can_read"]
        ],
    }


def granted_scopes(requested: list[str], org: dict[str, Any], allow_write: bool) -> list[str]:
    """Read always; write only when Claude asked for it, the member allowed it, changes are
    on in the organization and the member's role may write. Asking for write where it is
    not available is refused, so the member never believes Claude got it."""
    if not allow_write:
        return [tokens.READ_SCOPE]
    if tokens.WRITE_SCOPE not in requested:
        raise ApiError(409, "claude_write_not_requested")
    if not org["write_enabled"]:
        raise ApiError(409, "claude_write_disabled")
    if not org["can_write"]:
        raise forbidden()
    return [tokens.READ_SCOPE, tokens.WRITE_SCOPE]


async def approve(
    db: Database,
    settings: Settings,
    user: CurrentUser,
    request_token: str,
    org_id: UUID,
    *,
    allow_write: bool = False,
) -> str:
    """Create the grant and its code; returns where to send the browser (Claude)."""
    orgs = {org["id"]: org for org in await member_organizations(db, user)}
    org = orgs.get(org_id)
    if org is None:
        raise ApiError(404, "not_found")
    if not org["can_read"]:
        raise forbidden()
    if not org["enabled"]:
        raise ApiError(409, "claude_connector_disabled")
    now = clock.now()
    async with mcp_tx(db, org_id, user.id, request_id_var.get()) as conn:
        request = await storage.open_request(conn, request_token, now)
        if request is None:
            raise request_gone()
        scopes = granted_scopes(request["scopes"], org, allow_write)
        if not await storage.decide_request(conn, request["id"], now):
            raise request_gone()
        name = request["client_name"] or "Claude"
        grant_id = await storage.create_grant(
            conn,
            org_id=org_id,
            user_id=user.id,
            client_id=request["client_id"],
            client_name=name,
            scopes=scopes,
        )
        code = await storage.insert_token(
            conn,
            org_id=org_id,
            grant_id=grant_id,
            kind="code",
            scopes=scopes,
            expires_at=now + tokens.CODE_TTL,
            resource=urls.resource_url(settings),
            code=storage.CodeFields(
                code_challenge=request["code_challenge"],
                redirect_uri=request["redirect_uri"],
                redirect_uri_provided_explicitly=request["redirect_uri_provided_explicitly"],
            ),
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=user.id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mcp_grant.created",
            target=("mcp_grant", grant_id),
            metadata={"client_name": name, "scopes": scopes},
        )
    return construct_redirect_uri(request["redirect_uri"], code=code, state=request["state"])


async def deny(db: Database, request_token: str) -> str:
    """ "Avbryt": Claude hears `access_denied` (RFC 6749 4.1.2.1)."""
    now = clock.now()
    async with db.transaction() as conn:
        request = await storage.open_request(conn, request_token, now)
        if request is None or not await storage.decide_request(conn, request["id"], now):
            raise request_gone()
    return construct_redirect_uri(
        request["redirect_uri"], error="access_denied", state=request["state"]
    )


# --- the organization's connections -----------------------------------------------------


def grant_out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user": {"id": row["user_id"], "name": row["user_name"]},
        "client_name": row["client_name"],
        "scopes": row["scopes"],
        "created_at": row["created_at"],
        "last_used_at": row["last_used_at"],
    }


async def overview(conn: Connection, ctx: OrgContext, settings: Settings) -> dict[str, Any]:
    """The switch, the connector's address and the connections: every member's for an
    admin, the member's own otherwise."""
    current = await get_org_settings(conn, ctx, SECTION)
    is_admin = can(ctx, "org.settings.update")
    rows = await storage.list_grants(conn, ctx.org.id, user_id=None if is_admin else ctx.user.id)
    return {
        "enabled": bool(getattr(current, "enabled", False)),
        "write_enabled": bool(getattr(current, "write_enabled", False)),
        "url": urls.resource_url(settings),
        "can_manage": is_admin,
        "grants": [grant_out(row) for row in rows],
    }


async def set_enabled(conn: Connection, ctx: OrgContext, enabled: bool) -> int:
    """Switch the connector; off revokes every grant. Returns how many were revoked."""
    current = await get_org_settings(conn, ctx, SECTION)
    if bool(getattr(current, "enabled", False)) == enabled:
        return 0
    await update_org_settings(conn, ctx, SECTION, {"enabled": enabled}, server=True)
    revoked = 0
    if not enabled:
        revoked = await provider.revoke(
            conn, ctx.org.id, None, reason="connector_disabled", actor_user_id=ctx.user.id
        )
    await log_audit(
        conn,
        ctx,
        "mcp.enabled" if enabled else "mcp.disabled",
        target=("organization", ctx.org.id),
        metadata={"revoked_grants": revoked} if not enabled else None,
    )
    return revoked


async def set_write_enabled(conn: Connection, ctx: OrgContext, write_enabled: bool) -> bool:
    """Allow or stop changes through Claude. Grants are kept: with changes off, a grant's
    write scope does nothing (every write tool checks this setting on every call), and
    switching back on lets the connections that were allowed to write do so again.
    Returns whether anything changed."""
    current = await get_org_settings(conn, ctx, SECTION)
    if bool(getattr(current, "write_enabled", False)) == write_enabled:
        return False
    await update_org_settings(conn, ctx, SECTION, {"write_enabled": write_enabled}, server=True)
    await log_audit(
        conn,
        ctx,
        "mcp.write_enabled" if write_enabled else "mcp.write_disabled",
        target=("organization", ctx.org.id),
    )
    return True


async def write_allowed(conn: Connection, ctx: OrgContext) -> bool:
    """Every write tool call: the connector is on and changes are allowed right now."""
    current = await get_org_settings(conn, ctx, SECTION)
    return bool(getattr(current, "enabled", False)) and bool(
        getattr(current, "write_enabled", False)
    )


async def revoke_grant(conn: Connection, ctx: OrgContext, grant_id: UUID) -> None:
    """A member revokes their own connection, an admin anyone's. Another organization's
    grant, someone else's for a member, or an already revoked one: 404."""
    grant = await storage.get_grant(conn, ctx.org.id, grant_id)
    is_admin = can(ctx, "org.settings.update")
    if grant is None or grant["revoked_at"] is not None:
        raise ApiError(404, "not_found")
    own = grant["user_id"] == ctx.user.id
    if not own and not is_admin:
        raise ApiError(404, "not_found")
    await provider.revoke(
        conn, ctx.org.id, grant_id, reason="member" if own else "admin", actor_user_id=ctx.user.id
    )
