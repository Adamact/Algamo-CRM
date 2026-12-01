"""A member leaves or is removed (#70, the membership hook of #26).

Only that organization's link to the member's mailbox is removed: the mailbox keeps
feeding the member's other organizations. Messages are never deleted; they stay
attributed to the former member, so the organization keeps its history with its
contacts. If the mailbox then feeds no organization at all, it is disconnected and its
tokens are deleted (`crm_mail_offboard_shred`, a definer function: the admin cannot see
another user's mailbox or credentials). Audit: `mail_account.unlinked` with reason
`member_removed` (actor: the admin) or `member_left` (actor: the member).
"""

from typing import TYPE_CHECKING, Any

from crm.audit.service import log_audit_as
from crm.core.logging import request_id_var
from crm.mail.repo import links
from crm.tenant.hooks import on_membership_deactivated
from crm.tenant.tx import Connection

if TYPE_CHECKING:  # avoids an import cycle with the context
    from crm.tenant.context import OrgContext


@on_membership_deactivated
async def stop_mail_for_departed_member(
    conn: Connection, ctx: "OrgContext", membership: dict[str, Any]
) -> None:
    member_id = membership["user_id"]
    reason = "member_left" if member_id == ctx.user.id else "member_removed"
    member_links = [
        link for link in await links.list_links(conn, ctx.org.id) if link["user_id"] == member_id
    ]
    for link in member_links:
        await links.remove_link(conn, ctx.org.id, link["link_id"], ctx.user.id)
        await log_audit_as(
            conn,
            organization_id=ctx.org.id,
            actor_user_id=ctx.user.id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mail_account.unlinked",
            target=("mail_account", link["mail_account_id"]),
            metadata={
                "email_address": link["email_address"],
                "provider": link["provider"],
                "reason": reason,
                "messages_removed": 0,
            },
        )
    if member_links:
        await conn.execute("select crm_mail_offboard_shred(%s)", (member_id,))
