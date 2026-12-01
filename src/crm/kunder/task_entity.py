"""Tasks in the registry and on timelines (#41).

- Entity `task` (Uppgift), ownable through `assignee_user_id` (Ansvarig), so the
  Överlämning (#31) moves open tasks; done tasks stay with whoever did them.
- Entity `task_link`.
- Timeline source `task` on every linked record: "Anna skapade uppgiften {titel}" at the
  task's created_at and "Anna slutförde uppgiften {titel}" at its completed_at. The task's
  own field changes are in its history.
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


# Created and completed events of the tasks linked to the record. The completed event's
# id is derived from the task's, so both keep distinct, stable timeline ids.
_EVENTS = sql.SQL("""
select * from (
    select t.id as task_id, t.id as event_id, 'created' as event, t.created_at as at,
           t.created_by_user_id as actor, t.title
      from tasks t
    union all
    select t.id, md5(t.id::text || ':completed')::uuid, 'completed', t.completed_at,
           t.completed_by_user_id, t.title
      from tasks t where t.completed_at is not null
) e
where e.task_id in (
    select l.task_id from task_links l join tasks t
        on t.id = l.task_id and t.organization_id = l.organization_id
     where l.organization_id = %s and l.{column} = %s and l.deleted_at is null
       and t.deleted_at is null
)
""")


async def load_tasks(query: SourceQuery) -> list[TimelineItem]:
    column = LINK_COLUMNS.get(query.entity_type)
    if column is None:
        return []
    params: list[Any] = [query.organization_id, query.entity_id]
    statement = _EVENTS.format(column=sql.Identifier(column))
    if query.before is not None:
        statement += sql.SQL(" and (e.at, e.event_id) < (%s, %s)")
        params += list(query.before)
    statement += sql.SQL(" order by e.at desc, e.event_id desc limit %s")
    params.append(query.limit)
    cur = await query.conn.execute(statement, params)
    return [
        TimelineItem(
            kind="task",
            id=row["event_id"],
            occurred_at=row["at"],
            actor_type="user" if row["actor"] else "system",
            actor_user_id=row["actor"],
            source="ui",
            payload={"task_id": str(row["task_id"]), "event": row["event"], "title": row["title"]},
        )
        for row in await cur.fetchall()
    ]


register_timeline_source("task", load_tasks)
