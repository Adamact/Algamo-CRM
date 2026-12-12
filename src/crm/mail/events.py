"""The mail epic's subscriptions to Kunder domain events (#79). Handlers only enqueue
worker jobs; nothing touches Microsoft Graph or re-matches inline in the request.

- A contact's addresses changed (created, added, changed, removed, restored, imported,
  merged): `mail_rematch_contact`, and when an address was added, `mail_backfill_contact`.
- A company's domain changed: `mail_rematch_company`.

Jobs are deferred a few seconds so they run after the request's transaction committed,
and deduplicated per record in short buckets (an import touching a contact twice queues
one job). A queue that is down never fails the user's change: the job is skipped and the
next change, or **Hämta e-posthistorik**, catches up.
"""

import logging
import time
from uuid import UUID

from crm.kunder.events import (
    CompanyDomainChanged,
    ContactEmailsChanged,
    on_company_domain_changed,
    on_contact_emails_changed,
)
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection
from crm.worker.queue import default_queue

logger = logging.getLogger("crm.mail.events")

DEFER_SECONDS = 5.0
BUCKET_SECONDS = 10


def _bucket() -> int:
    return int(time.time() // BUCKET_SECONDS)


async def _enqueue(job: str, org_id: UUID, job_id: str, **ids: UUID) -> None:
    queue = default_queue()
    if queue is None:
        return
    try:
        await queue.enqueue(job, org_id=org_id, _job_id=job_id, _defer_by=DEFER_SECONDS, **ids)
    except Exception:
        logger.warning("could not enqueue a mail job", extra={"job": job})


@on_contact_emails_changed
async def contact_emails_changed(
    conn: Connection, ctx: OrgContext, event: ContactEmailsChanged
) -> None:
    bucket = _bucket()
    await _enqueue(
        "mail_rematch_contact",
        event.organization_id,
        f"mail-rematch-contact:{event.person_id}:{bucket}",
        person_id=event.person_id,
    )
    # Not for the platform admin in a support session: the backfill searches every
    # member's mailbox (docs/security/support-access.md).
    in_support = getattr(ctx, "support", None) is not None
    if event.added and event.reason != "restored" and not in_support:
        await _enqueue(
            "mail_backfill_contact",
            event.organization_id,
            f"mail-backfill-contact:{event.person_id}:{bucket}",
            person_id=event.person_id,
        )


@on_company_domain_changed
async def company_domain_changed(
    conn: Connection, ctx: OrgContext, event: CompanyDomainChanged
) -> None:
    await _enqueue(
        "mail_rematch_company",
        event.organization_id,
        f"mail-rematch-company:{event.company_id}:{_bucket()}",
        company_id=event.company_id,
    )
