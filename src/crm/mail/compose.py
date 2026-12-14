"""What the compose dialog (#75) shows for one contact, in one read: the contact's
addresses (**Till**), the other contacts at the same company (**Kopia**), the open deals
to link (**Koppla till affär**), the caller's mailbox here (**Från**), the drafts other
members recently prepared for the same contact, and the caller's **Öppna utkast i**
choice. Everything is read in the request's transaction, so only records of the active
organization can ever appear in a picker.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.core.config import get_settings
from crm.core.errors import ApiError
from crm.mail import preferences
from crm.mail.google.oauth import is_enabled as gmail_enabled
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

RECENT_DRAFT_WINDOW = timedelta(days=7)
# A draft that is waiting in someone's mailbox, or was sent.
RECENT_DRAFT_STATUSES = ("pending", "created", "sent")
MAX_COLLEAGUES = 50
MAX_DEALS = 50


def _name(first: str | None, last: str | None) -> str:
    return " ".join(part for part in (first, last) if part)


async def _contact(conn: Connection, ctx: OrgContext, contact_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select p.id, p.first_name, p.last_name, p.preferred_language, p.do_not_contact,"
        " p.company_id, c.name as company_name"
        " from people p left join companies c"
        " on c.id = p.company_id and c.organization_id = p.organization_id"
        " and c.deleted_at is null"
        " where p.organization_id = %s and p.id = %s and p.deleted_at is null",
        (ctx.org.id, contact_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def _mailbox(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    """The caller's own mailbox linked in this organization: `linked` (drafts can be
    created), `needs_reauth` (linked, but the member must sign in again) or `none`.

    `detects_sent`: the mailbox is linked and synced here, so the CRM sees a send from
    any mail program in Skickat (#81) and the compose dialog waits for it instead of
    asking **Har du skickat mejlet?**. An IMAP mailbox (#126) only once its first poll
    succeeded (`last_synced_at`); until then the dialog asks.

    `provider`: `microsoft` or `imap` (the draft lands in the IMAP Drafts folder, with no
    link to open).

    `gmail_detects_sent` (#125): the caller's Gmail mailbox is synced here (metadata), so
    after **Öppna i Gmail** the dialog waits for the send to show up in Skickat instead
    of asking **Har du skickat mejlet?**. Only once its first sync worked."""
    gmail = await _gmail_detects_sent(conn, ctx)
    cur = await conn.execute(
        "select a.email_address, a.status, a.provider, a.last_synced_at, l.sync_enabled"
        " from mail_account_org_links l join mail_accounts a"
        " on a.id = l.mail_account_id"
        " where l.organization_id = %s and l.user_id = %s and l.status = 'active'"
        " and l.deleted_at is null and a.user_id = %s and a.provider in ('microsoft', 'imap')"
        " and a.deleted_at is null order by a.provider = 'microsoft' desc, l.created_at limit 1",
        (ctx.org.id, ctx.user.id, ctx.user.id),
    )
    row = await cur.fetchone()
    if row is None:
        return {
            "state": "none",
            "email_address": None,
            "detects_sent": False,
            "provider": None,
            "gmail_detects_sent": gmail,
        }
    state = "linked" if row["status"] == "active" else "needs_reauth"
    polled = row["provider"] != "imap" or row["last_synced_at"] is not None
    return {
        "state": state,
        "email_address": row["email_address"],
        "detects_sent": state == "linked" and bool(row["sync_enabled"]) and polled,
        "provider": row["provider"],
        "gmail_detects_sent": gmail,
    }


async def _gmail_detects_sent(conn: Connection, ctx: OrgContext) -> bool:
    if not gmail_enabled(get_settings()):
        return False
    cur = await conn.execute(
        "select 1 from mail_account_org_links l join mail_accounts a on a.id = l.mail_account_id"
        " where l.organization_id = %s and l.user_id = %s and l.status = 'active'"
        " and l.deleted_at is null and l.sync_enabled and a.user_id = %s"
        " and a.provider = 'google' and a.status = 'active' and a.deleted_at is null"
        " and a.last_synced_at is not null",
        (ctx.org.id, ctx.user.id, ctx.user.id),
    )
    return await cur.fetchone() is not None


async def compose_context(
    conn: Connection, ctx: OrgContext, contact_id: UUID, deal_id: UUID | None = None
) -> dict[str, Any]:
    contact = await _contact(conn, ctx, contact_id)
    cur = await conn.execute(
        "select email, is_primary from person_emails where organization_id = %s"
        " and person_id = %s and deleted_at is null order by is_primary desc, created_at",
        (ctx.org.id, contact_id),
    )
    emails = [row["email"] for row in await cur.fetchall()]

    colleagues: list[dict[str, Any]] = []
    if contact["company_id"] is not None:
        cur = await conn.execute(
            "select p.id, p.first_name, p.last_name, e.email from people p join person_emails e"
            " on e.person_id = p.id and e.organization_id = p.organization_id"
            " and e.is_primary and e.deleted_at is null"
            " where p.organization_id = %s and p.company_id = %s and p.id <> %s"
            " and p.deleted_at is null and not p.do_not_contact"
            " order by lower(p.first_name), lower(p.last_name), p.id limit %s",
            (ctx.org.id, contact["company_id"], contact_id, MAX_COLLEAGUES),
        )
        colleagues = [
            {
                "id": str(row["id"]),
                "name": _name(row["first_name"], row["last_name"]),
                "email": row["email"],
            }
            for row in await cur.fetchall()
        ]

    # Open deals of the contact or of their company; the deal the dialog was opened from
    # is listed even when it is neither.
    cur = await conn.execute(
        "select d.id, d.name from deals d join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.deleted_at is null and ("
        " (s.category = 'open' and (d.primary_contact_id = %s"
        "   or (%s::uuid is not null and d.company_id = %s)))"
        " or d.id = %s) order by d.created_at desc, d.id limit %s",
        (
            ctx.org.id,
            contact_id,
            contact["company_id"],
            contact["company_id"],
            deal_id,
            MAX_DEALS,
        ),
    )
    deals = [{"id": str(row["id"]), "name": row["name"]} for row in await cur.fetchall()]

    cur = await conn.execute(
        "select d.id, d.status, d.created_at, u.display_name from email_drafts d"
        " join users u on u.id = d.user_id"
        " where d.organization_id = %s and d.contact_id = %s and d.user_id <> %s"
        " and d.deleted_at is null and d.status = any(%s) and d.created_at >= %s"
        " order by d.created_at desc limit 3",
        (
            ctx.org.id,
            contact_id,
            ctx.user.id,
            list(RECENT_DRAFT_STATUSES),
            clock.now() - RECENT_DRAFT_WINDOW,
        ),
    )
    recent = [
        {
            "id": str(row["id"]),
            "user_name": row["display_name"],
            "status": row["status"],
            "created_at": row["created_at"].isoformat(),
        }
        for row in await cur.fetchall()
    ]

    return {
        "contact": {
            "id": str(contact["id"]),
            "name": _name(contact["first_name"], contact["last_name"]),
            "preferred_language": contact["preferred_language"],
            "do_not_contact": contact["do_not_contact"],
            "emails": emails,
            "company": (
                {"id": str(contact["company_id"]), "name": contact["company_name"]}
                if contact["company_id"] and contact["company_name"]
                else None
            ),
        },
        "colleagues": colleagues,
        "deals": deals,
        "mailbox": await _mailbox(conn, ctx),
        "recent_drafts": recent,
        "default_open_method": await preferences.default_open_method(conn, ctx.org.id, ctx.user.id),
    }
