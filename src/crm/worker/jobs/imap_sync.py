"""IMAP poll jobs (#126).

- `imap_sync_tick` (cron, every 10 minutes): asks `crm_imap_due_mailboxes()` for the IMAP
  mailboxes to poll (ids only, oldest poll first) and enqueues one `imap_sync_mailbox`
  per mailbox with `_job_id = imap-sync:<id>`, so arq never queues a mailbox twice.
- `imap_sync_mailbox`: one poll (crm.mail.imap.sync): the Sent folder and the inbox,
  headers only, under the mailbox's Redis lock. At most three run at once in this worker;
  within a mailbox there is one IMAP connection at a time. "Synka nu" enqueues it too.

Job arguments are ids only; logs are counts, durations and codes. Never sends (R1).
"""

import asyncio
from uuid import UUID

from arq.cron import cron

from crm.core.config import Settings
from crm.core.db import Database
from crm.mail.imap.sync import poll_mailbox
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job
from crm.worker.keys import QUEUE_NAME

TICK_LIMIT = 50
MAX_PARALLEL_MAILBOXES = 3
JOB_TIMEOUT_SECONDS = 300

_parallel = asyncio.Semaphore(MAX_PARALLEL_MAILBOXES)


def job_id_for(mail_account_id: UUID | str) -> str:
    return f"imap-sync:{mail_account_id}"


async def due_mailboxes(db: Database, limit: int | None = None) -> list[tuple[UUID, UUID]]:
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select mail_account_id, user_id from crm_imap_due_mailboxes(%s)",
            (TICK_LIMIT if limit is None else limit,),
        )
        return [(row["mail_account_id"], row["user_id"]) for row in await cur.fetchall()]


@job(max_tries=1)
@job_heartbeat("imap_sync", expected_interval_minutes=10)
async def imap_sync_tick(ctx: JobContext) -> int:
    due = await due_mailboxes(ctx["db"])
    for mail_account_id, user_id in due:
        await ctx["redis"].enqueue_job(
            "imap_sync_mailbox",
            mail_account_id=str(mail_account_id),
            user_id=str(user_id),
            _job_id=job_id_for(mail_account_id),
            _queue_name=ctx.get("queue_name", QUEUE_NAME),
        )
    return len(due)


@job(max_tries=1, timeout_seconds=JOB_TIMEOUT_SECONDS, repeatable=True)
async def imap_sync_mailbox(ctx: JobContext, *, mail_account_id: str, user_id: str) -> str:
    settings: Settings = ctx["settings"]
    async with _parallel:
        outcome = await poll_mailbox(
            ctx["db"], settings, ctx["redis"], UUID(mail_account_id), UUID(user_id)
        )
    return outcome.status


functions = [imap_sync_tick, imap_sync_mailbox]
cron_jobs = [
    cron(imap_sync_tick, name="cron:imap_sync_tick", minute=set(range(0, 60, 10)), second=40)
]
