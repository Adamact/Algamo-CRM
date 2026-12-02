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
    try:
        cur = await conn.execute(
            "insert into mail_account_org_links"
            " (organization_id, mail_account_id, user_id, created_by_user_id, updated_by_user_id)"
            " values (%s, %s, %s, %s, %s)"
            " returning id, organization_id, mail_account_id, user_id, sync_enabled, status,"
            " backfill_status",
            (organization_id, mail_account_id, user_id, user_id, user_id),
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
