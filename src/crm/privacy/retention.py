"""Retention review, "Gallring" (#117).

GDPR storage limitation: a prospect who never answered should not be kept forever on the
basis of legitimate interest. Every night `scan_org` flags the contacts of one
organization whose last activity (crm.privacy.activity) is older than the organization's
"Gallra efter (månader)", unless

- an admin chose "Behåll" and that date has not passed (`retention_keep_until`),
- the contact is the contact of a deal that is open or in an exempt stage,
- the contact's company has an exempt status, or
- the contact is already flagged.

The scan is one UPDATE per organization. It flags and does nothing else: it never
deletes (R4). An admin then keeps a flagged contact (date and reason, in the contact's
history, audit `privacy.retention_kept`) or erases it (crm.gdpr.erasure, reason
"retention", one erasure log entry per contact).

Exemptions are part of the privacy settings. Until an admin chooses, the defaults are
the stages that mean a won deal and the company statuses that mean an active customer or
sponsor.
"""

from datetime import date, datetime
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.gdpr import erasure
from crm.privacy.settings import PrivacySettings
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, system_tx

# Company statuses that mean an active customer or sponsor in the seeded options
# (crm.kunder.company_entity); used until the organization chooses its own.
DEFAULT_EXEMPT_COMPANY_STATUSES: Final[tuple[str, ...]] = ("customer", "sponsor")
BULK_LIMIT: Final = 100
DEFAULT_KEEP_MONTHS: Final = 12

_FLAG = """
update people p set retention_flagged_at = %(now)s
where p.organization_id = %(org)s
  and p.deleted_at is null
  and p.retention_flagged_at is null
  and p.last_activity_at < %(now)s::timestamptz - make_interval(months => %(months)s)
  and (p.retention_keep_until is null or p.retention_keep_until < %(today)s)
  and not exists (
      select 1 from deals d
      join pipeline_stages s on s.organization_id = d.organization_id and s.id = d.stage_id
      where d.organization_id = p.organization_id and d.primary_contact_id = p.id
        and d.deleted_at is null
        and (s.category = 'open'
             or (%(default_stages)s and s.category = 'won')
             or s.id = any(%(stages)s)))
  and not exists (
      select 1 from companies c
      where c.organization_id = p.organization_id and c.id = p.company_id
        and c.deleted_at is null and c.status = any(%(statuses)s))
returning p.id
"""


async def org_privacy_settings(conn: Connection, org_id: UUID) -> PrivacySettings:
    """The organization's privacy settings for a job (no member, no OrgContext)."""
    cur = await conn.execute(
        "select settings -> 'privacy' as value from organizations where id = %s", (org_id,)
    )
    row = await cur.fetchone()
    stored = row["value"] if row and isinstance(row["value"], dict) else {}
    return PrivacySettings.model_validate(stored)


async def scan_org(conn: Connection, org_id: UUID, now: datetime | None = None) -> list[UUID]:
    """Flag the organization's stale contacts; returns their ids. The transaction carries
    the organization and the system actor (`system_tx`)."""
    now = now or clock.now()
    settings = await org_privacy_settings(conn, org_id)
    stages = settings.retention_exempt_stage_ids
    statuses = settings.retention_exempt_company_statuses
    cur = await conn.execute(
        _FLAG,
        {
            "now": now,
            "org": org_id,
            "months": settings.stale_after_months,
            "today": now.astimezone(clock.STOCKHOLM).date(),
            "default_stages": stages is None,
            "stages": list(stages or []),
            "statuses": list(DEFAULT_EXEMPT_COMPANY_STATUSES if statuses is None else statuses),
        },
    )
    return [row["id"] for row in await cur.fetchall()]


async def run_scan(db: Database, now: datetime | None = None) -> dict[str, int]:
    """Every organization, each in its own transaction."""
    async with db.transaction() as conn:
        cur = await conn.execute("select org_id from crm_retention_scan_orgs() as org_id")
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    flagged = 0
    for org_id in org_ids:
        async with system_tx(db, org_id) as conn:
            flagged += len(await scan_org(conn, org_id, now))
    return {"organizations": len(org_ids), "flagged": flagged}


_LIST = """
select p.id, nullif(concat_ws(' ', p.first_name, p.last_name), '') as name,
       p.company_id, c.name as company_name, p.last_activity_at, p.retention_flagged_at,
       p.data_source, p.legal_basis
from people p
left join companies c on c.organization_id = p.organization_id and c.id = p.company_id
where p.organization_id = %s and p.deleted_at is null and p.retention_flagged_at is not null
order by p.last_activity_at, p.id
limit %s
"""


async def flagged_contacts(
    conn: Connection, org_id: UUID, limit: int = 500
) -> list[dict[str, Any]]:
    cur = await conn.execute(_LIST, (org_id, limit))
    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "company_id": str(row["company_id"]) if row["company_id"] else None,
            "company_name": row["company_name"],
            "last_activity_at": row["last_activity_at"].isoformat(),
            "flagged_at": row["retention_flagged_at"].isoformat(),
            "data_source": row["data_source"],
            "legal_basis": row["legal_basis"],
        }
        for row in await cur.fetchall()
    ]


async def flagged_count(conn: Connection, org_id: UUID) -> int:
    cur = await conn.execute(
        "select count(*) as n from people where organization_id = %s and deleted_at is null"
        " and retention_flagged_at is not null",
        (org_id,),
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


def _checked(contact_ids: list[UUID]) -> list[UUID]:
    ids = list(dict.fromkeys(contact_ids))
    if not ids:
        raise ApiError(422, "invalid_field", details={"field": "contact_ids"})
    if len(ids) > BULK_LIMIT:
        raise ApiError(422, "too_many", details={"limit": BULK_LIMIT})
    return ids


async def _flagged_ids(conn: Connection, org_id: UUID, ids: list[UUID]) -> None:
    """Every id must be a flagged contact of this organization (404 otherwise: another
    organization's contact looks exactly like a missing one)."""
    cur = await conn.execute(
        "select id from people where organization_id = %s and id = any(%s)"
        " and deleted_at is null and retention_flagged_at is not null for update",
        (org_id, ids),
    )
    if {row["id"] for row in await cur.fetchall()} != set(ids):
        raise ApiError(404, "not_found")


async def keep_contacts(
    conn: Connection,
    ctx: OrgContext,
    contact_ids: list[UUID],
    keep_until: date,
    reason: str,
) -> int:
    """ "Behåll": keep flagged contacts until a date, with a reason. Clears the flag; the
    change is in each contact's history and one audit entry per contact."""
    ids = _checked(contact_ids)
    text = reason.strip()
    if not text:
        raise ApiError(422, "invalid_field", details={"field": "reason", "reason": "required"})
    if keep_until <= clock.today():
        raise ApiError(422, "invalid_field", details={"field": "keep_until", "reason": "past"})
    await _flagged_ids(conn, ctx.org.id, ids)
    await conn.execute(
        "update people set retention_keep_until = %s, retention_keep_reason = %s,"
        " retention_flagged_at = null, updated_by_user_id = %s"
        " where organization_id = %s and id = any(%s)",
        (keep_until, text, ctx.user.id, ctx.org.id, ids),
    )
    for contact_id in ids:
        await log_audit(
            conn,
            ctx,
            "privacy.retention_kept",
            ("person", contact_id),
            {"keep_until": keep_until.isoformat()},
        )
    return len(ids)


async def erase_contacts(
    conn: Connection,
    ctx: OrgContext,
    settings: Settings,
    contact_ids: list[UUID],
    journal_dir: Path | None,
) -> dict[str, Any]:
    """ "Radera permanent (GDPR)" for flagged contacts, reason "Gallring": one erasure
    (log entry, audit entry, journal line) per contact, all in the caller's transaction."""
    ids = _checked(contact_ids)
    await _flagged_ids(conn, ctx.org.id, ids)
    erased = 0
    notes: list[dict[str, Any]] = []
    for contact_id in ids:
        try:
            result = await erasure.erase(
                conn,
                settings,
                ctx.org.id,
                contact_id,
                reason="retention",
                note=None,
                actor_user_id=ctx.user.id,
                journal_dir=journal_dir,
            )
        except erasure.ContactNotFound:
            # Merged into another contact of the same request, and erased with it.
            continue
        erased += 1
        notes += result.notes_to_review
    unique_notes = list({item["id"]: item for item in notes}.values())
    return {"erased": erased, "notes_to_review": unique_notes}
