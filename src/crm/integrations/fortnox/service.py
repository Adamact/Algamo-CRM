"""Connecting Älgamo's Fortnox, read only (#129): the flow behind "Anslut Fortnox".

1. `start` (an admin on Inställningar → Fortnox) creates a single-use state bound to the
   user and the organization, and returns Fortnox's authorization URL with the four
   scopes and PKCE S256.
2. `complete` (the fixed callback) consumes the state, checks it belongs to the session's
   user, who must still be an admin of the organization with the flag on, exchanges the
   code, reads `/3/companyinformation` so the page can say "Ansluten till {Företagsnamn}
   ({org.nr})", and stores the encrypted tokens with `fortnox.connected` in the audit log.
3. `disconnect` ("Koppla från Fortnox") clears the tokens, sets `disconnected` and asks
   Fortnox to revoke the refresh token (best effort). Data synced by #130 and #131 stays.

The flag `integrations.fortnox_enabled` is set by the platform admin only (`set_enabled`).
While it is off every Fortnox route of the organization answers 404.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
from psycopg.types.json import Jsonb

from crm.audit.service import log_audit, log_audit_as
from crm.auth.oauth_state import StartedFlow, StateInvalid, consume_state, start_flow
from crm.auth.permissions import can
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.integrations.fortnox import connections
from crm.integrations.fortnox.client import FortnoxApiError, FortnoxClient
from crm.integrations.fortnox.oauth import FortnoxAuthError, FortnoxOAuth
from crm.integrations.fortnox.tokens import STALE_AFTER
from crm.integrations.settings import IntegrationSettings
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.context import OrgContext, member_context
from crm.tenant.tx import Connection, bootstrap_tx, org_tx, set_context

# The flow cookie must reach the callback.
COOKIE_PATH = "/api/integrations/fortnox"
PERMISSION = "org.settings.update"


def settings_path(slug: str) -> str:
    return f"/o/{slug}/settings/fortnox"


@dataclass(frozen=True)
class Outcome:
    """Where the callback sends the browser: the organization's Fortnox page with a code
    (`connected` or an error code), never a token or company detail in the URL."""

    slug: str | None
    code: str


async def is_enabled(conn: Connection, org_id: UUID) -> bool:
    cur = await conn.execute(
        "select settings -> 'integrations' as value from organizations where id = %s",
        (org_id,),
    )
    row = await cur.fetchone()
    stored = row["value"] if row and isinstance(row["value"], dict) else {}
    return IntegrationSettings.model_validate(stored).fortnox_enabled


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def card(row: dict[str, Any] | None, oauth: FortnoxOAuth) -> dict[str, Any]:
    """The connection card of Inställningar → Fortnox (never a token)."""
    if row is None:
        return {
            "status": "not_connected",
            "configured": oauth.configured,
            "company_name": None,
            "organization_number": None,
            "connected_at": None,
            "connected_by_user_id": None,
            "last_refreshed_at": None,
            "refresh_stale": False,
            "last_error": None,
            "scopes": [],
        }
    rotated = row["refresh_last_rotated_at"]
    active = row["status"] == "active"
    return {
        "status": row["status"],
        "configured": oauth.configured,
        "company_name": row["external_tenant_name"]
        if active or row["status"] == "auth_failed"
        else None,
        "organization_number": row["external_tenant_id"]
        if active or row["status"] == "auth_failed"
        else None,
        "connected_at": _iso(row["connected_at"]),
        "connected_by_user_id": str(row["connected_by_user_id"])
        if row["connected_by_user_id"]
        else None,
        "last_refreshed_at": _iso(rotated),
        "refresh_stale": bool(active and rotated and rotated < clock.now() - STALE_AFTER),
        "last_error": row["last_error"],
        "scopes": list(row["scopes"] or []),
    }


async def status(ctx: OrgContext, oauth: FortnoxOAuth) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await connections.get_connection(conn, ctx.org.id)
    return card(row, oauth)


async def start(
    db: Database,
    settings: Settings,
    oauth: FortnoxOAuth,
    *,
    user_id: UUID,
    org_id: UUID,
    org_slug: str,
) -> tuple[str, StartedFlow]:
    if not oauth.configured:
        raise FortnoxAuthError("not_configured")
    async with db.transaction() as conn:
        flow = await start_flow(
            conn,
            settings,
            "connect_fortnox",
            settings_path(org_slug),
            extra={"u": str(user_id), "o": str(org_id), "s": org_slug},
        )
    return oauth.authorization_url(flow.state, flow.code_challenge), flow


async def abandon(
    db: Database, settings: Settings, *, session_user_id: UUID, state: str, cookie_nonce: str | None
) -> str | None:
    """Fortnox answered with an error (the admin cancelled): use up the state and return
    the organization's slug to go back to, or None when the state is not this user's."""
    try:
        async with db.transaction() as conn:
            consumed = await consume_state(conn, settings, state, cookie_nonce, "connect_fortnox")
    except StateInvalid:
        return None
    extra = consumed.extra or {}
    if extra.get("u") != str(session_user_id):
        return None
    return str(extra.get("s") or "") or None


async def _admin_with_flag(
    db: Database, conn: Connection, org_id: UUID, user_id: UUID
) -> str | None:
    """None when the user may connect Fortnox here, else the refusal code."""
    ctx = await member_context(conn, db, org_id, user_id)
    if ctx is None:
        return "not_member"
    if not can(ctx, PERMISSION):
        return "forbidden"
    if not await is_enabled(conn, org_id):
        return "not_enabled"
    return None


async def complete(
    db: Database,
    settings: Settings,
    oauth: FortnoxOAuth,
    *,
    session_user_id: UUID,
    state: str,
    cookie_nonce: str | None,
    code: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Outcome:
    """Finish a connection; raises StateInvalid for a tampered, used, expired or foreign
    state (nothing stored)."""
    async with db.transaction() as conn:
        consumed = await consume_state(conn, settings, state, cookie_nonce, "connect_fortnox")
    extra: dict[str, Any] = consumed.extra or {}
    slug = str(extra.get("s") or "") or None
    if extra.get("u") != str(session_user_id) or not extra.get("o"):
        return Outcome(slug, "state_mismatch")
    org_id = UUID(str(extra["o"]))

    async with db.transaction() as conn:
        await set_context(
            conn, org_id=org_id, user_id=session_user_id, actor_type="user", source="ui"
        )
        refusal = await _admin_with_flag(db, conn, org_id, session_user_id)
    if refusal:
        return Outcome(slug, refusal)
    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        return Outcome(slug, "not_configured")
    try:
        tokens = await oauth.exchange_code(code, consumed.code_verifier)
    except FortnoxAuthError as error:
        return Outcome(slug, error.code)
    try:
        async with FortnoxClient(tokens.access_token, transport=transport) as fortnox:
            info = await fortnox.company_information()
    except FortnoxApiError as error:
        # `forbidden`: most often the company has no integration licence in Fortnox.
        return Outcome(
            slug, "license_missing" if error.code == "forbidden" else "company_unavailable"
        )
    name = str(info.get("CompanyName") or "")[:200] or None
    number = str(info.get("OrganizationNumber") or "")[:50] or None

    async with db.transaction() as conn:
        await set_context(
            conn, org_id=org_id, user_id=session_user_id, actor_type="user", source="ui"
        )
        # Checked again in the transaction that stores the tokens.
        refusal = await _admin_with_flag(db, conn, org_id, session_user_id)
        if refusal:
            return Outcome(slug, refusal)
        row = await connections.save_connected(
            conn,
            keyring,
            org_id=org_id,
            user_id=session_user_id,
            tokens=tokens,
            tenant_name=name,
            tenant_id=number,
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=session_user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="fortnox.connected",
            target=("integration_connection", row["id"]),
            metadata={"connection_id": str(row["id"]), "scopes": list(tokens.scopes)},
        )
    return Outcome(slug, "connected")


async def disconnect(ctx: OrgContext, settings: Settings, oauth: FortnoxOAuth) -> dict[str, Any]:
    refresh_token: str | None = None
    async with org_tx(ctx) as conn:
        try:
            stored = await connections.read_tokens(
                conn, keyring_from_settings(settings), ctx.org.id, lock=True
            )
            refresh_token = stored.refresh_token if stored else None
        except KeyringError:
            refresh_token = None  # still disconnect: the tokens are deleted either way
        connection_id = await connections.disconnect(conn, ctx.org.id, ctx.user.id)
        if connection_id is None:
            raise ApiError(409, "not_connected")
        revoked = await oauth.revoke(refresh_token) if refresh_token else False
        await log_audit(
            conn,
            ctx,
            "fortnox.disconnected",
            target=("integration_connection", connection_id),
            metadata={"connection_id": str(connection_id), "revoked": revoked},
        )
        row = await connections.get_connection(conn, ctx.org.id)
    return card(row, oauth)


async def set_enabled(db: Database, *, admin_user_id: UUID, org_id: UUID, enabled: bool) -> bool:
    """The platform admin turns the Fortnox flag on or off. True when it changed. The
    change is in the field history (`settings.integrations`) and the audit log."""
    async with bootstrap_tx(db, org_id, admin_user_id, "ui") as conn:
        cur = await conn.execute("select 1 from organizations where id = %s", (org_id,))
        if await cur.fetchone() is None:
            raise ApiError(404, "not_found")
        if await is_enabled(conn, org_id) == enabled:
            return False
        cur = await conn.execute(
            "select settings -> 'integrations' as value from organizations where id = %s",
            (org_id,),
        )
        row = await cur.fetchone()
        current = row["value"] if row and isinstance(row["value"], dict) else {}
        updated = IntegrationSettings.model_validate({**current, "fortnox_enabled": enabled})
        await conn.execute(
            "update organizations"
            " set settings = jsonb_set(settings, '{integrations}', %s, true),"
            " updated_by_user_id = %s where id = %s",
            (Jsonb(updated.model_dump(mode="json")), admin_user_id, org_id),
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=admin_user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="fortnox.enabled" if enabled else "fortnox.disabled",
            target=("organization", org_id),
        )
    return True
