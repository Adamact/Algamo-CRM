"""MailAccountLinksRepo (#67): which organizations receive mail from which mailbox.

Every function requires the organization; the transaction is scoped to it (RLS). A link
is created only by the mailbox's owner while they are an active member of the
organization. Admins list the links of their own organization (member, address, status,
last sync) through `crm_mail_links_in_org()`: never tokens, never another organization's
links.
"""

from typing import Any
from uuid import UUID

import psycopg

from crm.core.errors import ApiError
from crm.tenant.tx import Connection

# How much of a member's synced email the other members see (#80), least first.
SHARE_LEVELS = ("metadata", "subject", "full")
DEFAULT_SHARE_LEVEL = "subject"


async def create_link(
    conn: Connection, organization_id: UUID, user_id: UUID, mail_account_id: UUID
) -> dict[str, Any]:
    """Link the user's own mailbox to the organization; the transaction must carry both
    the organization (`app.org_id`) and the user (`app.user_id`)."""
    cur = await conn.execute(
        "select 1 from memberships where organization_id = %s and user_id = %s"
        " and status = 'active'",
        (organization_id, user_id),
    )
    if await cur.fetchone() is None:
        raise ApiError(403, "not_an_active_member")
    # RLS shows mail_accounts only to their owner: someone else's mailbox is not found.
    cur = await conn.execute(
        "select 1 from mail_accounts where id = %s and user_id = %s and deleted_at is null",
        (mail_account_id, user_id),
    )
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")
    cur = await conn.execute(
        "select settings -> 'mail' ->> 'default_email_share_level' as level"
        " from organizations where id = %s",
        (organization_id,),
    )
    row = await cur.fetchone()
    level = row["level"] if row and row["level"] in SHARE_LEVELS else DEFAULT_SHARE_LEVEL
    try:
        # A savepoint: an existing link (reconnecting, "Anslut igen") must not abort the
        # caller's transaction.
        async with conn.transaction():
            cur = await conn.execute(
                "insert into mail_account_org_links"
                " (organization_id, mail_account_id, user_id, share_level, created_by_user_id,"
                " updated_by_user_id)"
                " values (%s, %s, %s, %s, %s, %s)"
                " returning id, organization_id, mail_account_id, user_id, sync_enabled,"
                " status, backfill_status, share_level",
                (organization_id, mail_account_id, user_id, level, user_id, user_id),
            )
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "already_linked") from None
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning
    return row


async def list_links(conn: Connection, organization_id: UUID) -> list[dict[str, Any]]:
    """The organization's links with mailbox address, status and last sync (no tokens)."""
    cur = await conn.execute(
        "select * from crm_mail_links_in_org() where %s = crm_current_org_id()",
        (organization_id,),
    )
    return await cur.fetchall()


async def set_sync_enabled(
    conn: Connection, organization_id: UUID, link_id: UUID, enabled: bool, by_user_id: UUID
) -> None:
    cur = await conn.execute(
        "update mail_account_org_links set sync_enabled = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s and deleted_at is null",
        (enabled, by_user_id, organization_id, link_id),
    )
    if cur.rowcount == 0:
        raise ApiError(404, "not_found")


async def remove_link(
    conn: Connection, organization_id: UUID, link_id: UUID, by_user_id: UUID | None
) -> None:
    """Soft-remove: the organization stops receiving mail from the mailbox (R4).
    `by_user_id` is None when the system does it (a membership's end date, #32)."""
    cur = await conn.execute(
        "update mail_account_org_links set status = 'removed', deleted_at = now(),"
        " updated_by_user_id = %s"
        " where organization_id = %s and id = %s and deleted_at is null",
        (by_user_id, organization_id, link_id),
    )
    if cur.rowcount == 0:
        raise ApiError(404, "not_found")


async def set_share_level(
    conn: Connection, organization_id: UUID, user_id: UUID, share_level: str
) -> None:
    """The member's own link in this organization: "Vem i {organisation} ser dina
    e-postmeddelanden?" (#80). Only the mailbox's owner changes it; history records it."""
    if share_level not in SHARE_LEVELS:
        raise ApiError(422, "invalid_field", details={"field": "share_level"})
    cur = await conn.execute(
        "update mail_account_org_links set share_level = %s, updated_by_user_id = %s"
        " where organization_id = %s and user_id = %s and deleted_at is null",
        (share_level, user_id, organization_id, user_id),
    )
    if cur.rowcount == 0:
        raise ApiError(404, "not_found")


async def member_has_mail_here(conn: Connection, org_id: UUID, user_id: UUID) -> bool:
    """Whether the member's mailbox is linked in this organization or their synced mail is
    stored here. Used to refuse an org admin's password reset link for them (an admin
    signed in as the member would read it all); returns no mail. `crm_mail_links_in_org`
    reads the links for a caller who is not the mailbox owner."""
    cur = await conn.execute(
        "select exists (select 1 from crm_mail_links_in_org() where user_id = %s)"
        " or exists (select 1 from email_message_sources where organization_id = %s"
        " and user_id = %s) as has_mail",
        (user_id, org_id, user_id),
    )
    row = await cur.fetchone()
    return bool(row and row["has_mail"])
