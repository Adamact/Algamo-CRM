"""The newsletter sync to the organizations' ESPs (#141, crm.newsletter.esp_sync).

- `esp_sync`: every minute. Syncs each organization whose connection is due (every 15
  minutes, a minute after a withdrawal, suppression, erasure or "Synka nu", later after
  failures), one after another, and starts no new one after SYNC_BUDGET_SECONDS: the rest
  are still due next minute.
- `esp_sync_org(org_id)`: one organization now, enqueued by "Synka nu". Two at the same
  time run once (the advisory lock in `sync_org`).

The ESP client is `crm.esp.esp_client`; tests put a factory on the worker context
(`esp_factory`). Not reachable over HTTP.
"""

import time
from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.core.config import get_settings
from crm.esp import esp_client
from crm.newsletter.esp_sync import EspFactory, due_orgs, sync_org
from crm.security.keyring import keyring_from_settings
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job

SYNC_BUDGET_SECONDS = 40.0


def _factory(ctx: JobContext) -> EspFactory:
    factory: EspFactory = ctx.get("esp_factory") or esp_client
    return factory


@job(max_tries=1, timeout_seconds=300)
@job_heartbeat("esp_sync", expected_interval_minutes=1)
async def esp_sync(ctx: JobContext) -> dict[str, Any]:
    org_ids = await due_orgs(ctx["db"])
    if not org_ids:
        return {"organizations": 0}
    settings = get_settings()
    keyring = keyring_from_settings(settings)
    deadline = time.monotonic() + SYNC_BUDGET_SECONDS
    synced = 0
    for org_id in org_ids:
        if time.monotonic() > deadline:
            break
        await sync_org(ctx["db"], settings, keyring, org_id, _factory(ctx))
        synced += 1
    return {"organizations": len(org_ids), "synced": synced}


@job(org_scoped=True, max_tries=1, timeout_seconds=300)
async def esp_sync_org(ctx: JobContext, *, org_id: str) -> dict[str, Any]:
    settings = get_settings()
    return await sync_org(
        ctx["db"], settings, keyring_from_settings(settings), UUID(org_id), _factory(ctx)
    )


functions = [esp_sync, esp_sync_org]
cron_jobs = [cron(esp_sync, name="cron:esp_sync", second=40)]
