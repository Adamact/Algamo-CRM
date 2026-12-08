"""Retention of inbound form payloads (#123).

The records a submission created keep what the CRM needs; the raw payload is only for
"Senaste inskick" and "Försök igen". The daily `inbound_purge` job sets it to null
`PAYLOAD_RETENTION` after the submission arrived, one `system_tx` per organization (found
through `crm_inbound_purge_orgs`, ids only), and writes `inbound.payloads_purged` with the
count. A GDPR erasure (#116) clears the payloads of the erased person's submissions at once.
"""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.db import Database
from crm.tenant.tx import Connection, system_tx

PAYLOAD_RETENTION = timedelta(days=90)


async def purge_org(conn: Connection, org_id: UUID, before: datetime) -> int:
    cur = await conn.execute(
        "update inbound_submissions set payload = null where organization_id = %s"
        " and payload is not null and received_at < %s",
        (org_id, before),
    )
    if cur.rowcount:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="inbound.payloads_purged",
            metadata={"submissions": cur.rowcount, "retention_days": PAYLOAD_RETENTION.days},
        )
    return cur.rowcount


async def run_purge(db: Database, now: datetime | None = None) -> dict[str, Any]:
    before = (now or clock.now()) - PAYLOAD_RETENTION
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select org_id from crm_inbound_purge_orgs(%s) as org_id", (before,)
        )
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    purged = 0
    for org_id in org_ids:
        async with system_tx(db, org_id) as conn:
            purged += await purge_org(conn, org_id, before)
    return {"organizations": len(org_ids), "purged": purged}


async def erase_inbound_data_for_person(
    conn: Connection, org_id: UUID, person_id: UUID, emails: list[str]
) -> int:
    """GDPR erasure hook (#116): clear the payloads of submissions that created or matched
    the person or came from one of their addresses. Returns how many were cleared."""
    cur = await conn.execute(
        "update inbound_submissions set payload = null where organization_id = %s"
        " and payload is not null"
        " and (created_person_id = %s or lower(payload ->> 'email') = any(%s))",
        (org_id, person_id, [e.lower() for e in emails]),
    )
    return cur.rowcount
