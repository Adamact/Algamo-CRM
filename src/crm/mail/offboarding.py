"""A member leaves or is removed (#70, the membership hook of #26).

Only that organization's link to the member's mailbox is removed: the mailbox keeps
feeding the member's other organizations. Messages are never deleted; they stay
attributed to the former member, so the organization keeps its history with its
contacts. If the mailbox then feeds no organization at all, it is disconnected and its
tokens are deleted (`crm_mail_offboard_shred`, a definer function: the admin cannot see
another user's mailbox or credentials). Audit: `mail_account.unlinked` with reason
`member_removed` (actor: the admin), `member_left` (actor: the member) or
`member_access_ended` (actor: the system, when the membership's end date has passed, #32).
"""

from crm.audit.service import log_audit_as
from crm.core.logging import request_id_var
from crm.mail.repo import links
from crm.tenant.hooks import MembershipDeactivated, on_membership_deactivated
from crm.tenant.tx import Connection

_REASONS = {
    "removed": "member_removed",
    "left": "member_left",
    "access_until": "member_access_ended",
    "org_offboarding": "org_offboarding",
}


@on_membership_deactivated
async def stop_mail_for_departed_member(conn: Connection, event: MembershipDeactivated) -> None:
    member_id = event.membership["user_id"]
    org_id = event.organization_id
    reason = _REASONS[event.reason]
    member_links = [
        link for link in await links.list_links(conn, org_id) if link["user_id"] == member_id
    ]
    for link in member_links:
        await links.remove_link(conn, org_id, link["link_id"], event.actor_user_id)
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=event.actor_user_id,
            actor_type=event.actor_type,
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
