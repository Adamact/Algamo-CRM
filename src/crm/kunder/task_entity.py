"""Tasks in the registry and on timelines (#41).

- Entity `task` (Uppgift), ownable through `assignee_user_id` (Ansvarig), so the
  Överlämning (#31) moves open tasks; done tasks stay with whoever did them.
- Entity `task_link`.
- Timeline source `task` on every linked record (#95): the task's events, read at read
  time from its field history (`record_events`) through the record's live `task_links`;
  nothing is copied per record. See `load_tasks`.
- `task_due_bucket(task, today)`: overdue, today, upcoming or no_date.
"""

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from psycopg import sql

from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable
from crm.timeline.sources import SourceQuery, TimelineItem, register_timeline_source

ENTITY = "task"
TABLE = "tasks"
LINK_COLUMNS = {"company": "company_id", "person": "person_id", "deal": "deal_id"}
STATUSES = ("todo", "in_progress", "done")

_F = "fields.task"

TASK = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.task",
        display_sql="title",
        href_template="/o/{org_slug}/uppgifter",
        fields={
            "title": FieldSpec(f"{_F}.title", "text", editable=True, editor="text"),
            "description": FieldSpec(f"{_F}.description", "longtext", editable=True),
            "due_date": FieldSpec(f"{_F}.due_date", "date", editable=True, editor="date"),
            "status": FieldSpec(f"{_F}.status", "select", STATUSES, editable=True),
            "assignee_user_id": FieldSpec(f"{_F}.assignee", "user", editable=True, editor="user"),
            "completed_at": FieldSpec(f"{_F}.completed_at", "date"),
            "completed_by_user_id": FieldSpec(f"{_F}.completed_by", "user"),
        },
        ownable=Ownable("assignee_user_id", handover_condition="status <> 'done'"),
        soft_deletable=True,
        generic_trash=True,
    )
)

TASK_LINK = REGISTRY.register(
    EntityType(
        entity_type="task_link",
        table="task_links",
        label_key="entities.task_link",
        display_sql="task_id::text",
        href_template="/o/{org_slug}/uppgifter",
        fields={
            "task_id": FieldSpec("fields.task_link.task", "relation", relation_to="task"),
            "company_id": FieldSpec("fields.task_link.company", "relation", relation_to="company"),
            "person_id": FieldSpec("fields.task_link.person", "relation", relation_to="person"),
            "deal_id": FieldSpec("fields.task_link.deal", "relation", relation_to="deal"),
        },
    )
)

Bucket = Literal["overdue", "today", "upcoming", "no_date"]


def local_date(instant: datetime, zone: ZoneInfo) -> date:
    """The calendar date of `instant` in the organization's time zone."""
    return instant.astimezone(zone).date()


def task_due_bucket(task: Mapping[str, Any], today: date) -> Bucket:
    """Where a task belongs on Mina uppgifter. `today` is the org's local date (Europe/
    Stockholm by default); a done task is never overdue."""
    due = task.get("due_date")
    if due is None:
        return "no_date"
    if isinstance(due, str):
        due = date.fromisoformat(due)
    if due < today:
        return "upcoming" if task.get("status") == "done" else "overdue"
    if due == today:
        return "today"
    return "upcoming"


# The task events a record's timeline shows (#95), from the history of the tasks linked to
# it (one source of truth: the task's own record_events, never a copy per record):
#
#   created, completed, reopened (out of done), due_date (changed or removed),
#   reassigned, deleted, restored     the task's events
#   linked                            the link to this record was made after the task
#                                     itself, or made again after it was removed
#                                     ("Uppgiften kopplades hit")
#
# A record sees a task's events from the moment it was (last) linked on, not the earlier
# ones: unlinking and linking again revives the old link row (crm.kunder.tasks.set_link),
# so the link time is its latest created or restored event. A link made together with the
# task (same transaction) is not a separate "linked" event.
# Deleted tasks keep their events, so "deleted" shows. Other field changes (the title,
# todo -> in progress) are in the task's own history only.
_EVENTS = sql.SQL("""
with linked as (
    select l.id as link_id, l.task_id,
           coalesce(
               (select max(r.occurred_at) from record_events r
                 where r.organization_id = %(org)s and r.entity_type = 'task_link'
                   and r.entity_id = l.id and r.action in ('created', 'restored')),
               l.created_at
           ) as linked_at
      from task_links l
     where l.organization_id = %(org)s and l.{column} = %(entity)s and l.deleted_at is null
),
events as (
    select e.id as event_id, k.task_id, e.occurred_at as at, e.actor_type,
           e.actor_user_id as actor, e.source,
           case
               when e.action in ('created', 'deleted', 'restored') then e.action
               when e.field = 'status' and e.new_value #>> '{{}}' = 'done' then 'completed'
               when e.field = 'status' and e.old_value #>> '{{}}' = 'done' then 'reopened'
               when e.field = 'due_date' then 'due_date'
               when e.field = 'assignee_user_id' then 'reassigned'
           end as event,
           case when e.field = 'due_date' then e.new_value #>> '{{}}' end as due_date,
           case when e.field = 'assignee_user_id'
                then (e.new_value #>> '{{}}')::uuid end as assignee_id
      from linked k
      join record_events e
        on e.organization_id = %(org)s and e.entity_type = 'task'
       and e.entity_id = k.task_id and e.occurred_at >= k.linked_at
    union all
    select e.id, k.task_id, e.occurred_at, e.actor_type, e.actor_user_id, e.source,
           'linked', null, null
      from linked k
      join record_events e
        on e.organization_id = %(org)s and e.entity_type = 'task_link'
       and e.entity_id = k.link_id and e.action in ('created', 'restored')
       and e.occurred_at >= k.linked_at
     where not exists (
        select 1 from record_events c
         where c.organization_id = %(org)s and c.entity_type = 'task'
           and c.entity_id = k.task_id and c.action = 'created' and c.tx_id = e.tx_id
     )
)
select ev.*, t.title, u.display_name as assignee_name
  from events ev
  join tasks t on t.organization_id = %(org)s and t.id = ev.task_id
  left join users u on u.id = ev.assignee_id
 where ev.event is not null
""")


async def load_tasks(query: SourceQuery) -> list[TimelineItem]:
    column = LINK_COLUMNS.get(query.entity_type)
    if column is None:
        return []
    params: dict[str, Any] = {"org": query.organization_id, "entity": query.entity_id}
    statement = _EVENTS.format(column=sql.Identifier(column))
    if query.before is not None:
        statement += sql.SQL(" and (ev.at, ev.event_id) < (%(at)s, %(id)s)")
        params["at"], params["id"] = query.before
    statement += sql.SQL(" order by ev.at desc, ev.event_id desc limit %(limit)s")
    params["limit"] = query.limit
    cur = await query.conn.execute(statement, params)
    return [
        TimelineItem(
            kind="task",
            id=row["event_id"],
            occurred_at=row["at"],
            actor_type=row["actor_type"],
            actor_user_id=row["actor"],
            source=row["source"],
            payload=_payload(row),
        )
        for row in await cur.fetchall()
    ]


def _payload(row: Mapping[str, Any]) -> dict[str, Any]:
    """`{task_id, event, title}`, plus `due_date` (None: removed) for a due date change and
    `assignee_user_id` / `assignee_name` (None: nobody) for a reassignment."""
    payload: dict[str, Any] = {
        "task_id": str(row["task_id"]),
        "event": row["event"],
        "title": row["title"],
    }
    if row["event"] == "due_date":
        payload["due_date"] = row["due_date"]
    elif row["event"] == "reassigned":
        assignee = row["assignee_id"]
        payload["assignee_user_id"] = str(assignee) if assignee else None
        payload["assignee_name"] = row["assignee_name"]
    return payload


register_timeline_source("task", load_tasks)
