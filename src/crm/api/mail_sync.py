"""Mail sync controls (#76) for the E-post settings page.

POST  /api/o/{org_slug}/mail/account/sync      "Synka nu": the caller's own mailbox, at
                                               most once a minute (429 otherwise)
PATCH /api/o/{org_slug}/mail/links/{link_id}   "Synka e-post i {organisation}": the
                                               caller's own link here (`sync_enabled`)

The organization's backfill window ("Hämta historik för de senaste {n} dagarna") is the
`mail` settings section: /api/o/{org_slug}/settings/sections/mail (#23).
"""

import logging
from datetime import timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, ConfigDict

from crm.core import clock
from crm.core.errors import ApiError
from crm.mail import connect_service
from crm.mail.provider import WELL_KNOWN_FOLDERS
from crm.mail.repo import accounts, links
from crm.mail.sync import cursors_repo as cursors
from crm.mail.sync import settings as _mail_settings  # noqa: F401 - registers the section
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.jobs.mail_sync import job_id_for
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.mail.sync")

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])

SYNC_NOW_INTERVAL = timedelta(minutes=1)
QueueDep = Annotated[JobQueue, Depends(get_queue)]


def other_org_link_patch(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller toggles organization B's mailbox link."""
    return {"path": {"link_id": f.b.mail_link.id}, "json": {"sync_enabled": False}}


class LinkPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sync_enabled: bool


@org_endpoint(
    router,
    "POST",
    "/mail/account/sync",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="the caller's own mailbox; no record ids as input",
)
async def sync_now(ctx: OrgContextDep, queue: QueueDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        mine = [
            a
            for a in await accounts.list_accounts(conn, ctx.user.id)
            if a["provider"] == "microsoft"
        ]
        if not mine or mine[0]["status"] != "active":
            raise ApiError(409, "mailbox_not_active")
        account = mine[0]
        previous = await cursors.request_sync(conn, ctx.user.id, account["id"], WELL_KNOWN_FOLDERS)
        if previous is not None and clock.now() - previous < SYNC_NOW_INTERVAL:
            # The transaction rolls back: the earlier request time stays.
            raise ApiError(429, "sync_rate_limited", headers={"Retry-After": "60"})
    try:
        await queue.enqueue(
            "mail_sync_mailbox",
            org_id=None,
            mail_account_id=account["id"],
            user_id=ctx.user.id,
            _job_id=job_id_for(account["id"]),
        )
        queued = True
    except Exception:  # the request is recorded; the next tick picks the mailbox up
        logger.warning("could not enqueue a mail sync")
        queued = False
    return {"queued": queued}


@org_endpoint(
    router,
    "PATCH",
    "/mail/links/{link_id}",
    permission="records.read",
    kind="write",
    isolation=other_org_link_patch,
)
async def update_link(ctx: OrgContextDep, link_id: UUID, body: LinkPatch) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            "select 1 from mail_account_org_links where organization_id = %s and id = %s"
            " and user_id = %s and deleted_at is null",
            (ctx.org.id, link_id, ctx.user.id),
        )
        if await cur.fetchone() is None:
            raise ApiError(404, "not_found")
        await links.set_sync_enabled(conn, ctx.org.id, link_id, body.sync_enabled, ctx.user.id)
        return await connect_service.card(conn, ctx.user.id, ctx.org.id)
