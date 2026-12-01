"""Purging stored email an exclusion covers (#78), in the worker (`mail_purge` job).

Batches of 500, one transaction each with the organization in context, through
`crm_mail_purge_exclusion()`: a definer function that can only remove what that live
exclusion covers (personal: the user's sources, and a message only when no other
mailbox has it; organization-wide: the matching messages). `purge_status` and
`purged_count` on the exclusion are the progress the settings page shows. When done, one
audit entry `email_message.purged` with pattern, scope and count; never content.
"""

import logging
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core.db import Database
from crm.tenant.tx import set_context

logger = logging.getLogger("crm.mail.purge")

BATCH_SIZE = 500


async def run_purge(
    db: Database, organization_id: UUID, exclusion_id: UUID, batch_size: int = BATCH_SIZE
) -> int:
    """Purge everything the exclusion covers; returns how many messages were handled."""
    total = 0
    async with db.transaction() as conn:
        await set_context(
            conn, org_id=organization_id, user_id=None, actor_type="system", source="email-sync"
        )
        cur = await conn.execute(
            "update email_exclusions set purge_status = 'running'"
            " where organization_id = %s and id = %s and deleted_at is null"
            " returning user_id, pattern, created_by_user_id, purged_count",
            (organization_id, exclusion_id),
        )
        rule = await cur.fetchone()
    if rule is None:
        return 0
    total = rule["purged_count"]
    while True:
        async with db.transaction() as conn:
            await set_context(
                conn,
                org_id=organization_id,
                user_id=None,
                actor_type="system",
                source="email-sync",
            )
            cur = await conn.execute(
                "select crm_mail_purge_exclusion(%s, %s) as n", (exclusion_id, batch_size)
            )
            handled = int((await cur.fetchone())["n"])
            total += handled
            await conn.execute(
                "update email_exclusions set purged_count = %s"
                " where organization_id = %s and id = %s",
                (total, organization_id, exclusion_id),
            )
        logger.info("mail purge batch", extra={"handled": handled, "total": total})
        if handled < batch_size:
            break
    async with db.transaction() as conn:
        await set_context(
            conn, org_id=organization_id, user_id=None, actor_type="system", source="email-sync"
        )
        await conn.execute(
            "update email_exclusions set purge_status = 'done'"
            " where organization_id = %s and id = %s",
            (organization_id, exclusion_id),
        )
        await log_audit_as(
            conn,
            organization_id=organization_id,
            actor_user_id=rule["created_by_user_id"],
            actor_type="user",
            request_id=None,
            action="email_message.purged",
            target=("email_exclusion", exclusion_id),
            metadata={
                "pattern": rule["pattern"],
                "scope": "org" if rule["user_id"] is None else "personal",
                "count": total,
            },
        )
    return total
