"""What stops the chasing besides a reply (#89): a deal that moves on, and a contact who
asked not to be contacted.

- **Deal stage.** Subscribed to `crm.kunder.deals.on_deal_stage_changed`, in the move's
  transaction: a deal that enters one of the organization's stop stages (#86) or a won or
  lost stage cancels its open automatic follow-ups (`stage_reached`). Moving it back to
  an earlier stage reopens nothing.
- **"Kontakta inte".** `contact_marked_do_not_contact` cancels the contact's open
  automatic follow-ups (`do_not_contact`). The privacy update path calls it (#111); other
  paths that set the flag (#112: import, contact creation) call it too.

Mailbox events need no hook here: MAIL (#81, #82) records them in the organization its
mailbox is linked to and applies them with `engine.apply_outreach_event` in the same
transaction, and the due-date job (#88) applies any event left unprocessed.

The timeline renders the cancellations from `follow_ups.resolution` (crm.follow_ups
.timeline); the deal's new stage is read from its history.
"""

from typing import Any
from uuid import UUID

from crm.follow_ups import engine
from crm.follow_ups.settings import stop_stage_ids
from crm.kunder.deals import on_deal_stage_changed
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

STOPPING_CATEGORIES = frozenset({"won", "lost"})


async def stops_follow_ups(conn: Connection, org_id: UUID, stage: dict[str, Any]) -> bool:
    if stage.get("category") in STOPPING_CATEGORIES:
        return True
    return stage["id"] in await stop_stage_ids(conn, org_id)


@on_deal_stage_changed
async def on_deal_stage(
    conn: Connection,
    ctx: OrgContext,
    deal_id: UUID,
    old_stage: dict[str, Any],
    new_stage: dict[str, Any],
) -> None:
    if old_stage and old_stage.get("id") == new_stage["id"]:
        return
    if not await stops_follow_ups(conn, ctx.org.id, new_stage):
        return
    await engine.cancel_for_deal(conn, ctx.org.id, deal_id, "stage_reached", ctx.user.id)


async def contact_marked_do_not_contact(
    conn: Connection, org_id: UUID, contact_id: UUID, actor_user_id: UUID | None
) -> int:
    """Call in the transaction that sets `people.do_not_contact`; returns how many
    follow-ups were cancelled."""
    return await engine.cancel_for_contact(
        conn, org_id, contact_id, "do_not_contact", actor_user_id
    )
