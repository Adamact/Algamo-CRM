"""ESP webhooks and the nightly reconciliation (#142, crm.newsletter.esp_events).

- `esp_webhook_process(org_id, event_id, email)`: applies one stored webhook event,
  enqueued by POST /api/webhooks/esp/{connection_id}. The address lives only in these
  arguments; the stored event holds its hash. A repeated job changes nothing.
- `esp_reconcile`: daily at 03:30 (Europe/Stockholm). For each organization from
  `crm_esp_nightly_orgs()` (ids only): suppresses the addresses the ESP reports as
  unsubscribed or blocklisted that the CRM missed, then deletes processed webhook events
  older than 180 days.

The ESP client is `crm.esp.esp_client`; tests put a factory on the worker context
(`esp_factory`). Not reachable over HTTP.
"""

import logging
from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.core.config import get_settings
from crm.esp import esp_client
from crm.newsletter.esp_events import nightly_orgs, process_event, reconcile_org
from crm.newsletter.esp_sync import EspFactory
from crm.security.keyring import keyring_from_settings
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job

logger = logging.getLogger("crm.worker.esp_events")


def _factory(ctx: JobContext) -> EspFactory:
    factory: EspFactory = ctx.get("esp_factory") or esp_client
    return factory


@job(org_scoped=True, max_tries=3, timeout_seconds=120)
async def esp_webhook_process(
    ctx: JobContext, *, org_id: str, event_id: str, email: str
) -> dict[str, Any]:
    settings = get_settings()
    outcome = await process_event(
        ctx["db"],
        settings,
        keyring_from_settings(settings),
        _factory(ctx),
        UUID(org_id),
        UUID(event_id),
        email,
    )
    # Never the address in the job's result.
    if outcome is None:
        return {"result": "already_processed"}
    return {"result": outcome.result, "code": outcome.code}


@job(max_tries=1, timeout_seconds=1800)
@job_heartbeat("esp_reconcile", expected_interval_minutes=24 * 60)
async def esp_reconcile(ctx: JobContext) -> dict[str, Any]:
    settings = get_settings()
    keyring = keyring_from_settings(settings)
    org_ids = await nightly_orgs(ctx["db"])
    totals = {"organizations": len(org_ids), "applied": 0, "failed": 0}
    for org_id in org_ids:
        try:
            result = await reconcile_org(ctx["db"], settings, keyring, _factory(ctx), org_id)
        except Exception:
            # One organization's failure never stops the others; the next night retries
            # from the last successful run.
            logger.exception("esp reconcile crashed", extra={"org_id": str(org_id)})
            totals["failed"] += 1
            continue
        totals["applied"] += int(result.get("applied", 0))
        totals["failed"] += 1 if "error" in result else 0
    return totals


functions = [esp_webhook_process, esp_reconcile]
cron_jobs = [cron(esp_reconcile, name="cron:esp_reconcile", hour=3, minute=30, second=20)]
