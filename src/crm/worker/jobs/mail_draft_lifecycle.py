"""`mail_draft_lifecycle` (#81): once a day at 04:10 Europe/Stockholm, drafts nobody sent
become `deleted` (gone from the mailbox for 14 days), `abandoned` (unsent after 30 days)
or `unknown` (their mailbox is no longer connected). Only statuses change; nothing is
deleted (R4) and nothing is sent (R1). Not reachable over HTTP."""

from typing import Any

from arq.cron import cron

from crm.mail.draft_lifecycle import run_sweep
from crm.worker.job import JobContext, job


@job(max_tries=3, timeout_seconds=900)
async def mail_draft_lifecycle(ctx: JobContext) -> dict[str, Any]:
    return await run_sweep(ctx["db"])


functions = [mail_draft_lifecycle]
cron_jobs = [
    cron(mail_draft_lifecycle, name="cron:mail_draft_lifecycle", hour=4, minute=10, second=0)
]
