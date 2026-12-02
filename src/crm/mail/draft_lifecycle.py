"""What becomes of drafts nobody sent (#81), decided once a day:

- `deleted` (**Utkastet raderades**): the provider answered 404 for the draft, and after
  14 days no sent message has matched it either.
- `abandoned` (**Ej skickat**): still unsent 30 days after it was prepared.
- `unknown`: the draft is in a mailbox that is no longer linked to the organization or no
  longer connected, so nobody can ask about it. Marking it as sent by hand still works.

Nothing is deleted (R4): only the status changes, with history. Runs as the system, one
organization per transaction.
"""

from datetime import datetime, timedelta
from uuid import UUID

from crm.core import clock
from crm.core.db import Database
from crm.tenant.tx import Connection, system_tx

DELETED_AFTER = timedelta(days=14)
ABANDONED_AFTER = timedelta(days=30)


async def sweep_org(conn: Connection, org_id: UUID, now: datetime) -> dict[str, int]:
    counts: dict[str, int] = {}
    # A mailbox that left: its link here is gone, or the mailbox is not connected.
    cur = await conn.execute(
        "update email_drafts d set status = 'unknown', status_reason = 'mailbox_disconnected'"
        " where d.organization_id = %s and d.status = 'created' and d.deleted_at is null"
        " and d.mail_account_id is not null and not exists ("
        "   select 1 from crm_mail_links_in_org() l where l.mail_account_id = d.mail_account_id"
        "   and l.link_status = 'active' and l.account_status <> 'disconnected')",
        (org_id,),
    )
    counts["unknown"] = cur.rowcount
    cur = await conn.execute(
        "update email_drafts set status = 'deleted' where organization_id = %s"
        " and status = 'created' and status_reason = 'not_found' and deleted_at is null"
        " and created_at < %s",
        (org_id, now - DELETED_AFTER),
    )
    counts["deleted"] = cur.rowcount
    cur = await conn.execute(
        "update email_drafts set status = 'abandoned', status_reason = null"
        " where organization_id = %s and status = 'created' and deleted_at is null"
        " and created_at < %s",
        (org_id, now - ABANDONED_AFTER),
    )
    counts["abandoned"] = cur.rowcount
    return counts


async def run_sweep(db: Database, now: datetime | None = None) -> dict[str, int]:
    """Every organization, each in its own transaction."""
    moment = now or clock.now()
    async with db.transaction() as conn:
        # Every organization, ids only (the definer function of the retention scan, #117).
        cur = await conn.execute("select org_id from crm_retention_scan_orgs() as org_id")
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    totals = {"organizations": len(org_ids), "unknown": 0, "deleted": 0, "abandoned": 0}
    for org_id in org_ids:
        async with system_tx(db, org_id, source="email-sync") as conn:
            for key, value in (await sweep_org(conn, org_id, moment)).items():
                totals[key] += value
    return totals
