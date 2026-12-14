"""MailAccountsRepo (#67): the current user's connected mailboxes.

Every function takes the current user's id and runs in a transaction whose `app.user_id`
is that user (RLS on mail_accounts shows nothing else); no function lists other users'
mailboxes. The sync job's changes run in `mail_sync_tx`, so history shows the system
actor with source "email-sync" ("E-postsynk").
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal
from uuid import UUID

import psycopg

from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.text import normalize_email
from crm.mail.guards import assert_no_send_scope
from crm.mail.provider import MailboxProfile, ProviderId
from crm.tenant.tx import Connection, Source, set_context

AccountStatus = Literal["active", "needs_reauth", "consent_required", "disconnected"]

_COLUMNS = (
    "id, user_id, provider, email_address, display_name, provider_account_id,"
    " provider_tenant_id, granted_scopes, status, status_reason, auth_failed_at,"
    " last_synced_at, sync_locked_until, created_at, updated_at"
)


class MailboxConnectedElsewhere(ApiError):
    """Another CRM user already connected this mailbox. The UI shows "Den här brevlådan är
    redan ansluten av en annan användare." (R5: the API returns the code)."""

    def __init__(self) -> None:
        super().__init__(409, "mailbox_connected_elsewhere")


@asynccontextmanager
async def mail_sync_tx(
    db: Database, user_id: UUID, source: Source = "email-sync"
) -> AsyncIterator[Connection]:
    """A background mail job's transaction for one user's mailboxes (system actor);
    the IMAP poll (#126) passes `imap_sync` ("IMAP-synk"), the Gmail sync (#125)
    `gmail_sync` ("Gmail-synk")."""
    async with db.transaction() as conn:
        await set_context(conn, org_id=None, user_id=user_id, actor_type="system", source=source)
        yield conn


async def connect_account(
    conn: Connection,
    user_id: UUID,
    provider: ProviderId,
    profile: MailboxProfile,
    granted_scopes: tuple[str, ...] | list[str],
) -> dict[str, Any]:
    """Create the user's mailbox, or reconnect it (same user, same provider account).
    Refuses send-capable scopes (R1) and a mailbox another user connected."""
    assert_no_send_scope(list(granted_scopes))
    address = normalize_email(profile.email_address)
    cur = await conn.execute(
        f"select {_COLUMNS} from mail_accounts"  # noqa: S608 - fixed column list
        " where user_id = %s and provider = %s and provider_account_id = %s"
        " and deleted_at is null",
        (user_id, provider, profile.provider_account_id),
    )
    existing = await cur.fetchone()
    if existing:
        cur = await conn.execute(
            f"update mail_accounts set email_address = %s, display_name = %s,"  # noqa: S608
            " provider_tenant_id = %s, granted_scopes = %s, status = 'active',"
            " status_reason = null, auth_failed_at = null"
            f" where id = %s and user_id = %s returning {_COLUMNS}",
            (
                address,
                profile.display_name,
                profile.provider_tenant_id,
                list(granted_scopes),
                existing["id"],
                user_id,
            ),
        )
        row = await cur.fetchone()
        assert row is not None  # noqa: S101 - the row was just selected
        return row
    try:
        cur = await conn.execute(
            "insert into mail_accounts (user_id, provider, email_address, display_name,"  # noqa: S608 - fixed column list
            " provider_account_id, provider_tenant_id, granted_scopes)"
            f" values (%s, %s, %s, %s, %s, %s, %s) returning {_COLUMNS}",
            (
                user_id,
                provider,
                address,
                profile.display_name,
                profile.provider_account_id,
                profile.provider_tenant_id,
                list(granted_scopes),
            ),
        )
    except psycopg.errors.UniqueViolation:
        raise MailboxConnectedElsewhere() from None
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning
    return row


async def list_accounts(conn: Connection, user_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"select {_COLUMNS} from mail_accounts"  # noqa: S608 - fixed column list
        " where user_id = %s and deleted_at is null order by created_at",
        (user_id,),
    )
    return await cur.fetchall()


async def get_account(conn: Connection, user_id: UUID, account_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        f"select {_COLUMNS} from mail_accounts"  # noqa: S608 - fixed column list
        " where id = %s and user_id = %s and deleted_at is null",
        (account_id, user_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def set_status(
    conn: Connection,
    user_id: UUID,
    account_id: UUID,
    status: AccountStatus,
    reason: str | None = None,
) -> None:
    """Change a mailbox's status; the trigger writes the change into the history of
    every organization the mailbox is linked to."""
    cur = await conn.execute(
        "update mail_accounts set status = %s, status_reason = %s,"
        " auth_failed_at = case when %s in ('needs_reauth', 'consent_required') then now()"
        " else auth_failed_at end"
        " where id = %s and user_id = %s and deleted_at is null",
        (status, reason, status, account_id, user_id),
    )
    if cur.rowcount == 0:
        raise ApiError(404, "not_found")


async def set_granted_scopes(
    conn: Connection, user_id: UUID, account_id: UUID, granted_scopes: tuple[str, ...] | list[str]
) -> None:
    """The scopes Microsoft granted with the latest token (#70); never a send scope (R1)."""
    assert_no_send_scope(list(granted_scopes))
    await conn.execute(
        "update mail_accounts set granted_scopes = %s"
        " where id = %s and user_id = %s and deleted_at is null",
        (list(granted_scopes), account_id, user_id),
    )
