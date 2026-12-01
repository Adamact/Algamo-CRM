"""Re-matching and address backfill jobs (#79). Arguments are ids only.

- `mail_rematch_contact` / `mail_rematch_company`: re-link stored email in one
  organization (`crm.mail.rematch`), as the mail sync.
- `mail_backfill_contact`: plans the search for a contact's addresses within the limits
  and queues one `mail_backfill_mailbox` per member mailbox.
- `mail_backfill_mailbox`: searches one member's mailbox with that member's token and
  ingests what it finds for that organization only.
"""

from uuid import UUID

from crm.core.config import Settings
from crm.mail import address_backfill
from crm.mail.registry import get_mail_provider
from crm.mail.rematch import rematch_company, rematch_contact
from crm.tenant.tx import set_context
from crm.worker.job import JobContext, job
from crm.worker.jobs import mail_sync as _mail_sync  # noqa: F401 - registers the Graph provider
from crm.worker.keys import QUEUE_NAME


async def _rematch(ctx: JobContext, org_id: str, run) -> dict[str, int]:
    async with ctx["db"].transaction() as conn:
        await set_context(
            conn, org_id=UUID(org_id), user_id=None, actor_type="system", source="email-sync"
        )
        result: dict[str, int] = await run(conn)
    return result


@job(org_scoped=True)
async def mail_rematch_contact(ctx: JobContext, *, org_id: str, person_id: str) -> dict[str, int]:
    return await _rematch(
        ctx, org_id, lambda conn: rematch_contact(conn, UUID(org_id), UUID(person_id))
    )


@job(org_scoped=True)
async def mail_rematch_company(ctx: JobContext, *, org_id: str, company_id: str) -> dict[str, int]:
    return await _rematch(
        ctx, org_id, lambda conn: rematch_company(conn, UUID(org_id), UUID(company_id))
    )


@job(org_scoped=True)
async def mail_backfill_contact(ctx: JobContext, *, org_id: str, person_id: str) -> int:
    planned = await address_backfill.plan_contact_backfill(
        ctx["db"], ctx["redis"], UUID(org_id), UUID(person_id)
    )
    for mail_account_id, user_id in planned:
        await ctx["redis"].enqueue_job(
            "mail_backfill_mailbox",
            org_id=org_id,
            person_id=person_id,
            mail_account_id=str(mail_account_id),
            user_id=str(user_id),
            _job_id=f"mail-backfill-mailbox:{person_id}:{mail_account_id}",
            _queue_name=ctx.get("queue_name", QUEUE_NAME),
        )
    return len(planned)


@job(org_scoped=True, timeout_seconds=300)
async def mail_backfill_mailbox(
    ctx: JobContext, *, org_id: str, person_id: str, mail_account_id: str, user_id: str
) -> int:
    settings: Settings = ctx["settings"]
    return await address_backfill.backfill_mailbox(
        ctx["db"],
        settings,
        get_mail_provider("microsoft", settings),
        ctx["redis"],
        UUID(org_id),
        UUID(person_id),
        UUID(mail_account_id),
        UUID(user_id),
    )


functions = [
    mail_rematch_contact,
    mail_rematch_company,
    mail_backfill_contact,
    mail_backfill_mailbox,
]
