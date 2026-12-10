"""Per-row choices on a planned import (#59): the "Åtgärd" override and the update diff.

    await set_action(conn, ctx, batch_id, row_id, "update", record_id)  # "Uppdatera befintlig…"
    await set_action(conn, ctx, batch_id, row_id, "auto", None)         # back to the planner
    await row_diff(conn, ctx, batch_id, row_id)  # [{field, current, new}, …] after the policy

An override sets `action_overridden`, so every later run of the planner keeps it. It
returns the batch to `draft`, as any change does, and the client runs "Analysera" again.
"""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.core.errors import ApiError
from crm.dedupe import matcher
from crm.imports import repo, staging
from crm.imports.plan_rows import OVERRIDES, STUB_PREFIX, is_plan_issue
from crm.imports.planner import Options, merged_values
from crm.imports.update_policy import field_diff
from crm.kunder.custom_fields import PREFIX as CUSTOM_PREFIX
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

_ENTITY_RECORD = {"company": "company", "contact": "person", "deal": "deal"}


async def set_action(
    conn: Connection,
    ctx: OrgContext,
    batch_id: UUID,
    row_id: UUID,
    action: str,
    record_id: UUID | None,
) -> dict[str, Any]:
    """ "Skapa ny", "Uppdatera befintlig…" (a record of the same type in the caller's own
    organization), "Hoppa över", or `auto`."""
    if action not in OVERRIDES:
        raise ApiError(422, "invalid_action")
    batch = await repo.editable_batch(conn, ctx, batch_id)
    row = await repo.row_for_update(conn, ctx, batch_id, row_id)
    if row["group_key"].startswith(STUB_PREFIX):
        # A stub is made again on every run: exclude it instead.
        raise ApiError(422, "import_stub_not_overridable")
    planned: str | None = None
    match: UUID | None = None
    reason: str | None = None
    overridden = action != "auto"
    if action == "update":
        if record_id is None:
            raise ApiError(422, "record_required")
        found = await matcher.find_records(
            conn, ctx.org.id, _ENTITY_RECORD[row["entity_type"]], [record_id]
        )
        if record_id not in found:
            raise ApiError(404, "not_found")
        planned = "restore_and_update" if found[record_id].deleted else "update"
        match, reason = record_id, "user"
    elif action in ("create", "skip"):
        planned, reason = action, "user"
    # The planner's issues of the last run no longer apply; a new run makes new ones.
    issues = [issue for issue in row["issues"] if not is_plan_issue(issue)]
    status = "excluded" if row["status"] == "excluded" else staging.status_of(issues)
    await conn.execute(
        "update import_rows set planned_action = %s, match_record_id = %s, match_reason = %s,"
        " action_overridden = %s, issues = %s, status = %s, updated_at = now()"
        " where organization_id = %s and batch_id = %s and id = %s",
        (planned, match, reason, overridden, Jsonb(issues), status, ctx.org.id, batch_id, row_id),
    )
    await repo.touch(conn, ctx, batch)
    updated = await repo.row_for_update(conn, ctx, batch_id, row_id)
    (described,) = await repo.with_match_records(conn, ctx, [updated])
    return described


_COLUMNS = {
    "company": "companies",
    "person": "people",
    "deal": "deals",
}


async def _current(
    conn: Connection, org_id: UUID, entity: str, record_id: UUID
) -> tuple[dict[str, Any], list[str]] | None:
    """The record's values keyed like staged fields, and a contact's addresses."""
    table = _COLUMNS[entity]
    cur = await conn.execute(
        f"select * from {table} where organization_id = %s and id = %s",  # noqa: S608 - fixed table
        (org_id, record_id),
    )
    record = await cur.fetchone()
    if record is None:
        return None
    values: dict[str, Any] = dict(record)
    values["owner"] = str(record["owner_user_id"]) if record.get("owner_user_id") else None
    for key, value in (record.get("custom_fields") or {}).items():
        values[f"{CUSTOM_PREFIX}{key}"] = value
    for column in ("stage_id", "company_id", "primary_contact_id"):
        if values.get(column) is not None:
            values[column] = str(values[column])
    emails: list[str] = []
    if entity == "person":
        cur = await conn.execute(
            "select email from person_emails where organization_id = %s and person_id = %s"
            " and deleted_at is null order by is_primary desc, created_at, id",
            (org_id, record_id),
        )
        emails = [row["email"] for row in await cur.fetchall()]
    return values, emails


def _jsonable(value: Any) -> Any:
    return staging.jsonable(value)


async def row_diff(
    conn: Connection, ctx: OrgContext, batch_id: UUID, row_id: UUID
) -> dict[str, Any]:
    """What an `update` / `restore_and_update` row changes on its record, field by field
    after the batch's update policy; unchanged fields are left out. The row's in-batch
    duplicates count too ("first non-empty wins")."""
    batch = await repo.batch_row(conn, ctx, batch_id)
    row = await repo.row_for_update(conn, ctx, batch_id, row_id)
    policy = Options.of(batch.get("options")).update_policy
    if row["planned_action"] not in ("update", "restore_and_update") or not row["match_record_id"]:
        return {"policy": policy, "record_id": None, "changes": []}
    cur = await conn.execute(
        "select values from import_rows where organization_id = %s and batch_id = %s"
        " and match_reason = 'in_batch' and match_record_id = %s"
        " and status not in ('excluded', 'error') order by source_id, source_row_number",
        (ctx.org.id, batch_id, row_id),
    )
    duplicates = [record["values"] for record in await cur.fetchall()]
    incoming = merged_values([row["values"], *duplicates])
    entity = _ENTITY_RECORD[row["entity_type"]]
    found = await _current(conn, ctx.org.id, entity, row["match_record_id"])
    if found is None:
        return {"policy": policy, "record_id": str(row["match_record_id"]), "changes": []}
    current, emails = found
    changes = field_diff(current, incoming, policy, current_emails=emails)
    return {
        "policy": policy,
        "record_id": str(row["match_record_id"]),
        "changes": [
            {"field": c.field, "current": _jsonable(c.current), "new": _jsonable(c.new)}
            for c in changes
        ],
    }
