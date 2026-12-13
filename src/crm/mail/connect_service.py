"""Connecting a mailbox (#69): the flow behind "Anslut Outlook".

1. `start` (from an organization's E-post page) creates a single-use state bound to the
   user, the organization and (for a confirmed replacement) the replace flag, and returns
   Microsoft's authorization URL with exactly the allowed scopes and PKCE S256.
2. `complete` (the callback) consumes the state, checks it belongs to the session's user
   and that they are still an active member of the organization, exchanges the code
   (send scopes and accounts without a mailbox are refused by the provider), and stores
   in one transaction: the account, the encrypted tokens and the link to that
   organization only, plus the audit row `mail_account.connected`.

"Anslut kalender" (#127) is the same flow with `calendar=True`: the authorization URL
adds the read-only calendar scope (incremental consent), and when Microsoft granted it the
calendar is turned on for this organization (audit `calendar.connected`). Without the
grant the outcome is `calendar_scope_missing`.

A mailbox already connected in another of the user's organizations is linked here with
`link_existing` (no new OAuth round trip, audit `mail_account.linked`). Nothing from a
mailbox reaches an organization without that explicit step.
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.auth.oauth_state import StartedFlow, StateInvalid, consume_state, start_flow
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.mail.graph.provider import MailConnectError
from crm.mail.provider import MailProvider
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_CALENDAR_SCOPES, has_calendar_scope
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.tx import Connection, set_context

CALLBACK_PATH = "/api/mail/microsoft/callback"
# The flow cookie must reach the callback (the sign-in flow uses /api/auth/microsoft).
COOKIE_PATH = "/api/mail/microsoft"


def callback_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


def settings_path(slug: str) -> str:
    return f"/o/{slug}/settings/email"


@dataclass(frozen=True)
class Outcome:
    """Where the callback sends the browser: the organization's E-post page with a code
    (`connected` or an error code), never an address or token in the URL."""

    slug: str | None
    code: str


async def start(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    *,
    user_id: UUID,
    user_email: str,
    org_id: UUID,
    org_slug: str,
    replace: bool,
    calendar: bool = False,
) -> tuple[str, StartedFlow]:
    async with db.transaction() as conn:
        flow = await start_flow(
            conn,
            settings,
            "connect_mailbox",
            settings_path(org_slug),
            extra={
                "u": str(user_id),
                "o": str(org_id),
                "s": org_slug,
                "replace": "1" if replace else "",
                "cal": "1" if calendar else "",
            },
        )
    url = provider.build_authorization_url(
        flow.state,
        flow.code_challenge,
        callback_uri(settings),
        login_hint=user_email,
        scopes=MICROSOFT_CALENDAR_SCOPES if calendar else None,
    )
    return url, flow


async def abandon(
    db: Database,
    settings: Settings,
    *,
    session_user_id: UUID,
    state: str,
    cookie_nonce: str | None,
) -> tuple[str | None, UUID | None]:
    """Microsoft answered with an error: use up the state (single use) and return the
    organization (slug, id) to go back to, or (None, None) when the state is not this
    user's."""
    try:
        async with db.transaction() as conn:
            consumed = await consume_state(conn, settings, state, cookie_nonce, "connect_mailbox")
    except StateInvalid:
        return None, None
    extra = consumed.extra or {}
    if extra.get("u") != str(session_user_id):
        return None, None
    slug = str(extra.get("s") or "") or None
    try:
        org_id = UUID(str(extra.get("o")))
    except ValueError:
        org_id = None
    return slug, org_id


async def await_consent(db: Database, *, user_id: UUID, org_id: UUID | None, reason: str) -> None:
    """Microsoft refused for lack of admin consent (#71): a mailbox that was already
    waiting for the user (`needs_reauth` or `consent_required`) is marked
    `consent_required` with the reason. A working mailbox is left alone, and so is a
    personal account, which has no administrator."""
    from crm.mail.admin_consent import CONSUMER_TENANT_ID

    async with db.transaction() as conn:
        await set_context(conn, org_id=org_id, user_id=user_id, actor_type="user", source="ui")
        for account in await accounts.list_accounts(conn, user_id):
            if account["provider"] != "microsoft":
                continue
            if account["status"] not in ("needs_reauth", "consent_required"):
                continue
            if account["provider_tenant_id"] == CONSUMER_TENANT_ID:
                continue
            await accounts.set_status(conn, user_id, account["id"], "consent_required", reason)


async def _is_active_member(conn: Connection, org_id: UUID, user_id: UUID) -> bool:
    cur = await conn.execute(
        "select 1 from memberships where organization_id = %s and user_id = %s"
        " and status = 'active'",
        (org_id, user_id),
    )
    return await cur.fetchone() is not None


async def _ensure_link(conn: Connection, org_id: UUID, user_id: UUID, account_id: UUID) -> bool:
    """Create the organization's link unless it exists; True when it was created."""
    try:
        await links.create_link(conn, org_id, user_id, account_id)
    except ApiError as error:
        if error.code == "already_linked":
            return False
        raise
    return True


async def complete(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    *,
    session_user_id: UUID,
    state: str,
    cookie_nonce: str | None,
    code: str,
) -> Outcome:
    """Finish a connection; raises StateInvalid for a bad state (nothing stored)."""
    async with db.transaction() as conn:
        consumed = await consume_state(conn, settings, state, cookie_nonce, "connect_mailbox")
    extra: dict[str, Any] = consumed.extra or {}
    slug = str(extra.get("s") or "") or None
    if extra.get("u") != str(session_user_id) or not extra.get("o"):
        return Outcome(slug, "state_mismatch")
    org_id = UUID(str(extra["o"]))
    replace = extra.get("replace") == "1"
    calendar = extra.get("cal") == "1"

    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        return Outcome(slug, "not_configured")
    try:
        tokens, profile = await provider.exchange_code(
            code, consumed.code_verifier, callback_uri(settings)
        )
    except MailConnectError as error:
        return Outcome(slug, error.code)

    async with db.transaction() as conn:
        await set_context(
            conn, org_id=org_id, user_id=session_user_id, actor_type="user", source="ui"
        )
        if not await _is_active_member(conn, org_id, session_user_id):
            return Outcome(slug, "not_member")
        current = next(
            (
                a
                for a in await accounts.list_accounts(conn, session_user_id)
                if a["provider"] == "microsoft"
            ),
            None,
        )
        if current and current["provider_account_id"] != profile.provider_account_id:
            if not replace:
                return Outcome(slug, "replace_required")
            await _retire(conn, session_user_id, current["id"])
        try:
            account = await accounts.connect_account(
                conn, session_user_id, "microsoft", profile, tokens.granted_scopes
            )
        except accounts.MailboxConnectedElsewhere:
            return Outcome(slug, "mailbox_connected_elsewhere")
        await credentials.store_tokens(conn, keyring, session_user_id, account["id"], tokens)
        await _ensure_link(conn, org_id, session_user_id, account["id"])
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=session_user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mail_account.connected",
            target=("mail_account", account["id"]),
            metadata={"email_address": account["email_address"], "provider": "microsoft"},
        )
        if calendar:
            if not has_calendar_scope(tokens.granted_scopes):
                return Outcome(slug, "calendar_scope_missing")
            await calendar_on(conn, org_id, session_user_id, account["id"])
            return Outcome(slug, "calendar_connected")
    return Outcome(slug, "connected")


async def calendar_on(conn: Connection, org_id: UUID, user_id: UUID, account_id: UUID) -> None:
    """Turn the calendar on for this organization's link (and start its sync afresh)."""
    cur = await conn.execute(
        "update mail_account_org_links set calendar_enabled = true"
        " where organization_id = %s and mail_account_id = %s and user_id = %s"
        " and deleted_at is null and not calendar_enabled returning id",
        (org_id, account_id, user_id),
    )
    if await cur.fetchone() is None:
        return
    await conn.execute(
        "delete from calendar_sync_states where mail_account_id = %s and user_id = %s",
        (account_id, user_id),
    )
    await log_audit_as(
        conn,
        organization_id=org_id,
        actor_user_id=user_id,
        actor_type="user",
        request_id=request_id_var.get(),
        action="calendar.connected",
        target=("mail_account", account_id),
        metadata={"provider": "microsoft"},
    )


async def _retire(conn: Connection, user_id: UUID, account_id: UUID) -> None:
    """A confirmed replacement ("Ersätt anslutningen till …"): the old mailbox is
    disconnected and its tokens are shredded (full disconnect handling is #70)."""
    await accounts.set_status(conn, user_id, account_id, "disconnected", "replaced")
    await conn.execute(
        "update mail_accounts set deleted_at = now() where id = %s and user_id = %s",
        (account_id, user_id),
    )
    await credentials.delete_tokens(conn, user_id, account_id)


NOT_CONNECTED: dict[str, Any] = {
    "state": "not_connected",
    "account": None,
    "linked_here": False,
    "link_id": None,
    "needs_reauth": False,
    "sync_enabled": False,
    "share_level": None,
    "sync_failing": False,
    "calendar": None,
}


async def card(conn: Connection, user_id: UUID, org_id: UUID) -> dict[str, Any]:
    """The E-post card for this user in this organization. Never token fields."""
    mine = [a for a in await accounts.list_accounts(conn, user_id) if a["provider"] == "microsoft"]
    if not mine:
        return NOT_CONNECTED
    account = mine[0]
    cur = await conn.execute(
        "select id, sync_enabled, share_level, calendar_enabled, calendar_share"
        " from mail_account_org_links where organization_id = %s"
        " and mail_account_id = %s and deleted_at is null",
        (org_id, account["id"]),
    )
    link = await cur.fetchone()
    linked = link is not None
    if account["status"] in ("needs_reauth", "consent_required", "disconnected"):
        state = account["status"]
    else:
        state = "connected" if linked else "connected_elsewhere"
    return {
        "state": state,
        "linked_here": linked,
        "link_id": str(link["id"]) if link else None,
        # "Synka e-post i {organisation}" (#76).
        "sync_enabled": bool(link["sync_enabled"]) if link else False,
        # "Vem i {organisation} ser dina e-postmeddelanden?" (#80).
        "share_level": link["share_level"] if link else None,
        "sync_failing": account["status_reason"] == "sync_failing",
        # "Kalender" (#127): consent, on in this organization, what it shares, sync state.
        "calendar": await _calendar_card(conn, user_id, account, link),
        # The banner and the compose dialog (#75) show "Din Outlook-anslutning behöver
        # förnyas …" for this; only the owner ever gets their own card.
        "needs_reauth": account["status"] in ("needs_reauth", "consent_required"),
        "account": {
            "id": str(account["id"]),
            "provider": account["provider"],
            "email_address": account["email_address"],
            "status": account["status"],
            "status_reason": account["status_reason"],
            "last_synced_at": (
                account["last_synced_at"].isoformat() if account["last_synced_at"] else None
            ),
        },
    }


async def _calendar_card(
    conn: Connection, user_id: UUID, account: dict[str, Any], link: dict[str, Any] | None
) -> dict[str, Any]:
    cur = await conn.execute(
        "select status, last_synced_at from calendar_sync_states"
        " where mail_account_id = %s and user_id = %s",
        (account["id"], user_id),
    )
    sync = await cur.fetchone()
    return {
        "consented": has_calendar_scope(account["granted_scopes"] or []),
        "enabled": bool(link["calendar_enabled"]) if link else False,
        "share": link["calendar_share"] if link else "subject",
        "status": sync["status"] if sync else None,
        "last_synced_at": (
            sync["last_synced_at"].isoformat() if sync and sync["last_synced_at"] else None
        ),
    }


async def link_existing(conn: Connection, user_id: UUID, org_id: UUID) -> None:
    """ "Använd i {organisation}": link the user's mailbox here without a new consent."""
    mine = [a for a in await accounts.list_accounts(conn, user_id) if a["provider"] == "microsoft"]
    if not mine:
        raise ApiError(404, "not_found")
    account = mine[0]
    if await _ensure_link(conn, org_id, user_id, account["id"]):
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mail_account.linked",
            target=("mail_account", account["id"]),
            metadata={"email_address": account["email_address"], "provider": "microsoft"},
        )
