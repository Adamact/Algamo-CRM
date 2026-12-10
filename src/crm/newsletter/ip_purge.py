"""The IP purge (#138): a consent's IP address and user agent are proof of consent while
it lasts, and personal data nobody needs once it ended. 24 months after a consent was
withdrawn, or after a pending one expired, both are set to null. Nothing else changes;
neither column is in the field history, so nothing is left behind there.

Runs per organization in its own `system_tx` (crm.worker.jobs.consent_ip_purge), so every
read and write goes through row-level security; an audit entry with the count is written
when something was purged.
"""

from datetime import datetime
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.db import Database
from crm.newsletter.terms import IP_RETENTION_MONTHS
from crm.tenant.tx import Connection, system_tx

_PURGE = """
update marketing_consents set ip_address = null, user_agent = null
where organization_id = %(org)s
  and (ip_address is not null or user_agent is not null)
  and ((status = 'withdrawn'
        and withdrawn_at < %(now)s::timestamptz - make_interval(months => %(months)s))
    or (status = 'expired'
        and expired_at < %(now)s::timestamptz - make_interval(months => %(months)s)))
returning id
"""


async def purge_org(conn: Connection, org_id: UUID, now: datetime | None = None) -> int:
    """Purge one organization's expired proof; returns how many consents were changed.
    The transaction carries the organization and the system actor."""
    cur = await conn.execute(
        _PURGE, {"org": org_id, "now": now or clock.now(), "months": IP_RETENTION_MONTHS}
    )
    count = len(await cur.fetchall())
    if count:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="newsletter.consent_ip_purged",
            metadata={"count": count},
        )
    return count


async def purge_one(db: Database, org_id: UUID, now: datetime | None = None) -> int:
    async with system_tx(db, org_id) as conn:
        return await purge_org(conn, org_id, now)


async def purge_all(db: Database, now: datetime | None = None) -> dict[str, int]:
    """Every organization, each in its own transaction. The organizations come from a
    definer function that returns ids only."""
    async with db.transaction() as conn:
        cur = await conn.execute("select org_id from crm_consent_ip_purge_orgs() as org_id")
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    purged = 0
    for org_id in org_ids:
        purged += await purge_one(db, org_id, now)
    return {"organizations": len(org_ids), "purged": purged}
