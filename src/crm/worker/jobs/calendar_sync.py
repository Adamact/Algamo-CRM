"""Calendar sync jobs (#127).

- `calendar_sync_tick` (cron, every 15 minutes): asks `crm_calendar_due_mailboxes()` for
  the due calendars (ids only, oldest sync first) and enqueues one `calendar_sync_mailbox`
  per mailbox with `_job_id = calendar-sync:<id>`, so arq never queues a calendar twice.
- `calendar_sync_mailbox`: one run of crm.meetings.sync for one mailbox. At most two run
  at once in this worker; within a mailbox one Graph request at a time, alongside the
  mail sync's (Graph allows four concurrent requests per mailbox).

Job arguments are ids only; logs are counts, durations and codes.
"""

import asyncio
from uuid import UUID

from arq.cron import cron

from crm.core.config import Settings
from crm.core.db import Database
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.registry import get_mail_provider, register_mail_provider, registered_providers
from crm.meetings.graph import get_calendar_source
from crm.meetings.sync import sync_calendar
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job
from crm.worker.keys import QUEUE_NAME

TICK_LIMIT = 50
MAX_PARALLEL_CALENDARS = 2
JOB_TIMEOUT_SECONDS = 300

_parallel = asyncio.Semaphore(MAX_PARALLEL_CALENDARS)

if "microsoft" not in registered_providers():
    register_mail_provider("microsoft", GraphMailProvider)


def job_id_for(mail_account_id: UUID | str) -> str:
    return f"calendar-sync:{mail_account_id}"


async def due_calendars(db: Database, limit: int | None = None) -> list[tuple[UUID, UUID]]:
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select mail_account_id, user_id from crm_calendar_due_mailboxes(%s)",
            (TICK_LIMIT if limit is None else limit,),
        )
        return [(row["mail_account_id"], row["user_id"]) for row in await cur.fetchall()]


@job(max_tries=1)
@job_heartbeat("calendar_sync", expected_interval_minutes=45)
async def calendar_sync_tick(ctx: JobContext) -> int:
    due = await due_calendars(ctx["db"])
    for mail_account_id, user_id in due:
        await ctx["redis"].enqueue_job(
            "calendar_sync_mailbox",
            mail_account_id=str(mail_account_id),
            user_id=str(user_id),
            _job_id=job_id_for(mail_account_id),
            _queue_name=ctx.get("queue_name", QUEUE_NAME),
        )
    return len(due)


@job(timeout_seconds=JOB_TIMEOUT_SECONDS)
async def calendar_sync_mailbox(ctx: JobContext, *, mail_account_id: str, user_id: str) -> str:
    settings: Settings = ctx["settings"]
    async with _parallel:
        return await sync_calendar(
            ctx["db"],
            settings,
            get_mail_provider("microsoft", settings),
            get_calendar_source(),
            UUID(mail_account_id),
            UUID(user_id),
        )


functions = [calendar_sync_tick, calendar_sync_mailbox]
cron_jobs = [
    cron(
        calendar_sync_tick,
        name="cron:calendar_sync_tick",
        minute=set(range(4, 60, 15)),
        second=15,
    )
]
