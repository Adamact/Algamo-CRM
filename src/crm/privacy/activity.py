"""The one definition of "activity" on a contact (#117).

The retention review ("Gallring") flags contacts nothing has happened with for the
organization's retention period. "Something happened" is whatever calls
`touch_contact_activity`: the service functions listed in docs/security/gdpr.md. No
triggers spread over many tables: one function, called where activity is produced.

A touch sets `people.last_activity_at` and clears a retention flag, since the contact is
no longer stale. It is coarse on purpose (at most one write per contact and hour), is
excluded from field history, and does not change `updated_at`, so a mail sync touching a
contact never causes a stale-write conflict for a member editing it.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from uuid import UUID

from crm.core import clock
from crm.tenant.tx import Connection

# Retention is counted in months: there is no point in writing more often than this.
GRANULARITY = timedelta(hours=1)


async def touch_contact_activity(
    conn: Connection,
    organization_id: UUID,
    contact_ids: UUID | Iterable[UUID | None] | None,
    *,
    at: datetime | None = None,
) -> int:
    """Record activity now (or at `at`) on one or several contacts of the organization.
    Returns how many rows were written. Unknown ids and None are ignored."""
    if contact_ids is None:
        return 0
    ids = [contact_ids] if isinstance(contact_ids, UUID) else [i for i in contact_ids if i]
    if not ids:
        return 0
    moment = at or clock.now()
    cur = await conn.execute(
        "update people set last_activity_at = %s, retention_flagged_at = null"
        " where organization_id = %s and id = any(%s)"
        " and (last_activity_at < %s or retention_flagged_at is not null)",
        (moment, organization_id, ids, moment - GRANULARITY),
    )
    return cur.rowcount
