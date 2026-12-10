"""Event-driven notifications (#96): in-process domain events, in the same transaction as
the change that raised them (a failure here rolls that change back, so this stays small).

    task_assigned          task.assigned (#94): someone else made me the assignee
    follow_ups_reassigned  follow_up.reassigned (#91), one bulk batch (#90), a handover (#31):
                           one notification per batch, with the count
    reply_received         follow_up.reply_received (#87, #89): the follow-up's owner, once
                           per reply

The actor is never notified (crm.notifications.service.notify), and neither is a member
who has turned the type off.
"""

from typing import TYPE_CHECKING
from uuid import UUID

from crm.follow_ups.events import (
    BatchReassigned,
    Reassigned,
    ReplyReceived,
    on_batch_reassigned,
    on_reassigned,
    on_reply_received,
)
from crm.kunder.events import TaskAssigned, on_task_assigned
from crm.notifications.service import NewNotification, notify
from crm.tenant.context import OrgContext
from crm.tenant.handover import HandoverSummary
from crm.tenant.hooks import on_handover_completed

if TYPE_CHECKING:
    from crm.tenant.tx import Connection

QUEUE = "/follow-ups"
TASKS = "/uppgifter"


@on_task_assigned
async def task_assigned(conn: "Connection", ctx: OrgContext, event: TaskAssigned) -> None:
    await notify(
        conn,
        event.organization_id,
        NewNotification(
            recipient_user_id=event.new_assignee_user_id,
            type="task_assigned",
            link_path=TASKS,
            entity=("task", event.task_id),
            actor_user_id=event.assigned_by_user_id,
        ),
    )


async def _reassigned(
    conn: "Connection", org_id: UUID, to_user_id: UUID, by_user_id: UUID, count: int
) -> None:
    if count == 0:
        return
    await notify(
        conn,
        org_id,
        NewNotification(
            recipient_user_id=to_user_id,
            type="follow_ups_reassigned",
            link_path=QUEUE,
            params={"count": count},
            actor_user_id=by_user_id,
        ),
    )


@on_reassigned
async def follow_up_reassigned(conn: "Connection", event: Reassigned) -> None:
    await _reassigned(conn, event.organization_id, event.to_user_id, event.by_user_id, 1)


@on_batch_reassigned
async def follow_ups_reassigned(conn: "Connection", event: BatchReassigned) -> None:
    await _reassigned(
        conn, event.organization_id, event.to_user_id, event.by_user_id, len(event.items)
    )


@on_handover_completed
async def handover_completed(conn: "Connection", ctx: OrgContext, summary: HandoverSummary) -> None:
    """A handover moves companies, people, deals, tasks and follow-ups at once: one
    notification with the number of records, and how many of them are follow-ups."""
    if summary.total == 0:
        return
    await notify(
        conn,
        ctx.org.id,
        NewNotification(
            recipient_user_id=summary.to_user_id,
            type="follow_ups_reassigned",
            link_path=QUEUE,
            params={"count": summary.counts.get("follow_up", 0), "records": summary.total},
            actor_user_id=ctx.user.id,
        ),
    )


@on_reply_received
async def reply_received(conn: "Connection", event: ReplyReceived) -> None:
    contact = event.contact_id
    await notify(
        conn,
        event.organization_id,
        NewNotification(
            recipient_user_id=event.owner_user_id,
            type="reply_received",
            link_path=f"/people/{contact}" if contact else QUEUE,
            entity=("person", contact) if contact else None,
            # One reply that closes several of the owner's follow-ups: one notification.
            dedupe_key=f"reply:{event.event_id}" if event.event_id else None,
            # A member who marks their own follow-up replied is not told about it.
            actor_user_id=event.actor_user_id,
        ),
    )
