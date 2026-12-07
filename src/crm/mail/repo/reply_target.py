"""The message a follow-up draft replies to (#92), looked up in the CALLER'S OWN mailbox.

Returns only a provider message id, for `createReply` in that same member's mailbox: no
content and nothing of another member's mailbox, so the share levels of #80
(`crm.mail.repo.email_viewer`) do not apply. Every query names `organization_id`.
"""

from uuid import UUID

from crm.tenant.tx import Connection


async def own_provider_message_id(
    conn: Connection,
    *,
    org_id: UUID,
    user_id: UUID,
    event_id: UUID,
    mail_account_id: UUID,
) -> str | None:
    """The provider id of the outreach event's message in `mail_account_id` of `user_id`:
    the stored message's copy there, or the CRM draft that was sent from it (its immutable
    id follows the message into Sent Items). None when the message is not in that mailbox.
    """
    cur = await conn.execute(
        "select coalesce("
        " (select s.provider_message_id from outreach_events e"
        "   join email_message_sources s on s.organization_id = e.organization_id"
        "   and s.email_message_id = e.email_message_id"
        "  where e.organization_id = %(org)s and e.id = %(event)s"
        "   and s.mail_account_id = %(account)s and s.user_id = %(user)s"
        "   and s.deleted_at is null and s.source_removed_at is null"
        "  order by s.created_at desc limit 1),"
        " (select d.provider_message_id from outreach_events e"
        "   join email_drafts d on d.organization_id = e.organization_id"
        "   and d.id = e.email_draft_id"
        "  where e.organization_id = %(org)s and e.id = %(event)s"
        "   and d.mail_account_id = %(account)s and d.user_id = %(user)s"
        "   and d.status = 'sent' and d.provider_message_id is not null)"
        ") as provider_message_id",
        {
            "org": org_id,
            "event": event_id,
            "account": mail_account_id,
            "user": user_id,
        },
    )
    row = await cur.fetchone()
    return row["provider_message_id"] if row else None
