"""Connecting a Gmail mailbox for metadata sync (#125): the flow behind "Anslut Gmail".

1. `start` (from an organization's E-post page) creates a single-use state bound to the
   user and the organization and returns Google's authorization URL for exactly
   `gmail.metadata`, with PKCE S256 (crm.mail.google.oauth).
2. `complete` (the callback) consumes the state, checks that it belongs to the session's
   user and that they are still an active member, and exchanges the code. **A grant with
   a scope outside the policy** (R1, ADR 0004) is revoked at Google, nothing is stored and
   `mail_account.connect_refused` is audited ("Kontot har behörigheter som Älgamo CRM
   inte får använda"). Otherwise the mailbox's address comes from Gmail's profile and one
   transaction stores the account (`provider = 'google'`), the encrypted tokens and the
   link to this organization, with `mail_account.connected`.

One Gmail mailbox per user. Connecting another Google account while one is connected is
refused (`gmail_other_account`, the new grant revoked): disconnect first. A mailbox
connected in another of the user's organizations is used here with `link_here`.

"Koppla från Gmail" (`disconnect`) revokes the grant at Google (best effort), then the
shared disconnect (crm.mail.disconnect_service) removes every link, soft-deletes the
mailbox, deletes the tokens and forgets where the sync stood. Synced messages stay as
history, as the visibility settings say.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.auth.oauth_state import StartedFlow, StateInvalid, consume_state, start_flow
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.mail import disconnect_service
from crm.mail.google import oauth
from crm.mail.google.client import GmailClient, GmailError, http_client
from crm.mail.graph.provider import MailConnectError
from crm.mail.provider import MailboxProfile, ProviderTokenSet
from crm.mail.repo import accounts, credentials, links
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.tx import Connection, set_context

logger = logging.getLogger("crm.mail.google")

PROVIDER = "google"
SYNC_NOW_INTERVAL = timedelta(minutes=1)


def settings_path(slug: str) -> str:
    return f"/o/{slug}/settings/email"


@dataclass(frozen=True)
class Outcome:
    """Where the callback sends the browser: the organization's E-post page with
    `?gmail=connected` or `?gmail_error=<code>`, never an address or token in the URL."""

    slug: str | None
    code: str
    # The connected mailbox, so the callback can start its first sync.
    account_id: UUID | None = None


async def start(
    db: Database,
    settings: Settings,
    *,
    user_id: UUID,
    user_email: str,
    org_id: UUID,
    org_slug: str,
) -> tuple[str, StartedFlow]:
    if not oauth.is_enabled(settings):
        raise MailConnectError("gmail_not_available")
    async with db.transaction() as conn:
        flow = await start_flow(
            conn,
            settings,
            "connect_gmail",
            settings_path(org_slug),
            extra={"u": str(user_id), "o": str(org_id), "s": org_slug},
        )
    url = oauth.authorization_url(
        settings, state=flow.state, code_challenge=flow.code_challenge, login_hint=user_email
    )
    return url, flow


async def abandon(
    db: Database, settings: Settings, *, session_user_id: UUID, state: str, cookie: str | None
) -> str | None:
    """Google answered with an error: use up the state (single use) and return the
    organization's slug to go back to, or None when the state is not this user's."""
    try:
        async with db.transaction() as conn:
            consumed = await consume_state(conn, settings, state, cookie, "connect_gmail")
    except StateInvalid:
        return None
    extra = consumed.extra or {}
    if extra.get("u") != str(session_user_id):
        return None
    return str(extra.get("s") or "") or None


async def _is_active_member(conn: Connection, org_id: UUID, user_id: UUID) -> bool:
    cur = await conn.execute(
        "select 1 from memberships where organization_id = %s and user_id = %s"
        " and status = 'active'",
        (org_id, user_id),
    )
    return await cur.fetchone() is not None


async def _refused(db: Database, org_id: UUID, user_id: UUID, reason: str) -> None:
    async with db.transaction() as conn:
        await set_context(conn, org_id=org_id, user_id=user_id, actor_type="user", source="ui")
        if not await _is_active_member(conn, org_id, user_id):
            return
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mail_account.connect_refused",
            target=None,
            metadata={"provider": PROVIDER, "reason": reason},
        )


async def _profile(tokens: ProviderTokenSet) -> MailboxProfile:
    async with http_client() as http:
        found = await GmailClient(http, tokens.access_token).profile()
    return MailboxProfile(
        provider_account_id=found.email_address, email_address=found.email_address
    )


async def complete(
    db: Database,
    settings: Settings,
    *,
    session_user_id: UUID,
    state: str,
    cookie: str | None,
    code: str,
) -> Outcome:
    """Finish a connection; raises StateInvalid for a bad state (nothing stored)."""
    async with db.transaction() as conn:
        consumed = await consume_state(conn, settings, state, cookie, "connect_gmail")
    extra: dict[str, Any] = consumed.extra or {}
    slug = str(extra.get("s") or "") or None
    if extra.get("u") != str(session_user_id) or not extra.get("o"):
        return Outcome(slug, "state_mismatch")
    org_id = UUID(str(extra["o"]))
    if not oauth.is_enabled(settings):
        return Outcome(slug, "gmail_not_available")
    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        return Outcome(slug, "not_configured")
    try:
        tokens = await oauth.exchange_code(settings, code, consumed.code_verifier)
    except oauth.ForbiddenGrant as refused:
        await oauth.revoke(refused.token)
        await _refused(db, org_id, session_user_id, "forbidden_scope")
        logger.warning("gmail connect refused", extra={"reason": "forbidden_scope"})
        return Outcome(slug, "gmail_forbidden_scope")
    except MailConnectError as error:
        logger.info("gmail connect failed", extra={"reason": error.code})
        return Outcome(slug, "gmail_scope_missing" if error.code == "missing_scope" else "failed")
    try:
        profile = await _profile(tokens)
    except GmailError as error:
        await oauth.revoke(tokens.refresh_token)
        logger.info("gmail profile unavailable", extra={"reason": error.code})
        return Outcome(slug, "failed")

    outcome = await _store(db, keyring, session_user_id, org_id, slug, profile, tokens)
    if outcome.code != "connected":
        await oauth.revoke(tokens.refresh_token)
    return outcome


async def _store(
    db: Database,
    keyring: Any,
    user_id: UUID,
    org_id: UUID,
    slug: str | None,
    profile: MailboxProfile,
    tokens: ProviderTokenSet,
) -> Outcome:
    async with db.transaction() as conn:
        await set_context(conn, org_id=org_id, user_id=user_id, actor_type="user", source="ui")
        if not await _is_active_member(conn, org_id, user_id):
            return Outcome(slug, "not_member")
        current = await own_account(conn, user_id)
        if current and current["provider_account_id"] != profile.provider_account_id:
            return Outcome(slug, "gmail_other_account")
        try:
            account = await accounts.connect_account(
                conn, user_id, PROVIDER, profile, tokens.granted_scopes
            )
        except accounts.MailboxConnectedElsewhere:
            return Outcome(slug, "mailbox_connected_elsewhere")
        await credentials.store_tokens(conn, keyring, user_id, account["id"], tokens)
        try:
            await links.create_link(conn, org_id, user_id, account["id"])
        except ApiError as error:
            if error.code != "already_linked":
                raise
        # A new grant starts the sync afresh: the last 30 days are read again (nothing is
        # stored twice) and any backoff or auth failure is forgotten.
        await conn.execute(
            "delete from gmail_sync_states where mail_account_id = %s and user_id = %s",
            (account["id"], user_id),
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mail_account.connected",
            target=("mail_account", account["id"]),
            metadata={"email_address": account["email_address"], "provider": PROVIDER},
        )
    return Outcome(slug, "connected", account["id"])


async def own_account(conn: Connection, user_id: UUID) -> dict[str, Any] | None:
    mine = [a for a in await accounts.list_accounts(conn, user_id) if a["provider"] == PROVIDER]
    return mine[0] if mine else None


NOT_CONNECTED: dict[str, Any] = {
    "available": False,
    "state": "not_connected",
    "account": None,
    "linked_here": False,
    "link_id": None,
    "sync_enabled": False,
    "needs_reauth": False,
    "sync": None,
}


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


async def card(conn: Connection, settings: Settings, user_id: UUID, org_id: UUID) -> dict[str, Any]:
    """The Gmail card for this user in this organization. Never a token."""
    account = await own_account(conn, user_id)
    if account is None:
        return {**NOT_CONNECTED, "available": oauth.is_enabled(settings)}
    cur = await conn.execute(
        "select id, sync_enabled from mail_account_org_links where organization_id = %s"
        " and mail_account_id = %s and deleted_at is null",
        (org_id, account["id"]),
    )
    link = await cur.fetchone()
    cur = await conn.execute(
        "select status, failure_count, retry_after, last_error, last_success_at,"
        " last_full_sync_at from gmail_sync_states where mail_account_id = %s and user_id = %s",
        (account["id"], user_id),
    )
    sync = await cur.fetchone()
    needs_reauth = account["status"] == "needs_reauth"
    state = "needs_reauth" if needs_reauth else "connected" if link else "connected_elsewhere"
    return {
        "available": oauth.is_enabled(settings),
        "state": state,
        "linked_here": link is not None,
        "link_id": str(link["id"]) if link else None,
        "sync_enabled": bool(link["sync_enabled"]) if link else False,
        # "Gmail-anslutningen har gått ut - Återanslut": the banner and the card.
        "needs_reauth": needs_reauth,
        "account": {
            "id": str(account["id"]),
            "provider": PROVIDER,
            "email_address": account["email_address"],
            "status": account["status"],
            "status_reason": account["status_reason"],
            "last_synced_at": _iso(account["last_synced_at"]),
        },
        "sync": (
            {
                "status": sync["status"],
                "failing": sync["status"] == "failed",
                "failure_count": sync["failure_count"],
                "retry_after": _iso(sync["retry_after"]),
                "last_error": sync["last_error"],
                "last_full_sync_at": _iso(sync["last_full_sync_at"]),
            }
            if sync
            else None
        ),
    }


async def link_here(
    conn: Connection, settings: Settings, user_id: UUID, org_id: UUID
) -> dict[str, Any]:
    """ "Använd i {organisation}": the user's Gmail mailbox here too, no new consent."""
    account = await own_account(conn, user_id)
    if account is None:
        raise ApiError(404, "not_found")
    try:
        await links.create_link(conn, org_id, user_id, account["id"])
    except ApiError as error:
        if error.code != "already_linked":
            raise
    else:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mail_account.linked",
            target=("mail_account", account["id"]),
            metadata={"email_address": account["email_address"], "provider": PROVIDER},
        )
    return await card(conn, settings, user_id, org_id)


async def disconnect(db: Database, settings: Settings, user_id: UUID, org_id: UUID) -> None:
    """ "Koppla från Gmail": revoke the grant at Google (best effort, while the tokens
    still exist), then the shared disconnect, which deletes them."""
    async with db.transaction() as conn:
        await set_context(conn, org_id=org_id, user_id=user_id, actor_type="user", source="ui")
        account = await own_account(conn, user_id)
        if account is None:
            raise ApiError(404, "not_found")
        token: str | None = None
        try:
            stored = await credentials.read_tokens(
                conn, keyring_from_settings(settings), user_id, account["id"]
            )
            token = stored.refresh_token
        except (ApiError, KeyringError):
            token = None
    if token is not None:
        revoked = await oauth.revoke(token)
        logger.info("gmail grant revoked", extra={"revoked": revoked})
    await disconnect_service.disconnect(db, user_id, org_id, provider=PROVIDER)


async def request_sync(conn: Connection, user_id: UUID) -> UUID:
    """ "Synka nu": the user's active Gmail mailbox, at most once a minute (429)."""
    account = await own_account(conn, user_id)
    if account is None or account["status"] != "active":
        raise ApiError(409, "mailbox_not_active")
    now = clock.now()
    cur = await conn.execute(
        "select sync_requested_at from gmail_sync_states where mail_account_id = %s"
        " and user_id = %s",
        (account["id"], user_id),
    )
    row = await cur.fetchone()
    previous = row["sync_requested_at"] if row else None
    if previous is not None and now - previous < SYNC_NOW_INTERVAL:
        raise ApiError(429, "sync_rate_limited", headers={"Retry-After": "60"})
    await conn.execute(
        "insert into gmail_sync_states (mail_account_id, user_id, sync_requested_at)"
        " values (%s, %s, %s) on conflict (mail_account_id) do update"
        " set sync_requested_at = excluded.sync_requested_at",
        (account["id"], user_id, now),
    )
    return UUID(str(account["id"]))
