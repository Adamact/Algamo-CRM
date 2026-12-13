"""Mail sync jobs (#76).

- `mail_sync_tick` (cron, every 5 minutes): asks `crm_mail_due_mailboxes()` for the due
  mailboxes (ids only, oldest sync first) and enqueues one `mail_sync_mailbox` per mailbox
  with `_job_id = mail-sync:<id>`, so arq never queues a mailbox twice. A mailbox linked
  to three organizations is still synced once.
- `mail_sync_mailbox`: one run of the sync engine for one mailbox. At most three run at
  once in this worker (the host is shared); within a mailbox the engine makes one Graph
  request at a time. The lease in `mail_accounts.sync_locked_until` keeps two workers
  (or a restart) off the same mailbox.

Job arguments are ids only; logs are counts, durations and codes.
"""

import asyncio
from uuid import UUID

from arq.cron import cron

from crm.core.config import Settings
from crm.core.db import Database
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.registry import get_mail_provider, register_mail_provider, registered_providers
from crm.mail.send_detection import check_created_drafts
from crm.mail.sync.engine import sync_mailbox
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job
from crm.worker.keys import QUEUE_NAME

TICK_LIMIT = 50
MAX_PARALLEL_MAILBOXES = 3
JOB_TIMEOUT_SECONDS = 300

_parallel = asyncio.Semaphore(MAX_PARALLEL_MAILBOXES)

# The worker does not import the API (where #69 registers it); tests may have their own.
if "microsoft" not in registered_providers():
    register_mail_provider("microsoft", GraphMailProvider)


def job_id_for(mail_account_id: UUID | str) -> str:
    return f"mail-sync:{mail_account_id}"


async def due_mailboxes(db: Database, limit: int | None = None) -> list[tuple[UUID, UUID]]:
    """At most `limit` (default TICK_LIMIT, read at call time) due mailboxes, never-synced
    first; the database caps it at 500."""
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select mail_account_id, user_id from crm_mail_due_mailboxes(%s)",
            (TICK_LIMIT if limit is None else limit,),
        )
        return [(row["mail_account_id"], row["user_id"]) for row in await cur.fetchall()]


@job(max_tries=1)
@job_heartbeat("mail_sync", expected_interval_minutes=15)
async def mail_sync_tick(ctx: JobContext) -> int:
    due = await due_mailboxes(ctx["db"])
    for mail_account_id, user_id in due:
        await ctx["redis"].enqueue_job(
            "mail_sync_mailbox",
            mail_account_id=str(mail_account_id),
            user_id=str(user_id),
            _job_id=job_id_for(mail_account_id),
            _queue_name=ctx.get("queue_name", QUEUE_NAME),
        )
    return len(due)


@job(timeout_seconds=JOB_TIMEOUT_SECONDS, repeatable=True)
async def mail_sync_mailbox(ctx: JobContext, *, mail_account_id: str, user_id: str) -> str:
    settings: Settings = ctx["settings"]
    provider = get_mail_provider("microsoft", settings)
    async with _parallel:
        outcome = await sync_mailbox(
            ctx["db"],
            settings,
            provider,
            MailMessageIngestor(ctx["db"]),
            UUID(mail_account_id),
            UUID(user_id),
        )
        # Send detection by immutable id (#81), once Sent Items has been read.
        if outcome.status in ("synced", "partial"):
            await check_created_drafts(
                ctx["db"], settings, provider, UUID(mail_account_id), UUID(user_id)
            )
    return outcome.status


functions = [mail_sync_tick, mail_sync_mailbox]
cron_jobs = [
    cron(mail_sync_tick, name="cron:mail_sync_tick", minute=set(range(0, 60, 5)), second=30)
]
