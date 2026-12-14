"""The user's IMAP mailbox (#126) in the shared mailbox model (#67): `mail_accounts` with
`provider = 'imap'`, host, port and user name in plain columns, the password encrypted in
`mail_account_credentials` (crm.mail.repo.credentials). Every function takes the current
user's id and runs in a transaction whose `app.user_id` is that user (RLS)."""

from typing import Any
from uuid import UUID

import psycopg

from crm.core.text import normalize_email
from crm.mail.repo.accounts import MailboxConnectedElsewhere
from crm.tenant.tx import Connection

COLUMNS = (
    "id, user_id, provider, email_address, display_name, provider_account_id, status,"
    " status_reason, auth_failed_at, last_synced_at, imap_host, imap_port, imap_username,"
    " imap_drafts_folder, imap_sent_folder, provider_metadata, created_at"
)


def account_key(host: str, port: int, username: str) -> str:
    """`provider_account_id`: one CRM user per IMAP login, like one per Outlook mailbox."""
    return f"{username.strip().lower()}@{host.strip().lower()}:{port}"


async def get_account(conn: Connection, user_id: UUID) -> dict[str, Any] | None:
    """The user's IMAP mailbox (connected or waiting for a new password), if any."""
    cur = await conn.execute(
        f"select {COLUMNS} from mail_accounts"  # noqa: S608 - fixed column list
        " where user_id = %s and provider = 'imap' and deleted_at is null"
        " order by created_at limit 1",
        (user_id,),
    )
    return await cur.fetchone()


async def get_by_id(conn: Connection, user_id: UUID, account_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"select {COLUMNS} from mail_accounts"  # noqa: S608 - fixed column list
        " where id = %s and user_id = %s and provider = 'imap' and deleted_at is null",
        (account_id, user_id),
    )
    return await cur.fetchone()


_RETURNING = " returning " + COLUMNS
_UPDATE = (  # noqa: S608 - fixed column list
    "update mail_accounts set email_address = %s, provider_account_id = %s,"
    " imap_host = %s, imap_port = %s, imap_username = %s,"
    " imap_drafts_folder = %s, imap_sent_folder = %s, status = 'active',"
    " status_reason = null, auth_failed_at = null"
    " where id = %s and user_id = %s"
) + _RETURNING
_INSERT = (  # noqa: S608 - fixed column list
    "insert into mail_accounts (user_id, provider, email_address,"
    " provider_account_id, imap_host, imap_port, imap_username,"
    " imap_drafts_folder, imap_sent_folder)"
    " values (%s, 'imap', %s, %s, %s, %s, %s, %s, %s)"
) + _RETURNING


async def save_account(
    conn: Connection,
    user_id: UUID,
    *,
    email_address: str,
    host: str,
    port: int,
    username: str,
    drafts_folder: str,
    sent_folder: str | None,
) -> tuple[dict[str, Any], bool]:
    """Create the user's IMAP mailbox or update the existing one (a reconnect). Returns
    (row, created). Another CRM user's mailbox with the same login: 409."""
    key = account_key(host, port, username)
    address = normalize_email(email_address)
    existing = await get_account(conn, user_id)
    try:
        # A savepoint: the unique index on (provider, provider_account_id) is the check.
        async with conn.transaction():
            if existing is not None:
                cur = await conn.execute(
                    _UPDATE,
                    (
                        address,
                        key,
                        host,
                        port,
                        username,
                        drafts_folder,
                        sent_folder,
                        existing["id"],
                        user_id,
                    ),
                )
            else:
                cur = await conn.execute(
                    _INSERT,
                    (user_id, address, key, host, port, username, drafts_folder, sent_folder),
                )
    except psycopg.errors.UniqueViolation:
        raise MailboxConnectedElsewhere() from None
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert/update ... returning
    return row, existing is None


async def reset_sync_states(conn: Connection, user_id: UUID, account_id: UUID) -> None:
    """New folders or a new login: the poll starts the folders afresh."""
    await conn.execute(
        "delete from imap_sync_states where mail_account_id = %s and user_id = %s",
        (account_id, user_id),
    )


async def sync_states(conn: Connection, user_id: UUID, account_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from imap_sync_states where mail_account_id = %s and user_id = %s"
        " order by folder",
        (account_id, user_id),
    )
    return await cur.fetchall()
