"""Per-org select options (`field_options`, #35).

    rows = await get_options(conn, org_id, "deal", "stage")
    await assert_active_option(conn, org_id, "deal", "stage", body.stage)   # 422 otherwise

`value` is stable snake_case and never changes; `label` is org data in the org's default
locale (renamed in Inställningar, #46). Object issues seed their lists through template
parts (crm.kunder.templates) with `seed_options`, which is idempotent.

Template options are seeded with `system=True` (#134): they get a `system_key`
(`options.<object_type>.<field_key>.<value>`, or `OptionSeed.key` where one value has two
labels) and show through the translation `systemValues.<system_key>` until renamed.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID
from weakref import WeakKeyDictionary

from crm.core.errors import ApiError
from crm.tenant.tx import Connection

OBJECT_TYPES: tuple[str, ...] = ("company", "person", "deal")

_COLUMNS = "value, label, color, position, is_default, is_system, is_active, system_key"

# Read once per transaction: a list request validates many rows against the same lists.
_cache: "WeakKeyDictionary[Connection, dict[tuple[UUID, str, str], list[dict[str, Any]]]]" = (
    WeakKeyDictionary()
)


@dataclass(frozen=True)
class OptionSeed:
    value: str
    label: str
    color: str | None = None
    is_default: bool = False
    is_system: bool = False
    # The translation's last part when the same value has another label in another
    # template (`prospect`: "Prospekt", but "Möjlig kund" in Enkel); default `value`.
    key: str | None = None


def option_system_key(object_type: str, field_key: str, option: OptionSeed) -> str:
    return f"options.{object_type}.{field_key}.{option.key or option.value}"


async def get_options(
    conn: Connection, org_id: UUID, object_type: str, field_key: str
) -> list[dict[str, Any]]:
    """The organization's options for one field, active and inactive, in display order."""
    key = (org_id, object_type, field_key)
    per_conn = _cache.setdefault(conn, {})
    if key not in per_conn:
        cur = await conn.execute(
            f"select {_COLUMNS} from field_options"  # noqa: S608 - fixed column list
            " where organization_id = %s and object_type = %s and field_key = %s"
            " and deleted_at is null order by position, label",
            (org_id, object_type, field_key),
        )
        per_conn[key] = [dict(row) for row in await cur.fetchall()]
    return per_conn[key]


async def all_options(
    conn: Connection, org_id: UUID, object_type: str
) -> dict[str, list[dict[str, Any]]]:
    """Every field's options for one object type: `{field_key: [...]}`."""
    cur = await conn.execute(
        f"select field_key, {_COLUMNS} from field_options"  # noqa: S608 - fixed column list
        " where organization_id = %s and object_type = %s and deleted_at is null"
        " order by field_key, position, label",
        (org_id, object_type),
    )
    result: dict[str, list[dict[str, Any]]] = {}
    for row in await cur.fetchall():
        option = dict(row)
        result.setdefault(option.pop("field_key"), []).append(option)
    return result


def forget(conn: Connection) -> None:
    """Drop the transaction's cached lists (after writing options)."""
    _cache.pop(conn, None)


async def assert_active_option(
    conn: Connection, org_id: UUID, object_type: str, field_key: str, value: str | None
) -> None:
    """422 `invalid_option` unless `value` is an active option (None is allowed: empty)."""
    if value is None:
        return
    options = await get_options(conn, org_id, object_type, field_key)
    if not any(o["value"] == value and o["is_active"] for o in options):
        raise ApiError(422, "invalid_option", details={"field": field_key})


async def seed_options(
    conn: Connection,
    org_id: UUID,
    object_type: str,
    field_key: str,
    options: Sequence[OptionSeed],
    *,
    system: bool = False,
) -> int:
    """Add the options the organization does not have yet (by value); returns how many.

    Existing options, renamed or deactivated ones included, are left as they are, so
    running a template again never undoes an admin's changes. `system`: the options come
    from a template and get their `system_key` (custom fields' options do not).
    """
    if object_type not in OBJECT_TYPES:
        raise ValueError(f"unknown object type {object_type!r}")
    cur = await conn.execute(
        "select coalesce(max(position), -1) as top from field_options"
        " where organization_id = %s and object_type = %s and field_key = %s",
        (org_id, object_type, field_key),
    )
    row = await cur.fetchone()
    position = int(row["top"]) + 1 if row else 0
    added = 0
    for option in options:
        cur = await conn.execute(
            """
            insert into field_options (organization_id, object_type, field_key, value, label,
                                       color, position, is_default, is_system, system_key)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            on conflict (organization_id, object_type, field_key, value)
                where deleted_at is null do nothing
            """,
            (
                org_id,
                object_type,
                field_key,
                option.value,
                option.label,
                option.color,
                position,
                option.is_default,
                option.is_system,
                option_system_key(object_type, field_key, option) if system else None,
            ),
        )
        if cur.rowcount:
            added += 1
            position += 1
    forget(conn)
    return added
