"""May we reach out to this contact? (#112)

    check = await can_contact(conn, settings, org_id, contact_id)
    if not check.ok: ...  # check.reason: do_not_contact | suppressed | deleted | no_email

An objection to direct marketing (GDPR art. 21) is absolute, and an erased person (#116)
must not come back. Every place that prepares outreach asks here; queue queries filter in
SQL with `CONTACTABLE_SQL` instead. Batch outreach (later) must apply `can_contact` per
recipient and report who was skipped (docs/security/gdpr.md).

The order of the reasons is the order they are checked: a deleted contact is `deleted`
even when it also objected, an objection wins over a missing address.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from crm.core.config import Settings
from crm.gdpr.suppression import suppressed_among
from crm.tenant.tx import Connection

Reason = Literal["deleted", "suppressed", "do_not_contact", "no_email"]

# For queue queries over `people` (alias it `p`): contactable people only. The follow-up
# engine (#90) applies the same rule; a contract test pins both.
CONTACTABLE_SQL = "p.do_not_contact = false and p.deleted_at is null"


@dataclass(frozen=True)
class ContactCheck:
    ok: bool
    reason: Reason | None = None


OK = ContactCheck(True)


async def can_contact(
    conn: Connection, settings: Settings, org_id: UUID, contact_id: UUID
) -> ContactCheck:
    """One indexed query for the contact and its addresses, one for the suppression list.
    A contact of another organization is not found (RLS) and counts as `deleted`."""
    cur = await conn.execute(
        "select p.do_not_contact, p.deleted_at,"
        " coalesce(array_agg(e.email order by e.is_primary desc, e.created_at)"
        " filter (where e.id is not null), '{}') as emails"
        " from people p left join person_emails e on e.organization_id = p.organization_id"
        " and e.person_id = p.id and e.deleted_at is null"
        " where p.organization_id = %s and p.id = %s"
        " group by p.id",
        (org_id, contact_id),
    )
    row = await cur.fetchone()
    if row is None or row["deleted_at"] is not None:
        return ContactCheck(False, "deleted")
    emails: list[str] = list(row["emails"])
    if emails and await suppressed_among(conn, settings, org_id, emails):
        return ContactCheck(False, "suppressed")
    if row["do_not_contact"]:
        return ContactCheck(False, "do_not_contact")
    if not emails:
        return ContactCheck(False, "no_email")
    return OK


async def on_do_not_contact_set(
    conn: Connection, org_id: UUID, contact_id: UUID, actor_user_id: UUID | None
) -> int:
    """Call in the transaction that sets "Kontakta inte": closes the contact's open
    automatic follow-ups with the resolution `do_not_contact` (shown in the timeline).
    Returns how many were closed."""
    from crm.follow_ups.hooks import contact_marked_do_not_contact

    return await contact_marked_do_not_contact(conn, org_id, contact_id, actor_user_id)


async def mark_informed_if_linked(
    conn: Connection, org_id: UUID, contact_id: UUID, sent_body: str | None, sent_at: datetime
) -> bool:
    """ "Informerad om behandlingen" (GDPR art. 14), set by send detection (#81): only when
    the prepared draft was really sent and the sent body still has the organization's
    privacy notice link (the user may have removed it before pressing Send). Never moves
    an earlier date. Returns whether it was set."""
    from crm.privacy.retention import org_privacy_settings

    url = (await org_privacy_settings(conn, org_id)).privacy_notice_url
    if not url or not sent_body or url not in sent_body:
        return False
    cur = await conn.execute(
        "update people set privacy_info_provided_at = %s"
        " where organization_id = %s and id = %s and privacy_info_provided_at is null"
        " and deleted_at is null",
        (sent_at, org_id, contact_id),
    )
    return cur.rowcount > 0
