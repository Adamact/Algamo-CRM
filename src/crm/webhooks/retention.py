"""Retention of webhook deliveries (#137).

A delivery's payload is kept `PAYLOAD_RETENTION` (30 days) for the delivery log and
"Försök igen"; the daily `webhook_purge` job then sets it and the response snippet to
null, one `system_tx` per organization (found through `crm_webhook_purge_orgs`, ids only),
and writes `webhook.deliveries_purged` with the count. The row itself (event type, status,
attempts) stays: it is the log. A GDPR erasure (#116) clears the payloads of the erased
person's events at once.
"""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.db import Database
from crm.tenant.tx import Connection, system_tx

PAYLOAD_RETENTION = timedelta(days=30)


async def purge_org(conn: Connection, org_id: UUID, before: datetime) -> int:
    cur = await conn.execute(
        "update webhook_deliveries set payload = null, response_snippet = null"
        " where organization_id = %s and payload is not null and created_at < %s",
        (org_id, before),
    )
    if cur.rowcount:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="webhook.deliveries_purged",
            metadata={"deliveries": cur.rowcount, "retention_days": PAYLOAD_RETENTION.days},
        )
    return cur.rowcount


async def run_purge(db: Database, now: datetime | None = None) -> dict[str, Any]:
    before = (now or clock.now()) - PAYLOAD_RETENTION
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select org_id from crm_webhook_purge_orgs(%s) as org_id", (before,)
        )
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    purged = 0
    for org_id in org_ids:
        async with system_tx(db, org_id) as conn:
            purged += await purge_org(conn, org_id, before)
    return {"organizations": len(org_ids), "purged": purged}


async def erase_webhook_data_for_person(conn: Connection, org_id: UUID, person_id: UUID) -> int:
    """GDPR erasure hook (#116): clear the payloads of events about the person, and of
    events whose record names them (a deal's or a quote's contact). Returns the count."""
    cur = await conn.execute(
        "update webhook_deliveries set payload = null, response_snippet = null"
        " where organization_id = %s and payload is not null"
        " and (entity_id = %s or strpos(payload::text, %s) > 0)",
        (org_id, person_id, str(person_id)),
    )
    return cur.rowcount
