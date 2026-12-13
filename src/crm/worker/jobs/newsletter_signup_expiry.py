"""Unconfirmed newsletter signups (#143, crm.newsletter.signup), hourly at :17.

For each organization from `crm_newsletter_signup_expiry_orgs()` (ids only), in its own
system transactions under row-level security:

- signups whose job never ran (stored over an hour ago, still `received`) are
  processed now;
- `pending` double opt-ins older than 7 days expire;
- a contact an unconfirmed signup created is erased 30 days on, if nobody worked with it
  (GDPR art. 5.1.e), through the erasure cascade with the reason
  `unconfirmed_signup_purge`: audited, no suppression, so the person can sign up again.

One organization's failure never stops the others.
"""

import logging
from typing import Any

from arq.cron import cron

from crm.core.config import get_settings
from crm.newsletter.signup import expire_and_purge, expiry_orgs, process_stuck
from crm.security.keyring import keyring_from_settings
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job
from crm.worker.jobs.newsletter_signup_process import esp_factory

logger = logging.getLogger("crm.worker.newsletter_signup")


@job(max_tries=1, timeout_seconds=1800)
@job_heartbeat("newsletter_signup_expiry", expected_interval_minutes=60)
async def newsletter_signup_expiry(ctx: JobContext) -> dict[str, Any]:
    settings = get_settings()
    totals = {"organizations": 0, "retried": 0, "expired": 0, "purged": 0, "failed": 0}
    for org_id in await expiry_orgs(ctx["db"]):
        totals["organizations"] += 1
        try:
            totals["retried"] += await process_stuck(
                ctx["db"], settings, keyring_from_settings(settings), esp_factory(ctx), org_id
            )
            result = await expire_and_purge(ctx["db"], settings, org_id)
        except Exception:
            logger.exception("newsletter signup expiry crashed", extra={"org_id": str(org_id)})
            totals["failed"] += 1
            continue
        totals["expired"] += result["expired"]
        totals["purged"] += result["purged"]
    return totals


functions = [newsletter_signup_expiry]
cron_jobs = [
    cron(newsletter_signup_expiry, name="cron:newsletter_signup_expiry", minute=17, second=40)
]
