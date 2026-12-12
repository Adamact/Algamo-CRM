"""Utgående webhooks (#137).

- `dispatch_webhooks`: every minute, posts due deliveries of every organization
  (crm.webhooks.dispatcher).
- `dispatch_webhooks_for_org(org_id)`: the same for one organization, enqueued by
  "Skicka testhändelse" and "Försök igen" so they do not wait for the next minute.
- `webhook_purge`: daily at 03:50 Europe/Stockholm, clears payloads older than 30 days.

Not reachable over HTTP.
"""

import time
from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.core.config import get_settings
from crm.security.keyring import Keyring, KeyringNotConfigured, keyring_from_settings
from crm.webhooks.dispatcher import SINGLE_ORG_BUDGET_SECONDS, dispatch_org, run_dispatch
from crm.webhooks.retention import run_purge
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(max_tries=1, timeout_seconds=55)
@job_heartbeat("webhook_dispatch", expected_interval_minutes=5)
async def dispatch_webhooks(ctx: JobContext) -> dict[str, Any]:
    return await run_dispatch(ctx["db"], _keyring_if_configured())


def _keyring_if_configured() -> Keyring | None:
    """No TOKEN_ENCRYPTION_KEYS (development, test): the run only fails if something is due
    (crm.webhooks.dispatcher.run_dispatch). Invalid keys still raise."""
    try:
        return keyring_from_settings(get_settings())
    except KeyringNotConfigured:
        return None


# Shorter than the dispatcher's LEASE (5 min), so a run never outlives its claim.
@job(org_scoped=True, max_tries=1, timeout_seconds=180)
async def dispatch_webhooks_for_org(ctx: JobContext, *, org_id: str) -> dict[str, int]:
    return await dispatch_org(
        ctx["db"],
        UUID(org_id),
        keyring_from_settings(get_settings()),
        deadline=time.monotonic() + SINGLE_ORG_BUDGET_SECONDS,
    )


@job(max_tries=3, timeout_seconds=1800)
@job_heartbeat("webhook_purge", expected_interval_minutes=24 * 60)
async def webhook_purge(ctx: JobContext) -> dict[str, Any]:
    return await run_purge(ctx["db"])


functions = [dispatch_webhooks, dispatch_webhooks_for_org, webhook_purge]
cron_jobs = [
    cron(dispatch_webhooks, name="cron:webhook_dispatch", second=5),
    cron(webhook_purge, name="cron:webhook_purge", hour=3, minute=50, second=0),
]
