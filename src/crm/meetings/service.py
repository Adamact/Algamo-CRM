"""The member's own calendar settings in one organization (#127).

- **Dela med organisationen**: `subject` (time, participants and subject, the default)
  or `time_only` (the subject is never stored; stored subjects of this member's meetings
  here are cleared at once). Back to `subject`, the next run reads the window again.
- **Koppla från kalender**: the calendar stops feeding this organization. "Behåll mötena
  på kundkorten" (default) keeps the synced meetings; "Ta bort mina synkade möten"
  soft-deletes them. Audit `calendar.disconnected` with the choice.

Removing a member from an organization removes their link (#70): the calendar stops
there and the meetings stay.
"""

from typing import Literal

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

Share = Literal["subject", "time_only"]
SHARES: tuple[str, ...] = ("subject", "time_only")


async def _own_link(conn: Connection, ctx: OrgContext) -> dict:
    cur = await conn.execute(
        "select l.id, l.mail_account_id, l.calendar_enabled, l.calendar_share"
        " from mail_account_org_links l"
        " where l.organization_id = %s and l.user_id = %s and l.deleted_at is null"
        " order by l.created_at desc limit 1 for update",
        (ctx.org.id, ctx.user.id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def set_share(conn: Connection, ctx: OrgContext, share: str) -> None:
    if share not in SHARES:
        raise ApiError(422, "invalid_field", details={"field": "share", "reason": "invalid"})
    link = await _own_link(conn, ctx)
    if link["calendar_share"] == share:
        return
    await conn.execute(
        "update mail_account_org_links set calendar_share = %s"
        " where organization_id = %s and id = %s",
        (share, ctx.org.id, link["id"]),
    )
    if share == "time_only":
        await conn.execute(
            "update calendar_events set subject = null where organization_id = %s"
            " and mail_account_id = %s and subject is not null",
            (ctx.org.id, link["mail_account_id"]),
        )
    else:
        # Subjects come back with a fresh read of the window.
        await conn.execute(
            "delete from calendar_sync_states where mail_account_id = %s and user_id = %s",
            (link["mail_account_id"], ctx.user.id),
        )
    await log_audit(
        conn,
        ctx,
        "calendar.share_changed",
        target=("mail_account", link["mail_account_id"]),
        metadata={"share": share},
    )


async def disconnect(conn: Connection, ctx: OrgContext, *, keep_meetings: bool) -> int:
    """Returns how many meetings were removed (0 when they are kept)."""
    link = await _own_link(conn, ctx)
    if not link["calendar_enabled"]:
        raise ApiError(409, "calendar_not_connected")
    await conn.execute(
        "update mail_account_org_links set calendar_enabled = false"
        " where organization_id = %s and id = %s",
        (ctx.org.id, link["id"]),
    )
    removed = 0
    if not keep_meetings:
        cur = await conn.execute(
            "update calendar_events set deleted_at = now(), deleted_by_user_id = %s"
            " where organization_id = %s and mail_account_id = %s and deleted_at is null"
            " returning id",
            (ctx.user.id, ctx.org.id, link["mail_account_id"]),
        )
        removed = len(await cur.fetchall())
    await log_audit(
        conn,
        ctx,
        "calendar.disconnected",
        target=("mail_account", link["mail_account_id"]),
        metadata={"keep_meetings": keep_meetings, "removed": removed},
    )
    return removed
