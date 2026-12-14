"""Gmail metadata sync jobs (#125).

- `gmail_sync_tick` (cron, every 5 minutes): asks `crm_gmail_due_mailboxes()` for the
  Gmail mailboxes to sync (ids only, oldest sync first; not leased, not backing off) and
  enqueues one `gmail_sync_mailbox` per mailbox with `_job_id = gmail-sync:<id>`, so arq
  never queues a mailbox twice.
- `gmail_sync_mailbox`: one sync (crm.mail.google.sync): history since the last run, or
  the last 30 days of SENT and INBOX on the first run and after history expired. Headers
  only. At most three run at once in this worker. "Synka nu" enqueues it too.

Nothing runs while `GMAIL_SYNC_ENABLED` is off. Job arguments are ids only; logs are
counts, durations and codes. Never sends (R1).
"""

import asyncio
from uuid import UUID

from arq.cron import cron

from crm.core.config import Settings
from crm.core.db import Database
from crm.mail.google.oauth import is_enabled
from crm.mail.google.sync import sync_mailbox
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job
from crm.worker.keys import QUEUE_NAME

TICK_LIMIT = 50
MAX_PARALLEL_MAILBOXES = 3
JOB_TIMEOUT_SECONDS = 300

_parallel = asyncio.Semaphore(MAX_PARALLEL_MAILBOXES)


def job_id_for(mail_account_id: UUID | str) -> str:
    return f"gmail-sync:{mail_account_id}"


async def due_mailboxes(db: Database, limit: int | None = None) -> list[tuple[UUID, UUID]]:
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select mail_account_id, user_id from crm_gmail_due_mailboxes(%s)",
            (TICK_LIMIT if limit is None else limit,),
        )
        return [(row["mail_account_id"], row["user_id"]) for row in await cur.fetchall()]


@job(max_tries=1)
@job_heartbeat("gmail_sync", expected_interval_minutes=5)
async def gmail_sync_tick(ctx: JobContext) -> int:
    if not is_enabled(ctx["settings"]):
        return 0
    due = await due_mailboxes(ctx["db"])
    for mail_account_id, user_id in due:
        await ctx["redis"].enqueue_job(
            "gmail_sync_mailbox",
            mail_account_id=str(mail_account_id),
            user_id=str(user_id),
            _job_id=job_id_for(mail_account_id),
            _queue_name=ctx.get("queue_name", QUEUE_NAME),
        )
    return len(due)


@job(max_tries=1, timeout_seconds=JOB_TIMEOUT_SECONDS, repeatable=True)
async def gmail_sync_mailbox(ctx: JobContext, *, mail_account_id: str, user_id: str) -> str:
    settings: Settings = ctx["settings"]
    if not is_enabled(settings):
        return "disabled"
    async with _parallel:
        outcome = await sync_mailbox(ctx["db"], settings, UUID(mail_account_id), UUID(user_id))
    return outcome.status


functions = [gmail_sync_tick, gmail_sync_mailbox]
cron_jobs = [
    cron(gmail_sync_tick, name="cron:gmail_sync_tick", minute=set(range(2, 60, 5)), second=20)
]
