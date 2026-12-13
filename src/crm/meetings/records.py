"""Meetings on records (#127): timeline kind `meeting` and "Kommande möten".

- Kontaktperson: meetings with the contact.
- Företag: meetings with any of its contacts.
- Affär: meetings with the deal's contact person or its company's contacts; an open deal
  shows them all, a closed deal those until it closed.

A meeting several members synced is one item per iCalUId (each occurrence of a series has
its own), listing every member who has it; its subject shows when at least one copy
shares it ("Möte" otherwise). Cancelled meetings stay ("Inställt möte"); soft-deleted
copies disappear, and a restore brings them back.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from crm.core import clock
from crm.tenant.tx import Connection
from crm.timeline.service import resolve_users
from crm.timeline.sources import SourceQuery, TimelineItem, register_timeline_source

KIND = "meeting"
RECORD_TYPES = ("person", "company", "deal")
RecordType = Literal["person", "company", "deal"]
UPCOMING_LIMIT = 5


async def scope(
    conn: Connection, org_id: UUID, entity_type: str, entity_id: UUID
) -> tuple[list[UUID], datetime | None]:
    """The contacts whose meetings the record shows, and the deal's close (or None)."""
    if entity_type == "person":
        return [entity_id], None
    if entity_type == "company":
        cur = await conn.execute(
            "select id from people where organization_id = %s and company_id = %s",
            (org_id, entity_id),
        )
        return [row["id"] for row in await cur.fetchall()], None
    cur = await conn.execute(
        "select company_id, primary_contact_id, closed_at from deals"
        " where organization_id = %s and id = %s",
        (org_id, entity_id),
    )
    deal = await cur.fetchone()
    if deal is None:
        return [], None
    people = [deal["primary_contact_id"]] if deal["primary_contact_id"] else []
    if deal["company_id"] is not None:
        cur = await conn.execute(
            "select id from people where organization_id = %s and company_id = %s",
            (org_id, deal["company_id"]),
        )
        people += [row["id"] for row in await cur.fetchall()]
    return people, deal["closed_at"]


# One row per meeting: the copies of all members, grouped by iCalUId.
_MEETINGS = """
with matched as (
    select distinct e.id
    from calendar_events e
    join calendar_event_participants p
      on p.organization_id = e.organization_id and p.event_id = e.id and p.deleted_at is null
    where e.organization_id = %(org)s and e.deleted_at is null
      and p.person_id = any(%(people)s)
), copies as (
    select e.*, coalesce(e.ical_uid, e.id::text) as meeting_key,
           (select l.user_id from mail_account_org_links l
             where l.organization_id = e.organization_id and l.mail_account_id = e.mail_account_id
             order by l.created_at desc limit 1) as owner_id
    from calendar_events e where e.id in (select id from matched)
)
select meeting_key,
       (array_agg(id order by created_at, id))[1] as id,
       min(starts_at) as starts_at,
       max(ends_at) as ends_at,
       bool_or(is_all_day) as is_all_day,
       bool_and(is_cancelled) as is_cancelled,
       bool_or(is_online_meeting) as is_online_meeting,
       bool_or(series_master_id is not null) as recurring,
       (array_agg(series_master_id order by created_at)
            filter (where series_master_id is not null))[1] as series,
       (array_agg(subject order by created_at) filter (where subject is not null))[1] as subject,
       array_agg(distinct owner_id) filter (where owner_id is not null) as owners,
       array_agg(id) as copy_ids
from copies
group by meeting_key
"""


async def _members(conn: Connection, org_id: UUID, rows: list[dict[str, Any]]) -> None:
    """Each meeting's members: who synced it, and members among its participants."""
    copy_ids = [copy for row in rows for copy in row["copy_ids"]]
    attending: dict[UUID, set[UUID]] = {}
    if copy_ids:
        cur = await conn.execute(
            "select event_id, user_id from calendar_event_participants"
            " where organization_id = %s and event_id = any(%s) and user_id is not null"
            " and deleted_at is null",
            (org_id, copy_ids),
        )
        for found in await cur.fetchall():
            attending.setdefault(found["event_id"], set()).add(found["user_id"])
    ids: set[UUID] = set()
    for row in rows:
        members = set(row["owners"] or [])
        for copy in row["copy_ids"]:
            members |= attending.get(copy, set())
        row["member_ids"] = members
        ids |= members
    users = await resolve_users(conn, org_id, ids)
    for row in rows:
        row["members"] = sorted(
            (
                {"id": str(user_id), "name": users.get(user_id, {}).get("name")}
                for user_id in row.pop("member_ids")
            ),
            key=lambda m: (m["name"] or "", m["id"]),
        )


def present(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "subject": row["subject"],
        "starts_at": row["starts_at"].isoformat(),
        "ends_at": row["ends_at"].isoformat(),
        "is_all_day": row["is_all_day"],
        "is_cancelled": row["is_cancelled"],
        "is_online_meeting": row["is_online_meeting"],
        "recurring": row["recurring"],
        "members": row["members"],
    }


async def _rows(
    conn: Connection, org_id: UUID, entity_type: str, entity_id: UUID, where: str, params: dict
) -> list[dict[str, Any]]:
    people, closed_at = await scope(conn, org_id, entity_type, entity_id)
    if not people:
        return []
    conditions = [where] if where else []
    if closed_at is not None:
        conditions.append("starts_at <= %(closed_at)s")
    query = f"select * from ({_MEETINGS}) m"  # noqa: S608 - fixed SQL and conditions
    if conditions:
        query += " where " + " and ".join(conditions)
    cur = await conn.execute(
        query + " order by starts_at desc, id desc limit %(limit)s",
        {"org": org_id, "people": people, "closed_at": closed_at, **params},
    )
    return [dict(row) for row in await cur.fetchall()]


async def upcoming(
    conn: Connection, org_id: UUID, entity_type: str, entity_id: UUID, limit: int = UPCOMING_LIMIT
) -> list[dict[str, Any]]:
    """The next meetings, soonest first; a series shows only its next occurrence."""
    rows = await _rows(
        conn,
        org_id,
        entity_type,
        entity_id,
        "ends_at >= %(now)s",
        {"now": clock.now(), "limit": 200},
    )
    rows.sort(key=lambda r: (r["starts_at"], str(r["id"])))
    seen_series: set[str] = set()
    chosen: list[dict[str, Any]] = []
    for row in rows:
        if row["series"]:
            if row["series"] in seen_series:
                continue
            seen_series.add(row["series"])
        chosen.append(row)
        if len(chosen) >= limit:
            break
    await _members(conn, org_id, chosen)
    return [present(row) for row in chosen]


async def load_meeting_entries(query: SourceQuery) -> list[TimelineItem]:
    if query.entity_type not in RECORD_TYPES:
        return []
    where, params = "", {"limit": query.limit}
    if query.before is not None:
        where = "(starts_at, id) < (%(before_at)s, %(before_id)s)"
        params |= {"before_at": query.before[0], "before_id": query.before[1]}
    rows = await _rows(
        query.conn, query.organization_id, query.entity_type, query.entity_id, where, params
    )
    await _members(query.conn, query.organization_id, rows)
    return [
        TimelineItem(
            kind=KIND,
            id=row["id"],
            occurred_at=row["starts_at"],
            actor_type="system",
            actor_user_id=None,
            source="email-sync",
            payload=present(row),
        )
        for row in rows
    ]


register_timeline_source(KIND, load_meeting_entries)
