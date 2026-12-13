"""A valid Fortnox access token for an organization, and the daily keep-alive (#129).

    token = await get_valid_access_token(db, settings, oauth, org_id)   # #130, #131
    outcome = await keep_alive(db, settings, oauth, org_id)             # the daily job

Fortnox access tokens last an hour and refresh tokens 45 days. Refresh tokens are single
use and rotate with no grace period: a second refresh with the same token fails and the
connection is lost. So every refresh runs with the connection's row locked
(`SELECT … FOR UPDATE`), re-checks the expiry after taking the lock (another process may
just have refreshed), and stores the new pair in the same transaction. The lock works
across the API and the arq worker.

When Fortnox refuses the refresh token (`invalid_grant`), the connection becomes
`auth_failed` as the system actor, with `fortnox.refresh_failed` in the audit log and the
status change in the field history; Inställningar → Fortnox then shows "Fortnox-anslutningen
har gått ut - anslut igen". Network errors and 5xx leave everything as it is.
"""

import logging
from datetime import timedelta
from typing import Literal
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.integrations.fortnox import connections
from crm.integrations.fortnox.oauth import FortnoxAuthError, FortnoxOAuth, TokenSet
from crm.security.keyring import Keyring, KeyringError, keyring_from_settings
from crm.tenant.tx import Connection, system_tx

logger = logging.getLogger("crm.integrations.fortnox")

FRESH_FOR = timedelta(minutes=5)
# Inställningar → Fortnox warns when no refresh has succeeded for this long; the job
# refreshes daily, and the refresh token itself lasts 45 days.
STALE_AFTER = timedelta(days=7)

KeepAliveOutcome = Literal["refreshed", "auth_failed", "unavailable", "not_connected"]


class FortnoxReauthRequired(Exception):
    """The connection is `auth_failed` or gone: an admin must connect again."""


class FortnoxTokenUnavailable(Exception):
    """A temporary failure (network, Fortnox 5xx, missing keys); try again later."""


async def _refresh_locked(
    conn: Connection,
    keyring: Keyring,
    oauth: FortnoxOAuth,
    org_id: UUID,
    stored: connections.StoredTokens,
) -> TokenSet:
    """Refresh with the row already locked; marks `auth_failed` on `invalid_grant`."""
    try:
        tokens = await oauth.refresh(stored.refresh_token)
    except FortnoxAuthError as error:
        if error.code in ("invalid_grant", "rejected"):
            if await connections.mark_auth_failed(conn, stored.connection_id, error.code):
                await log_audit_as(
                    conn,
                    organization_id=org_id,
                    actor_user_id=None,
                    actor_type="system",
                    request_id=None,
                    action="fortnox.refresh_failed",
                    target=("integration_connection", stored.connection_id),
                    metadata={"reason": error.code},
                )
            logger.warning("fortnox refresh refused", extra={"reason": error.code})
            raise FortnoxReauthRequired() from None
        logger.warning("fortnox refresh failed temporarily", extra={"reason": error.code})
        raise FortnoxTokenUnavailable() from None
    await connections.store_refreshed(conn, keyring, stored.connection_id, tokens)
    return tokens


async def get_valid_access_token(
    db: Database,
    settings: Settings,
    oauth: FortnoxOAuth,
    org_id: UUID,
    *,
    force_refresh: bool = False,
) -> str:
    """The decrypted access token (server code only). `force_refresh` after Fortnox
    answered `unauthorized` to a token that looked valid."""
    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        logger.error("fortnox tokens cannot be decrypted: check TOKEN_ENCRYPTION_KEYS")
        raise FortnoxTokenUnavailable() from None
    async with system_tx(db, org_id) as conn:
        try:
            stored = await connections.read_tokens(conn, keyring, org_id, lock=True)
        except KeyringError:
            logger.error("fortnox tokens cannot be decrypted: check TOKEN_ENCRYPTION_KEYS")
            raise FortnoxTokenUnavailable() from None
        if stored is None or stored.status != "active":
            raise FortnoxReauthRequired()
        fresh = stored.access_expires_at > clock.now() + FRESH_FOR
        if fresh and not force_refresh:
            return stored.access_token
        try:
            tokens = await _refresh_locked(conn, keyring, oauth, org_id, stored)
        except FortnoxReauthRequired:
            # Commit the `auth_failed` status and its audit row, then raise below.
            tokens = None
    if tokens is None:
        raise FortnoxReauthRequired()
    return tokens.access_token


async def keep_alive(
    db: Database, settings: Settings, oauth: FortnoxOAuth, org_id: UUID
) -> KeepAliveOutcome:
    """Refresh the organization's connection once, so the 45-day refresh token never runs
    out unused. Nothing to do for a connection that is not `active`."""
    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        logger.error("fortnox tokens cannot be decrypted: check TOKEN_ENCRYPTION_KEYS")
        return "unavailable"
    outcome: KeepAliveOutcome = "not_connected"
    async with system_tx(db, org_id) as conn:
        try:
            stored = await connections.read_tokens(conn, keyring, org_id, lock=True)
        except KeyringError:
            logger.error("fortnox tokens cannot be decrypted: check TOKEN_ENCRYPTION_KEYS")
            return "unavailable"
        if stored is None or stored.status != "active":
            return "not_connected"
        try:
            await _refresh_locked(conn, keyring, oauth, org_id, stored)
            outcome = "refreshed"
        except FortnoxReauthRequired:
            outcome = "auth_failed"
        except FortnoxTokenUnavailable:
            outcome = "unavailable"
    return outcome
