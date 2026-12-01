"""Retention of staged import data (#54). Run daily by the `import_retention` cron job.

- `draft` / `planned` batches without activity for 7 days: rows deleted, status `expired`.
- `committed`, `partially_committed` and `undone` batches past `undo_expires_at`
  (`committed_at` + 30 days): `values`, `issues`, `previous_values` and `applied_values`
  cleared, `data_purged_at` set. `result_record_id`, `planned_action`,
  `source_row_number` and `status` stay, so history links ("Importerad … rad 14") work.
- `clear_uncommitted_values(batch_id)`: after a commit (#60), the values of rows that
  ended `excluded`, `error`, `skipped` or `failed` are cleared right away.

Each purge writes `import.staging_purged` (batch id, reason, row count). The job learns
which organizations to visit from `crm_import_retention_orgs()` (ids only) and then works
in one `system_tx` per organization: no bypass role.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.db import Database
from crm.imports.limits import DRAFT_RETENTION
from crm.tenant.tx import Connection, system_tx

UNCOMMITTED = ("excluded", "error", "skipped", "failed")

_CLEAR = "values = '{}'::jsonb, issues = '[]'::jsonb, previous_values = null, applied_values = null"


async def _audit(conn: Connection, org_id: UUID, batch_id: UUID, reason: str, rows: int) -> None:
    await log_audit_as(
        conn,
        organization_id=org_id,
        actor_user_id=None,
        actor_type="system",
        request_id=None,
        action="import.staging_purged",
        target=("import_batch", batch_id),
        metadata={"batch_id": str(batch_id), "reason": reason, "rows": rows},
    )


async def purge_org(conn: Connection, org_id: UUID, now: datetime) -> dict[str, int]:
    """Expire stale drafts and purge committed data past the undo window, in one
    organization's transaction. Returns `{"expired": n, "purged": n}` batches."""
    result = {"expired": 0, "purged": 0}
    cur = await conn.execute(
        "select id from import_batches where organization_id = %s"
        " and status in ('draft', 'planned') and last_activity_at < %s for update",
        (org_id, now - DRAFT_RETENTION),
    )
    for row in await cur.fetchall():
        deleted = await conn.execute(
            "delete from import_rows where organization_id = %s and batch_id = %s",
            (org_id, row["id"]),
        )
        await conn.execute(
            "update import_batches set status = 'expired' where organization_id = %s and id = %s",
            (org_id, row["id"]),
        )
        await _audit(conn, org_id, row["id"], "expired", deleted.rowcount)
        result["expired"] += 1
    cur = await conn.execute(
        "select id from import_batches where organization_id = %s"
        " and status in ('committed', 'partially_committed', 'undone')"
        " and data_purged_at is null and undo_expires_at is not null and undo_expires_at < %s"
        " for update",
        (org_id, now),
    )
    for row in await cur.fetchall():
        cleared = await conn.execute(
            f"update import_rows set {_CLEAR}"  # noqa: S608 - fixed fragment
            " where organization_id = %s and batch_id = %s",
            (org_id, row["id"]),
        )
        await conn.execute(
            "update import_batches set data_purged_at = %s where organization_id = %s and id = %s",
            (now, org_id, row["id"]),
        )
        await _audit(conn, org_id, row["id"], "undo_window_ended", cleared.rowcount)
        result["purged"] += 1
    return result


async def run_retention(db: Database, now: datetime | None = None) -> dict[str, Any]:
    """Every organization with something to expire or purge, each in its own transaction."""
    now = now or clock.now()
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select org_id from crm_import_retention_orgs(%s, %s) as org_id",
            (now, DRAFT_RETENTION.days),
        )
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    totals = {"organizations": len(org_ids), "expired": 0, "purged": 0}
    for org_id in org_ids:
        async with system_tx(db, org_id) as conn:
            done = await purge_org(conn, org_id, now)
        totals["expired"] += done["expired"]
        totals["purged"] += done["purged"]
    return totals


async def clear_uncommitted_values(conn: Connection, org_id: UUID, batch_id: UUID) -> int:
    """After a commit (#60): clear the values of rows that were not imported."""
    cur = await conn.execute(
        f"update import_rows set {_CLEAR}"  # noqa: S608 - fixed fragment
        " where organization_id = %s and batch_id = %s and status = any(%s)",
        (org_id, batch_id, list(UNCOMMITTED)),
    )
    if cur.rowcount:
        await _audit(conn, org_id, batch_id, "not_imported", cur.rowcount)
    return cur.rowcount


async def erase_import_data_for_record(conn: Connection, org_id: UUID, record_id: UUID) -> int:
    """GDPR erasure hook (#116): clear the staged values of rows that created, changed or
    matched the erased record. Returns how many rows were cleared."""
    cur = await conn.execute(
        f"update import_rows set {_CLEAR}"  # noqa: S608 - fixed fragment
        " where organization_id = %s and (result_record_id = %s or match_record_id = %s)",
        (org_id, record_id, record_id),
    )
    return cur.rowcount
