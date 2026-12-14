"""The "Följ upp idag" queue (#90): the organization's open follow-ups in sections.

    overdue    due before today, oldest first
    today      due today
    tasks      (#95, only when asked for: "Visa uppgifter") open tasks due today or
               before, of the same owner filter; their rows are the tasks themselves
               (`crm.kunder.tasks.present`, as on Uppgifter), in the section's `tasks`
    upcoming   due within the next UPCOMING_WORKING_DAYS working days
    ownerless  (only when looking at everybody's) the owner is no longer an active member
               who can edit records; these rows are in no date section

"Today" is the organization's local date and working days come from its calendar, never
from the browser's clock. The rows of every section come from ONE statement (joins to
the contact, the company, the deal, the owner's membership and the latest outreach),
scoped by `organization_id` on top of row-level security, with names sorted by the
Swedish collation (Å, Ä, Ö after Z).

The section list is data (`SECTIONS`): the tasks section of #95 is one more entry.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from crm.auth.permissions import MATRIX
from crm.calendar.dates import to_org_local_date
from crm.calendar.working import WorkingCalendar
from crm.core import clock
from crm.core.text import initials
from crm.follow_ups import engine
from crm.follow_ups.models import AUTOMATIC_KINDS
from crm.follow_ups.settings import get_follow_up_settings
from crm.kunder import tasks as kunder_tasks
from crm.mail.repo import email_viewer
from crm.privacy.contactability import CONTACTABLE_SQL
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

Row = dict[str, Any]
Kind = Literal["all", "automatic", "manual"]

UPCOMING_WORKING_DAYS = 10
# Rows per section in the first answer; "Visa fler" asks for the whole overdue section.
SECTION_LIMIT = 50
# Never more than this many rows in one section, whatever the request.
HARD_LIMIT = 1000
# Roles that can own a follow-up (the engine's rule: an active member who can edit).
OWNER_ROLES = sorted(role for role, granted in MATRIX.items() if "records.write" in granted)
KINDS: dict[str, list[str] | None] = {
    "all": None,
    "automatic": list(AUTOMATIC_KINDS),
    "manual": ["manual"],
}


@dataclass(frozen=True)
class Section:
    key: str
    # Shown only when looking at everybody's follow-ups.
    only_for_all: bool = False
    # Rows are tasks (#95), shown only when the request asks for them.
    tasks: bool = False


SECTIONS: tuple[Section, ...] = (
    Section("overdue"),
    Section("today"),
    Section("tasks", tasks=True),
    Section("upcoming"),
    Section("ownerless", only_for_all=True),
)


@dataclass(frozen=True)
class QueueFilter:
    # "all" (everybody's) or one member's user id (the caller's own for "Mina").
    owner: UUID | Literal["all"]
    kind: Kind = "all"
    q: str = ""
    # "Visa fler": the whole overdue section (up to HARD_LIMIT).
    full_overdue: bool = False
    # "Visa uppgifter" (#95): the tasks section.
    tasks: bool = False


# The queue's rows before sectioning: open, live follow-ups of the owner filter. The
# sidebar badge and the daily summary (#96) count over the same statement (`due_counts`),
# so their numbers are the queue's.
_BASE = """
    select f.*,
           nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), '') as contact_name,
           co.id as display_company_id,
           co.name as company_name,
           d.name as deal_name,
           d.primary_contact_id as deal_contact_id,
           coalesce(m.status = 'active' and m.role = any(%(owner_roles)s::text[]), false)
               as owner_active,
           p.deleted_at is not null as contact_deleted,
           qt.quote_number,
           qt.title as quote_title
      from follow_ups f
      left join people p on p.organization_id = f.organization_id and p.id = f.contact_id
      left join deals d on d.organization_id = f.organization_id and d.id = f.deal_id
      left join quotes qt on qt.organization_id = f.organization_id and qt.id = f.quote_id
      left join companies co on co.organization_id = f.organization_id
           and co.id = coalesce(p.company_id, f.company_id) and co.deleted_at is null
      left join memberships m on m.organization_id = f.organization_id
           and m.user_id = f.owner_user_id
     where f.organization_id = %(org_id)s
       and f.status = 'open'
       and f.deleted_at is null
       -- "Kontakta inte" (#112): never in "Följ upp idag", whatever kind of follow-up. A
       -- quote's reminder stays when its Kontaktperson was removed: "Kontaktpersonen är
       -- borttagen" (#121).
       and (f.contact_id is null or (__CONTACTABLE__)
            or (f.kind = 'quote_expiry' and p.deleted_at is not null and not p.do_not_contact))
       and (f.deal_id is null or d.deleted_at is null)
       and (f.quote_id is null or qt.deleted_at is null)
       and (%(owner)s::uuid is null or f.owner_user_id = %(owner)s::uuid)
       and (%(kinds)s::text[] is null or f.kind = any(%(kinds)s::text[]))
       and (%(q)s::text is null
            or strpos(lower(concat_ws(' ', p.first_name, p.last_name) collate "sv-SE-x-icu"),
                      lower(%(q)s::text collate "sv-SE-x-icu")) > 0
            or strpos(lower(co.name collate "sv-SE-x-icu"),
                      lower(%(q)s::text collate "sv-SE-x-icu")) > 0)
""".replace("__CONTACTABLE__", CONTACTABLE_SQL)

_QUERY = (
    "with base as ("  # noqa: S608 - fixed fragments, no input
    + _BASE
    + """),
sectioned as (
    select b.*,
           case
               when %(with_ownerless)s::boolean and not b.owner_active then 'ownerless'
               when b.due_date < %(today)s::date then 'overdue'
               when b.due_date = %(today)s::date then 'today'
               when b.due_date <= %(horizon)s::date then 'upcoming'
           end as section
      from base b
),
ranked as (
    select s.*,
           count(*) over (partition by s.section) as section_count,
           row_number() over (
               partition by s.section
               order by s.due_date,
                        coalesce(s.contact_name, s.deal_name) collate "sv-SE-x-icu" nulls last,
                        s.id
           ) as position
      from sectioned s
     where s.section is not null
),
summary as (
    select min(due_date) filter (where section is distinct from 'ownerless') as next_due
      from sectioned
)
select summary.next_due,
       r.*,
       u.display_name as owner_name,
       lc.occurred_at as last_contact_at,
       lc.channel as last_contact_channel,
       lc.source as last_contact_source,
       lc.subject as last_contact_subject,
       lc.email_message_id as last_contact_message_id,
       exists (
           select 1 from email_drafts ed
            where ed.organization_id = r.organization_id and ed.follow_up_id = r.id
              and ed.status in ('created', 'sent')
       ) as draft_opened,
       dc.id as draft_contact_id,
       dc.do_not_contact as draft_do_not_contact,
       dc.has_email as draft_has_email
  from summary
  left join ranked r
       on r.position <= case when r.section = 'overdue' then %(overdue_limit)s::int
                             else %(limit)s::int end
  left join users u on u.id = r.owner_user_id
  left join lateral (
      select e.occurred_at, e.channel, e.source, e.subject, e.email_message_id
        from outreach_events e
       where e.organization_id = r.organization_id and e.contact_id = r.contact_id
         and e.type = 'sent' and e.voided_at is null
       order by e.occurred_at desc, e.id desc
       limit 1
  ) lc on true
  -- Whom "Öppna utkast" (#92) would write to: the contact, or the deal's contact; a
  -- quote's reminder only to the quote's own Kontaktperson (#121).
  left join lateral (
      select p.id, p.do_not_contact,
             exists (select 1 from person_emails pe
                      where pe.organization_id = p.organization_id and pe.person_id = p.id
                        and pe.deleted_at is null) as has_email
        from people p
       where p.organization_id = r.organization_id
         and p.id = case when r.kind = 'quote_expiry' then r.contact_id
                         else coalesce(r.contact_id, r.deal_contact_id) end
         and p.deleted_at is null
  ) dc on true
 order by r.section, r.position
"""
)

_DUE_COUNTS = (
    "with base as ("
    + _BASE
    + """)
select count(*) filter (where due_date < %(today)s::date) as overdue,
       count(*) filter (where due_date = %(today)s::date) as today
  from base
"""
)


class _WorkingDays:
    """`working_days_between` with a cache: many rows share a due date."""

    def __init__(self, calendar: WorkingCalendar, today: date) -> None:
        self.calendar = calendar
        self.today = today
        self._cache: dict[date, int] = {}

    def since(self, day: date) -> int:
        if day >= self.today:
            return 0
        if day not in self._cache:
            self._cache[day] = self.calendar.working_days_between(day, self.today)
        return self._cache[day]


def _named(record_id: UUID | None, name: str | None) -> dict[str, str] | None:
    if record_id is None:
        return None
    return {"id": str(record_id), "name": name or ""}


def draft_state(row: Row) -> dict[str, Any]:
    """Whether "Öppna utkast" (#92) can prepare a draft for the row, and why not: the
    same order of checks as crm.follow_ups.drafts (no contact, "Kontakta inte", no
    address)."""
    reason = None
    if row["kind"] == "quote_expiry" and row["contact_id"] is None:
        # The quote has no Kontaktperson: "Välj mottagare" (#121).
        reason = "choose_recipient"
    elif row["kind"] == "quote_expiry" and row["contact_deleted"]:
        reason = "contact_deleted"
    elif row["draft_contact_id"] is None:
        reason = "no_contact"
    elif row["draft_do_not_contact"]:
        reason = "do_not_contact"
    elif not row["draft_has_email"]:
        reason = "no_email"
    return {"available": reason is None, "reason": reason}


# Outreach found in a member's mailbox: its subject is the mail's, so it follows MAIL's
# visibility rules (#80) and is read through crm.mail.repo.email_viewer.
SYNCED_SOURCES = ("graph", "imap", "gmail")


def synced_message_id(source: str | None, message_id: UUID | None) -> UUID | None:
    """The synced message whose subject an outreach event shows, if any."""
    return message_id if source in SYNCED_SOURCES else None


def visible_subject(
    source: str | None,
    subject: str | None,
    message_id: UUID | None,
    viewer_subjects: dict[UUID, str | None],
) -> str | None:
    """The subject an outreach event shows this viewer (#384): what a member typed when
    logging it by hand, a synced mail's subject as its share level allows, else none.
    `outreach_events.subject` of a synced event is a copy of the mail's subject line, so
    it is never shown as it is."""
    if source == "manual":
        return subject
    message = synced_message_id(source, message_id)
    if message is None:
        return None
    return viewer_subjects.get(message)


def _row_out(
    row: Row,
    working: _WorkingDays,
    timezone: str,
    follow_up_out: Any,
    viewer_subjects: dict[UUID, str | None],
) -> dict[str, Any]:
    owner_name = row["owner_name"] or ""
    last_contact = None
    if row["last_contact_at"] is not None:
        occurred: datetime = row["last_contact_at"]
        channel = row["last_contact_channel"]
        last_contact = {
            "occurred_at": occurred.isoformat(),
            "channel": channel,
            "working_days_ago": working.since(to_org_local_date(occurred, timezone)),
            # "Senast kontaktad: ... · E-post · ”{ämne}”": only an email's subject; a
            # logged call's note stays in the side panel.
            "subject": (
                visible_subject(
                    row["last_contact_source"],
                    row["last_contact_subject"],
                    row["last_contact_message_id"],
                    viewer_subjects,
                )
                if channel == "email"
                else None
            ),
        }
    attempts = None
    if row["kind"] == "final_review":
        attempts = max((row["attempt_number"] or 1) - 1, 1)
    quote = None
    if row["quote_id"] is not None:
        # "Offerten går ut {datum}" (#121).
        quote = {
            "id": str(row["quote_id"]),
            "quote_number": row["quote_number"],
            "title": row["quote_title"],
            "valid_until": row["quote_valid_until"].isoformat(),
            "contact_deleted": bool(row["contact_deleted"]),
        }
    contact_shown = row["contact_id"] if not row["contact_deleted"] else None
    return {
        "follow_up": follow_up_out(row),
        "contact": _named(contact_shown, row["contact_name"]),
        "quote": quote,
        "company": _named(row["display_company_id"], row["company_name"]),
        "deal": _named(row["deal_id"], row["deal_name"]),
        "owner": {
            "user_id": str(row["owner_user_id"]),
            "name": owner_name,
            "initials": initials(owner_name),
            "active": bool(row["owner_active"]),
        },
        "overdue_working_days": working.since(row["due_date"]),
        "last_contact": last_contact,
        "draft_opened": bool(row["draft_opened"]),
        "draft": draft_state(row),
        "attempts": attempts,
    }


async def load_queue(
    conn: Connection, ctx: OrgContext, queue_filter: QueueFilter, follow_up_out: Any
) -> dict[str, Any]:
    """The queue in the caller's transaction for its organization. `follow_up_out` renders
    the follow-up itself exactly like the single-row actions (crm.api.follow_up_actions)."""
    org_id = ctx.org.id
    org_calendar = await engine.org_calendar_at(conn, org_id, clock.now())
    calendar = org_calendar.calendar
    today = to_org_local_date(clock.now(), org_calendar.timezone)
    horizon = calendar.add_working_days(today, UPCOMING_WORKING_DAYS)
    rules = (await get_follow_up_settings(conn, org_id)).rules
    everybody = queue_filter.owner == "all"
    q = " ".join(queue_filter.q.split()) or None
    cur = await conn.execute(
        _QUERY,
        {
            "org_id": org_id,
            "owner_roles": OWNER_ROLES,
            "owner": None if everybody else queue_filter.owner,
            "kinds": KINDS[queue_filter.kind],
            "q": q,
            "with_ownerless": everybody,
            "today": today,
            "horizon": horizon,
            "overdue_limit": HARD_LIMIT if queue_filter.full_overdue else SECTION_LIMIT,
            "limit": HARD_LIMIT,
        },
    )
    rows = await cur.fetchall()
    shown_emails = [
        synced_message_id(r["last_contact_source"], r["last_contact_message_id"])
        for r in rows
        if r["section"] is not None and r["last_contact_channel"] == "email"
    ]
    viewer_subjects = await email_viewer.subjects_for_viewer(
        conn, org_id, ctx.user.id, (m for m in shown_emails if m is not None)
    )
    next_due: date | None = rows[0]["next_due"] if rows else None
    working = _WorkingDays(calendar, today)
    by_section: dict[str, list[Row]] = {}
    counts: dict[str, int] = {}
    for row in rows:
        if row["section"] is None:
            continue
        by_section.setdefault(row["section"], []).append(row)
        counts[row["section"]] = row["section_count"]
    sections = []
    for section in SECTIONS:
        if section.only_for_all and not everybody:
            continue
        if section.tasks:
            if queue_filter.tasks:
                shown = await open_tasks(conn, ctx, queue_filter, today)
                sections.append(
                    {
                        "key": section.key,
                        "count": len(shown),
                        "has_more": False,
                        "rows": [],
                        "tasks": shown,
                    }
                )
            continue
        section_rows = by_section.get(section.key, [])
        count = counts.get(section.key, 0)
        sections.append(
            {
                "key": section.key,
                "count": count,
                "has_more": count > len(section_rows),
                "rows": [
                    _row_out(r, working, org_calendar.timezone, follow_up_out, viewer_subjects)
                    for r in section_rows
                ],
            }
        )
    return {
        "today": today.isoformat(),
        "next_due_date": next_due.isoformat() if next_due else None,
        "max_attempts": rules.max_attempts,
        "sections": sections,
    }


@dataclass(frozen=True)
class DueCounts:
    overdue: int
    today: int

    @property
    def total(self) -> int:
        return self.overdue + self.today


async def due_counts(
    conn: Connection,
    org_id: UUID,
    owner_user_id: UUID,
    today: date,
    *,
    kinds: list[str] | None = None,
) -> DueCounts:
    """One member's Försenade and Idag counts, exactly as their queue ("Mina", no search)
    counts them: the sidebar badge and the daily summary of #96. `kinds` narrows it, e.g.
    to the final-review rows."""
    cur = await conn.execute(
        _DUE_COUNTS,
        {
            "org_id": org_id,
            "owner_roles": OWNER_ROLES,
            "owner": owner_user_id,
            "kinds": kinds,
            "q": None,
            "today": today,
        },
    )
    row = await cur.fetchone()
    if row is None:  # an aggregate always returns a row
        raise RuntimeError("due_counts returned no row")
    return DueCounts(overdue=row["overdue"], today=row["today"])


# --- the side panel -------------------------------------------------------------------------

RECENT_OUTREACH = 3


async def open_tasks(
    conn: Connection, ctx: OrgContext, queue_filter: QueueFilter, today: date
) -> list[dict[str, Any]]:
    """The tasks section (#95): open tasks due on or before `today`, of the owner filter
    ("all": everybody's, unassigned ones included), earliest due first. `q` matches the
    title and the names of the linked records, case-insensitive."""
    assignee = None if queue_filter.owner == "all" else queue_filter.owner
    rows = await kunder_tasks.list_open_tasks(
        conn, ctx, assignee_user_id=assignee, due_on_or_before=today
    )
    shown = await kunder_tasks.present(conn, ctx, rows[:HARD_LIMIT])
    q = " ".join(queue_filter.q.split()).casefold()
    if not q:
        return shown
    return [
        task
        for task in shown
        if q in task["title"].casefold()
        or any(q in (link["name"] or "").casefold() for link in task["links"])
    ]


async def contact_summary(
    conn: Connection, org_id: UUID, viewer_user_id: UUID, contact_id: UUID
) -> dict[str, Any] | None:
    """The side panel of a row: the contact and its last outreach, with each event's
    subject as `viewer_user_id` may see it. None for a contact that is not this
    organization's or is in the Papperskorg."""
    cur = await conn.execute(
        "select p.id, nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), '') as name,"
        " p.job_title, coalesce(fo.label, p.outreach_status) as outreach_status,"
        " coalesce(p.phone, p.mobile_phone) as phone,"
        " co.id as company_id, co.name as company_name,"
        " (select e.email from person_emails e where e.organization_id = p.organization_id"
        "   and e.person_id = p.id and e.deleted_at is null"
        "   order by e.is_primary desc, e.created_at, e.id limit 1) as email"
        " from people p"
        " left join companies co on co.organization_id = p.organization_id"
        "  and co.id = p.company_id and co.deleted_at is null"
        # The status as the organization names it ("Kontaktad"), not its code.
        " left join field_options fo on fo.organization_id = p.organization_id"
        "  and fo.object_type = 'person' and fo.field_key = 'outreach_status'"
        "  and fo.value = p.outreach_status and fo.deleted_at is null"
        " where p.organization_id = %s and p.id = %s and p.deleted_at is null",
        (org_id, contact_id),
    )
    person = await cur.fetchone()
    if person is None:
        return None
    cur = await conn.execute(
        "select id, type, channel, occurred_at, source, subject, email_message_id"
        " from outreach_events"
        " where organization_id = %s and contact_id = %s and voided_at is null"
        " order by occurred_at desc, id desc limit %s",
        (org_id, contact_id, RECENT_OUTREACH),
    )
    events = await cur.fetchall()
    synced = [synced_message_id(e["source"], e["email_message_id"]) for e in events]
    viewer_subjects = await email_viewer.subjects_for_viewer(
        conn, org_id, viewer_user_id, (m for m in synced if m is not None)
    )
    return {
        "contact": {
            "id": str(person["id"]),
            "name": person["name"] or person["email"] or "",
            "title": person["job_title"],
            "company": _named(person["company_id"], person["company_name"]),
            "email": person["email"],
            "phone": person["phone"],
            "status": person["outreach_status"],
        },
        "outreach": [
            {
                "id": str(e["id"]),
                "type": e["type"],
                "channel": e["channel"],
                "occurred_at": e["occurred_at"].isoformat(),
                # "manual": a member logged it by hand ("Loggat", never "Skickat", R1).
                "source": e["source"],
                # A synced mail's subject follows MAIL's visibility rules (#80); what a
                # member typed when logging by hand (a call's note too) does not.
                "subject": visible_subject(
                    e["source"], e["subject"], e["email_message_id"], viewer_subjects
                ),
            }
            for e in events
        ],
    }
