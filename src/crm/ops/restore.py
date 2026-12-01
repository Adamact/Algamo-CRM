"""`crm ops-record-restore`: the audit entry after a restore from backup (#110).

A restore rewinds an organization's data to the restore point. Every affected
organization gets one `ops.restore` row in its audit log (restore point and operator), so
its admins can see in Granskningslogg that changes after that time were lost. The operator
then tells them which window that was from their own mail client; the CRM sends nothing
(R1). Runbook: docs/operations.md, "After any restore".
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.tenant.tx import Connection, set_context


class UnknownOrganization(Exception):
    """One of the given ids is not an organization; nothing was recorded."""

    def __init__(self, organization_id: UUID) -> None:
        super().__init__(str(organization_id))
        self.organization_id = organization_id


async def record_restore(
    conn: Connection,
    organization_ids: Sequence[UUID],
    restore_point: datetime,
    operator: str,
) -> int:
    """Write one `ops.restore` audit row per organization, in the caller's transaction
    (all or nothing). Organizations that are not named get no row. Returns the count."""
    if restore_point.tzinfo is None:
        raise ValueError("restore_point must be timezone-aware")
    point = restore_point.astimezone(UTC).isoformat(timespec="seconds")
    recorded = 0
    for organization_id in dict.fromkeys(organization_ids):  # each once, in order
        await set_context(
            conn, org_id=organization_id, user_id=None, actor_type="system", source="system"
        )
        cur = await conn.execute("select 1 from organizations where id = %s", (organization_id,))
        if await cur.fetchone() is None:
            raise UnknownOrganization(organization_id)
        await log_audit_as(
            conn,
            organization_id=organization_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="ops.restore",
            target=("organization", organization_id),
            metadata={"restore_point": point, "operator": operator},
        )
        recorded += 1
    return recorded
