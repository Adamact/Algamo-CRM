"""Per-field edit conflicts (#35).

Inline edits send each changed field with the value the user saw:

    await update_fields(conn, ctx, "companies", company_id, [
        FieldChange("phone", expected="08-4650 04 17", new="08-4650 04 99"),
    ])

The row is locked and only the changed fields are compared, so two members editing
different fields of one record both succeed, while a second edit of the same field gets
409 `record_conflict` with `{field, current_value, changed_by}`
("Posten har ändrats av {namn}. Ladda om …"). Full-form saves keep using
`expected_updated_at` (crm.tenant.scoped).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")
# Set by the system, never through an edit.
PROTECTED = frozenset(
    {
        "id",
        "organization_id",
        "created_at",
        "created_by_user_id",
        "updated_at",
        "updated_by_user_id",
        "deleted_at",
        "deleted_by_user_id",
    }
)


@dataclass(frozen=True)
class FieldChange:
    field: str
    expected: Any
    new: Any


class ConflictError(ApiError):
    def __init__(self, field: str, current_value: Any, changed_by: str | None) -> None:
        super().__init__(
            409,
            "record_conflict",
            details={"field": field, "current_value": current_value, "changed_by": changed_by},
        )
        self.field = field


def comparable(value: Any) -> Any:
    """A JSON-safe form in which equal stored and submitted values compare equal."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, int | float | Decimal):
        return format(Decimal(str(value)).normalize(), "f")
    if isinstance(value, list | tuple):
        return [comparable(item) for item in value]
    if isinstance(value, dict):
        return {key: comparable(item) for key, item in value.items()}
    return value


def _same(current: Any, expected: Any) -> bool:
    numeric = isinstance(current, int | float | Decimal) and not isinstance(current, bool)
    if numeric and isinstance(expected, str):
        try:
            expected = Decimal(expected)
        except InvalidOperation:
            return False
    if isinstance(current, date | datetime) and isinstance(expected, str):
        try:
            parsed = type(current).fromisoformat(expected)
        except ValueError:
            return False
        return parsed == current
    return comparable(current) == comparable(expected)


async def update_fields(
    conn: Connection,
    ctx: OrgContext,
    table: str,
    record_id: UUID,
    changes: Sequence[FieldChange],
) -> dict[str, Any]:
    """Apply `changes` to one live record unless a changed field moved on; returns the row."""
    if not changes:
        raise ApiError(422, "no_changes")
    for change in changes:
        if not _IDENTIFIER.fullmatch(change.field) or change.field in PROTECTED:
            raise ApiError(422, "invalid_field", details={"field": change.field})
    entity = REGISTRY.by_table(table)
    live = (
        sql.SQL(" and deleted_at is null")
        if entity is None or entity.soft_deletable
        else sql.SQL("")
    )
    fields = [sql.Identifier(change.field) for change in changes]
    cur = await conn.execute(
        sql.SQL(
            "select {fields}, updated_by_user_id from {table}"
            " where organization_id = %s and id = %s"
        ).format(fields=sql.SQL(", ").join(fields), table=sql.Identifier(table))
        + live
        + sql.SQL(" for update"),
        (ctx.org.id, record_id),
    )
    current = await cur.fetchone()
    if current is None:
        raise ApiError(404, "not_found")
    for change in changes:
        if not _same(current[change.field], change.expected):
            raise ConflictError(
                change.field,
                comparable(current[change.field]),
                await _name(conn, current["updated_by_user_id"]),
            )
    cur = await conn.execute(
        sql.SQL(
            "update {table} set {assignments}, updated_by_user_id = %s"
            " where organization_id = %s and id = %s returning *"
        ).format(
            table=sql.Identifier(table),
            assignments=sql.SQL(", ").join(
                sql.SQL("{} = %s").format(sql.Identifier(change.field)) for change in changes
            ),
        ),
        (*(change.new for change in changes), ctx.user.id, ctx.org.id, record_id),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - locked above
    return dict(row)


async def _name(conn: Connection, user_id: UUID | None) -> str | None:
    if user_id is None:
        return None
    cur = await conn.execute("select display_name from users where id = %s", (user_id,))
    row = await cur.fetchone()
    return row["display_name"] if row else None
