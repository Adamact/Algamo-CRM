"""`fortnox_tokens` (#129): once a day, refresh every active Fortnox connection.

Fortnox refresh tokens last 45 days and calls to the API do not extend them, so a
connection that #130 and #131 have not used for a while would quietly expire. A daily
refresh keeps it alive; Inställningar → Fortnox warns when no refresh has succeeded for
7 days, and a refused refresh sets `auth_failed` ("Fortnox-anslutningen har gått ut -
anslut igen"). Organizations come from `crm_integration_connection_orgs('fortnox')` (ids
only), then one `system_tx` each, with the row locked (crm.integrations.fortnox.tokens).
Nothing is sent (R1) and nothing is written to Fortnox."""

from collections import Counter
from typing import Any

import httpx
from arq.cron import cron

from crm.core.config import Settings
from crm.core.db import Database
from crm.integrations.fortnox.oauth import FortnoxOAuth
from crm.integrations.fortnox.tokens import keep_alive
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job

HEARTBEAT = "fortnox_tokens"


async def connected_orgs(db: Database) -> list[Any]:
    async with db.transaction() as conn:
        cur = await conn.execute("select crm_integration_connection_orgs('fortnox') as id")
        return [row["id"] for row in await cur.fetchall()]


@job(max_tries=3, timeout_seconds=600)
@job_heartbeat(HEARTBEAT, expected_interval_minutes=24 * 60)
async def fortnox_tokens(ctx: JobContext) -> dict[str, Any]:
    db: Database = ctx["db"]
    settings: Settings = ctx["settings"]
    transport: httpx.AsyncBaseTransport | None = ctx.get("fortnox_transport")
    oauth = FortnoxOAuth(settings, transport)
    if not oauth.configured:
        return {"organizations": 0, "skipped": "not_configured"}
    outcomes: Counter[str] = Counter()
    org_ids = await connected_orgs(db)
    for org_id in org_ids:
        outcomes[await keep_alive(db, settings, oauth, org_id)] += 1
    return {"organizations": len(org_ids), **outcomes}


functions = [fortnox_tokens]
cron_jobs = [cron(fortnox_tokens, name="cron:fortnox_tokens", hour={4}, minute={17}, second=0)]
