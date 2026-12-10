"""Tasks (Uppgifter, #41): manual to-dos on companies, contacts and deals.

- The default assignee is the creator; an assignee must be an active member who can edit.
- Completing sets status `done`, `completed_at` and `completed_by_user_id`; reopening
  clears them and sets `todo`.
- Links work like notes (#40): unlinking soft-deletes the link row, relinking restores it.
- `list_open_tasks` is the only read path for other epics (FUP queue, notifications,
  Översikt), so they do not depend on the table layout.
- Domain events (`crm.kunder.events`, #94), emitted in the changing transaction:
  `TaskAssigned` when someone makes another member the assignee (on create or by
  reassigning; assigning a task to yourself emits nothing) and `TaskCompleted` when the
  status becomes done.
"""

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core import clock
from crm.core.errors import ApiError
from crm.entities import soft_delete as trash
from crm.entities.ownership import can_own_records
from crm.kunder.conflicts import FieldChange, update_fields
from crm.kunder.events import (
    TaskAssigned,
    TaskCompleted,
    emit_task_assigned,
    emit_task_completed,
)
from crm.kunder.task_entity import LINK_COLUMNS, STATUSES, local_date, task_due_bucket
from crm.privacy.activity import touch_contact_activity
from crm.records.filters import org_zone
from crm.tenant.context import OrgContext
from crm.tenant.scoped import fetch_one_scoped, insert_scoped
from crm.tenant.tx import Connection

TABLE = "tasks"
TARGET_TABLES = {"company": "companies", "person": "people", "deal": "deals"}
EDITABLE = ("title", "description", "due_date", "status", "assignee_user_id")


async def _assigned(
    conn: Connection, ctx: OrgContext, task_id: UUID, old: UUID | None, new: UUID | None
) -> None:
    """Emit `TaskAssigned` unless nothing changed or the actor assigned it to themselves."""
    if new is None or new == old or new == ctx.user.id:
        return
    await emit_task_assigned(conn, ctx, TaskAssigned(ctx.org.id, task_id, old, new, ctx.user.id))


async def _completed(conn: Connection, ctx: OrgContext, task: Mapping[str, Any]) -> None:
    await emit_task_completed(
        conn, ctx, TaskCompleted(ctx.org.id, task["id"], task["assignee_user_id"], ctx.user.id)
    )


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def local_today(ctx: OrgContext) -> date:
    return local_date(clock.now(), org_zone(ctx))


async def _clean(conn: Connection, ctx: OrgContext, values: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field, value in values.items():
        if field == "title":
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 200:
                raise invalid("title")
            out["title"] = value.strip()
        elif field == "description":
            if value is not None and (not isinstance(value, str) or len(value) > 10_000):
                raise invalid("description")
            out["description"] = (value or "").strip() or None
        elif field == "due_date":
            if value is None or value == "":
                out["due_date"] = None
            elif isinstance(value, date):
                out["due_date"] = value
            else:
                try:
                    out["due_date"] = date.fromisoformat(str(value))
                except ValueError:
                    raise invalid("due_date") from None
        elif field == "status":
            if value not in STATUSES:
                raise invalid("status")
            out["status"] = value
        elif field == "assignee_user_id":
            if value is None:
                out["assignee_user_id"] = None
                continue
            try:
                user = value if isinstance(value, UUID) else UUID(str(value))
            except ValueError:
                raise invalid("assignee_user_id") from None
            if not await can_own_records(conn, ctx, user):
                raise ApiError(422, "owner_not_assignable")
            out["assignee_user_id"] = user
        else:
            raise invalid(field, "unknown")
    return out


def _completion(status: str | None, current_status: str | None, ctx: OrgContext) -> dict[str, Any]:
    """The completed_* columns that go with a status change."""
    if status is None or status == current_status:
        return {}
    if status == "done":
        return {"completed_at": clock.now(), "completed_by_user_id": ctx.user.id}
    if current_status == "done":
        return {"completed_at": None, "completed_by_user_id": None}
    return {}


async def _live_target(conn: Connection, ctx: OrgContext, entity: str, target_id: UUID) -> None:
    table = TARGET_TABLES.get(entity)
    if table is None:
        raise invalid("entity_type")
    cur = await conn.execute(
        sql.SQL(
            "select 1 from {} where organization_id = %s and id = %s and deleted_at is null"
        ).format(sql.Identifier(table)),
        (ctx.org.id, target_id),
    )
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")


async def live_task(conn: Connection, ctx: OrgContext, task_id: UUID) -> dict[str, Any]:
    row = await fetch_one_scoped(conn, ctx, TABLE, task_id)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def set_link(
    conn: Connection, ctx: OrgContext, task_id: UUID, entity: str, target_id: UUID
) -> UUID:
    """Link the task to a record (restoring an earlier removed link); returns the link id."""
    column = LINK_COLUMNS.get(entity)
    if column is None:
        raise invalid("entity_type")
    await _live_target(conn, ctx, entity, target_id)
    if entity == "person":
        await touch_contact_activity(conn, ctx.org.id, target_id)
    names = {"column": sql.Identifier(column)}
    cur = await conn.execute(
        sql.SQL(
            "select id from task_links where organization_id = %s and task_id = %s"
            " and {column} = %s and deleted_at is null"
        ).format(**names),
        (ctx.org.id, task_id, target_id),
    )
    row = await cur.fetchone()
    if row is not None:
        return row["id"]
    cur = await conn.execute(
        sql.SQL(
            "update task_links set deleted_at = null, deleted_by_user_id = null,"
            " updated_by_user_id = %s where id = (select id from task_links"
            " where organization_id = %s and task_id = %s and {column} = %s"
            " and deleted_at is not null order by deleted_at desc limit 1) returning id"
        ).format(**names),
        (ctx.user.id, ctx.org.id, task_id, target_id),
    )
    row = await cur.fetchone()
    if row is not None:
        return row["id"]
    inserted = await insert_scoped(conn, ctx, "task_links", {"task_id": task_id, column: target_id})
    return inserted["id"]


async def remove_link(conn: Connection, ctx: OrgContext, task_id: UUID, link_id: UUID) -> None:
    await live_task(conn, ctx, task_id)
    cur = await conn.execute(
        "update task_links set deleted_at = now(), deleted_by_user_id = %s, updated_by_user_id = %s"
        " where organization_id = %s and task_id = %s and id = %s and deleted_at is null",
        (ctx.user.id, ctx.user.id, ctx.org.id, task_id, link_id),
    )
    if not cur.rowcount:
        raise ApiError(404, "not_found")


async def create_task(
    conn: Connection,
    ctx: OrgContext,
    values: Mapping[str, Any],
    links: Sequence[tuple[str, UUID]],
) -> dict[str, Any]:
    if "title" not in values:
        raise invalid("title", "required")
    cleaned = await _clean(conn, ctx, values)
    if "assignee_user_id" not in values:
        if not await can_own_records(conn, ctx, ctx.user.id):
            raise ApiError(422, "owner_not_assignable")
        cleaned["assignee_user_id"] = ctx.user.id
    cleaned.update(_completion(cleaned.get("status"), "todo", ctx))
    row = dict(await insert_scoped(conn, ctx, TABLE, cleaned))
    for entity, target_id in dict.fromkeys(links):
        await set_link(conn, ctx, row["id"], entity, target_id)
    await _assigned(conn, ctx, row["id"], None, row["assignee_user_id"])
    if row["status"] == "done":
        await _completed(conn, ctx, row)
    return row


async def update_task(
    conn: Connection,
    ctx: OrgContext,
    task_id: UUID,
    changes: Sequence[tuple[str, Any, Any]],
) -> dict[str, Any]:
    """Inline edit through update_fields (#35): `(field, expected, value)` per field, so two
    members editing different fields never conflict."""
    current = await live_task(conn, ctx, task_id)
    cleaned = await _clean(conn, ctx, {field: value for field, _, value in changes})
    field_changes = [FieldChange(field, expected, cleaned[field]) for field, expected, _ in changes]
    completion = _completion(cleaned.get("status"), current["status"], ctx)
    for field, value in completion.items():
        field_changes.append(FieldChange(field, current[field], value))
    row = await update_fields(conn, ctx, TABLE, task_id, field_changes)
    if "assignee_user_id" in cleaned:
        await _assigned(
            conn, ctx, task_id, current["assignee_user_id"], cleaned["assignee_user_id"]
        )
    if completion.get("completed_at") is not None:
        await _completed(conn, ctx, row)
    return row


async def set_done(conn: Connection, ctx: OrgContext, task_id: UUID, done: bool) -> dict[str, Any]:
    """Slutför (done) or Återöppna (todo); repeating it changes nothing."""
    current = await live_task(conn, ctx, task_id)
    status = "done" if done else "todo"
    if (current["status"] == "done") == done:
        return current
    changes = [FieldChange("status", current["status"], status)]
    for field, value in _completion(status, current["status"], ctx).items():
        changes.append(FieldChange(field, current[field], value))
    row = await update_fields(conn, ctx, TABLE, task_id, changes)
    if done:
        await _completed(conn, ctx, row)
    return row


async def delete_task(conn: Connection, ctx: OrgContext, task_id: UUID) -> None:
    if not await trash.soft_delete(conn, ctx, "task", [task_id]):
        raise ApiError(404, "not_found")


async def restore_task(conn: Connection, ctx: OrgContext, task_id: UUID) -> None:
    result = await trash.restore(conn, ctx, "task", [task_id])
    if task_id in result.restored:
        return
    failure = result.failed.get(task_id)
    if failure is None:
        raise ApiError(404, "not_found")
    raise ApiError(403 if failure.get("code") == "forbidden" else 409, str(failure.get("code")))


# --- reads ------------------------------------------------------------------------------


async def _links(conn: Connection, ctx: OrgContext, ids: list[UUID]) -> dict[UUID, list[dict]]:
    cur = await conn.execute(
        "select l.id, l.task_id, l.company_id, l.person_id, l.deal_id,"
        " coalesce(c.name, nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), ''),"
        " d.name) as name,"
        " coalesce(c.deleted_at, p.deleted_at, d.deleted_at) is not null as deleted"
        " from task_links l"
        " left join companies c on c.id = l.company_id and c.organization_id = l.organization_id"
        " left join people p on p.id = l.person_id and p.organization_id = l.organization_id"
        " left join deals d on d.id = l.deal_id and d.organization_id = l.organization_id"
        " where l.organization_id = %s and l.task_id = any(%s) and l.deleted_at is null"
        " order by l.created_at",
        (ctx.org.id, ids),
    )
    links: dict[UUID, list[dict]] = {}
    for link in await cur.fetchall():
        entity = next(e for e, column in LINK_COLUMNS.items() if link[column])
        links.setdefault(link["task_id"], []).append(
            {
                "id": str(link["id"]),
                "entity_type": entity,
                "record_id": str(link[LINK_COLUMNS[entity]]),
                "name": link["name"],
                "deleted": link["deleted"],
            }
        )
    return links


async def present(
    conn: Connection, ctx: OrgContext, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    ids = [row["id"] for row in rows]
    links = await _links(conn, ctx, ids)
    users = {row["assignee_user_id"] for row in rows if row["assignee_user_id"]}
    cur = await conn.execute(
        "select u.id, u.display_name, m.status from users u left join memberships m"
        " on m.user_id = u.id and m.organization_id = %s where u.id = any(%s)",
        (ctx.org.id, list(users)),
    )
    people = {
        r["id"]: {"id": str(r["id"]), "name": r["display_name"], "active": r["status"] == "active"}
        for r in await cur.fetchall()
    }
    today = local_today(ctx)
    return [
        {
            "id": str(row["id"]),
            "title": row["title"],
            "description": row["description"],
            "due_date": row["due_date"].isoformat() if row["due_date"] else None,
            "status": row["status"],
            "bucket": task_due_bucket(row, today),
            "assignee_user_id": str(row["assignee_user_id"]) if row["assignee_user_id"] else None,
            "assignee": people.get(row["assignee_user_id"]),
            "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
            "links": links.get(row["id"], []),
            "created_at": row["created_at"].isoformat(),
            "updated_at": row["updated_at"].isoformat(),
        }
        for row in rows
    ]


async def list_open_tasks(
    conn: Connection,
    ctx: OrgContext,
    *,
    assignee_user_id: UUID | None = None,
    due_on_or_before: date | None = None,
) -> list[dict[str, Any]]:
    """Open (not done, not deleted) tasks of this organization, earliest due first.

    The only read path for other epics (FUP queue, notifications, Översikt)."""
    return await open_tasks_of_org(
        conn, ctx.org.id, assignee_user_id=assignee_user_id, due_on_or_before=due_on_or_before
    )


async def open_tasks_of_org(
    conn: Connection,
    org_id: UUID,
    *,
    assignee_user_id: UUID | None = None,
    due_on_or_before: date | None = None,
) -> list[dict[str, Any]]:
    """`list_open_tasks` for a background job, which has an organization but no member
    context (the daily notifications of #96)."""
    cur = await conn.execute(
        "select * from tasks where organization_id = %(org)s and deleted_at is null"
        " and status <> 'done'"
        " and (%(assignee)s::uuid is null or assignee_user_id = %(assignee)s)"
        " and (%(due)s::date is null or due_date <= %(due)s)"
        " order by due_date nulls last, created_at, id",
        {"org": org_id, "assignee": assignee_user_id, "due": due_on_or_before},
    )
    return [dict(row) for row in await cur.fetchall()]


async def list_tasks(
    conn: Connection,
    ctx: OrgContext,
    *,
    target: tuple[str, UUID] | None,
    assignee: str,
    status: str | None,
    done_days: int | None = None,
) -> list[dict[str, Any]]:
    """The record tab (`target`) or Uppgifter (`assignee` me | all | inactive).

    `done_days` keeps only the done tasks completed in the last N days (the Klara group
    shows 30); open tasks are not affected by it."""
    clauses = [sql.SQL("t.organization_id = %(org)s and t.deleted_at is null")]
    params: dict[str, Any] = {"org": ctx.org.id, "me": ctx.user.id}
    if target is not None:
        column = LINK_COLUMNS.get(target[0])
        if column is None:
            raise invalid("entity_type")
        clauses.append(
            sql.SQL(
                "exists (select 1 from task_links l where l.organization_id = t.organization_id"
                " and l.task_id = t.id and l.deleted_at is null and l.{} = %(target)s)"
            ).format(sql.Identifier(column))
        )
        params["target"] = target[1]
    if assignee == "me":
        clauses.append(sql.SQL("t.assignee_user_id = %(me)s"))
    elif assignee == "inactive":
        clauses.append(
            sql.SQL(
                "(t.assignee_user_id is null or not exists (select 1 from memberships m"
                " where m.organization_id = t.organization_id and m.user_id = t.assignee_user_id"
                " and m.status = 'active'))"
            )
        )
    if status == "open":
        clauses.append(sql.SQL("t.status <> 'done'"))
    elif status == "done":
        clauses.append(sql.SQL("t.status = 'done'"))
    if done_days is not None:
        clauses.append(sql.SQL("(t.status <> 'done' or t.completed_at >= %(done_since)s)"))
        params["done_since"] = clock.now() - timedelta(days=done_days)
    query = sql.SQL(
        "select t.* from tasks t where {} order by (t.status = 'done'),"
        " t.due_date nulls last, t.created_at desc, t.id limit 500"
    ).format(sql.SQL(" and ").join(clauses))
    cur = await conn.execute(query, params)
    return await present(conn, ctx, [dict(row) for row in await cur.fetchall()])
