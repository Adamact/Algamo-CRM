"""Graph change-notification subscriptions (#84).

- `mail_subscribe_mailbox`: create, renew or replace the subscriptions of one mailbox
  (after connect, and when a lifecycle notification asks for it).
- `mail_subscriptions_tick` (cron, hourly): every mailbox that has a subscription
  expiring within 48 hours, a failed one, a synced folder without one, or none yet (a
  mailbox connected in the last hour). Ids only.

Subscriptions only make syncing faster; polling (#76) stays as the safety net, so a
failure here never loses mail.
"""

from uuid import UUID

from arq.cron import cron

from crm.core.config import Settings
from crm.mail import subscriptions
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.registry import get_mail_provider, register_mail_provider, registered_providers
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job
from crm.worker.keys import QUEUE_NAME

if "microsoft" not in registered_providers():
    register_mail_provider("microsoft", GraphMailProvider)


def job_id_for(mail_account_id: UUID | str) -> str:
    return f"mail-subscribe:{mail_account_id}"


@job(max_tries=3, timeout_seconds=120, repeatable=True)
async def mail_subscribe_mailbox(
    ctx: JobContext, *, mail_account_id: str, user_id: str
) -> dict[str, int]:
    settings: Settings = ctx["settings"]
    outcome = await subscriptions.ensure_for_mailbox(
        ctx["db"],
        settings,
        get_mail_provider("microsoft", settings),
        UUID(mail_account_id),
        UUID(user_id),
    )
    return {"created": outcome.created, "renewed": outcome.renewed, "failed": outcome.failed}


@job(max_tries=1)
@job_heartbeat("mail_subscriptions", expected_interval_minutes=60)
async def mail_subscriptions_tick(ctx: JobContext) -> int:
    settings: Settings = ctx["settings"]
    if not subscriptions.webhooks_available(settings):
        return 0
    work = await subscriptions.work_list(ctx["db"])
    for mail_account_id, user_id in work:
        await ctx["redis"].enqueue_job(
            "mail_subscribe_mailbox",
            mail_account_id=str(mail_account_id),
            user_id=str(user_id),
            _job_id=job_id_for(mail_account_id),
            _queue_name=ctx.get("queue_name", QUEUE_NAME),
        )
    return len(work)


functions = [mail_subscribe_mailbox, mail_subscriptions_tick]
cron_jobs = [cron(mail_subscriptions_tick, name="cron:mail_subscriptions", minute=10, second=0)]
