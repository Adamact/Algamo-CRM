"""Stopping the use of a mailbox (#70): in one organization, or completely.

- **Sluta använda i {organisation}** (`unlink`): that organization's link is soft-removed
  and it stops receiving mail from the mailbox. The mailbox stays connected for the user's
  other organizations; the tokens are untouched.
- **Koppla från Outlook** / **Koppla från IMAP** (`disconnect`, #126) / **Koppla från
  Gmail** (#125, after crm.mail.google.service revoked the grant at Google): the mailbox
  becomes `disconnected` (the status change is recorded in every organization it fed),
  every link is removed with an audit entry in that organization, the account is
  soft-deleted and the credentials row is hard-deleted (crypto-shredding): the tokens,
  or an IMAP mailbox's password. Messages already synced stay, as the visibility
  settings say; removing them (the optional checkbox) needs the message tables of #77.

Only the mailbox's owner can do either: another user's link or mailbox is not found (404).
"""

import logging
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.mail import subscriptions
from crm.mail.connect_service import NOT_CONNECTED
from crm.mail.provider import MailProvider
from crm.mail.repo import accounts, credentials, links
from crm.mail.repo.accounts import mail_sync_tx
from crm.tenant.tx import Connection, set_context

logger = logging.getLogger("crm.mail.disconnect")


def _metadata(account: dict[str, Any], reason: str, messages_removed: int = 0) -> dict[str, Any]:
    return {
        "email_address": account["email_address"],
        "provider": account["provider"],
        "reason": reason,
        "messages_removed": messages_removed,
    }


async def _account(conn: Connection, user_id: UUID, provider: str) -> dict[str, Any]:
    mine = [a for a in await accounts.list_accounts(conn, user_id) if a["provider"] == provider]
    if not mine:
        raise ApiError(404, "not_found")
    return mine[0]


async def unlink(conn: Connection, user_id: UUID, org_id: UUID, link_id: UUID) -> None:
    """The owner's own link in this organization (org and user in the transaction)."""
    cur = await conn.execute(
        "select mail_account_id from mail_account_org_links"
        " where organization_id = %s and id = %s and user_id = %s and deleted_at is null",
        (org_id, link_id, user_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    account = await accounts.get_account(conn, user_id, row["mail_account_id"])
    await links.remove_link(conn, org_id, link_id, user_id)
    await log_audit_as(
        conn,
        organization_id=org_id,
        actor_user_id=user_id,
        actor_type="user",
        request_id=request_id_var.get(),
        action="mail_account.unlinked",
        target=("mail_account", account["id"]),
        metadata=_metadata(account, "user"),
    )


async def remove_subscriptions(
    db: Database, settings: Settings, provider: MailProvider, user_id: UUID
) -> int:
    """Before `disconnect`: delete the mailbox's Graph subscriptions (#84) while its
    credentials still exist. Best effort; a failure never stops the disconnect."""
    try:
        async with mail_sync_tx(db, user_id) as conn:
            mine = [
                a
                for a in await accounts.list_accounts(conn, user_id)
                if a["provider"] == "microsoft"
            ]
        removed = 0
        for account in mine:
            removed += await subscriptions.remove_for_mailbox(
                db, settings, provider, account["id"], user_id
            )
        return removed
    except Exception:
        logger.warning("could not remove mail subscriptions", exc_info=True)
        return 0


async def disconnect(
    db: Database, user_id: UUID, org_id: UUID, provider: str = "microsoft"
) -> dict[str, Any]:
    """Everything in one transaction: a failure leaves the mailbox as it was. `provider`
    `imap` (#126): "Koppla från IMAP", which also forgets where the poll stood; `google`
    (#125): "Koppla från Gmail", which forgets where the Gmail sync stood."""
    request_id = request_id_var.get()
    async with db.transaction() as conn:
        await set_context(
            conn,
            org_id=org_id,
            user_id=user_id,
            actor_type="user",
            source="ui",
            request_id=request_id,
        )
        account = await _account(conn, user_id, provider)
        cur = await conn.execute("select crm_mail_link_orgs(%s) as org_id", (account["id"],))
        linked_orgs = [row["org_id"] for row in await cur.fetchall()]
        # Before the links go: the trigger records the change in every linked organization.
        await accounts.set_status(conn, user_id, account["id"], "disconnected", "user")
        for linked_org in linked_orgs:
            await set_context(
                conn,
                org_id=linked_org,
                user_id=user_id,
                actor_type="user",
                source="ui",
                request_id=request_id,
            )
            cur = await conn.execute(
                "select id from mail_account_org_links where organization_id = %s"
                " and mail_account_id = %s and deleted_at is null",
                (linked_org, account["id"]),
            )
            for link in await cur.fetchall():
                await links.remove_link(conn, linked_org, link["id"], user_id)
        for audit_org in linked_orgs or [org_id]:
            await set_context(
                conn,
                org_id=audit_org,
                user_id=user_id,
                actor_type="user",
                source="ui",
                request_id=request_id,
            )
            await log_audit_as(
                conn,
                organization_id=audit_org,
                actor_user_id=user_id,
                actor_type="user",
                request_id=request_id,
                action="mail_account.disconnected",
                target=("mail_account", account["id"]),
                metadata=_metadata(account, "user"),
            )
        await conn.execute(
            "update mail_accounts set deleted_at = now() where id = %s and user_id = %s",
            (account["id"], user_id),
        )
        await credentials.delete_tokens(conn, user_id, account["id"])
        if provider == "imap":
            await conn.execute(
                "delete from imap_sync_states where mail_account_id = %s and user_id = %s",
                (account["id"], user_id),
            )
        if provider == "google":
            await conn.execute(
                "delete from gmail_sync_states where mail_account_id = %s and user_id = %s",
                (account["id"], user_id),
            )
    return dict(NOT_CONNECTED)
