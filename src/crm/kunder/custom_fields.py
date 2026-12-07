"""Per-organization custom fields on companies, contacts and deals (#47).

A fixed schema plus `custom_fields jsonb` per record and `custom_field_definitions` per
organization. An organization's fields never become columns of the shared schema (R3).

- Definitions: `key` is ASCII snake_case from the label at creation and never changes;
  the type never changes ("Skapa ett nytt fält om du behöver en annan typ."); at most 30
  active fields per object; deactivating hides a field everywhere and keeps the values;
  definitions are never hard-deleted. Select options live in `field_options` with
  `field_key = 'custom.<key>'` (edited with the #46 option editor).
- Values: validated against the active definitions per request (unknown keys are
  refused); `user` values must be members who can own records; `money` is stored in öre.
  Each changed key is written on its own (`jsonb_set`) with its own expected value, so two
  users editing different custom fields never conflict and deactivated fields' values are
  never touched. `is_required` is enforced on create and whenever the field is edited.
- The registry: `org_entity()` adds the active definitions to the entity as `cf_<key>`
  fields (literal labels, SQL from a validated key), so tables, filters, sorts, editors,
  record pages and meta see them. History rows are `custom_fields.<key>`; `/meta/entities`
  names every definition (also deactivated ones) so the timeline shows the label.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, field_validator

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.domain.money import MAX_MINOR, InvalidAmount, parse_swedish_amount
from crm.entities.ownership import can_own_records
from crm.entities.registry import REGISTRY, EntityType, FieldSpec, OrgOptions
from crm.kunder import company_entity, deal_entity, person_entity  # noqa: F401 - registered first
from crm.kunder.conflicts import ConflictError, comparable
from crm.tenant.context import OrgContext
from crm.tenant.scoped import insert_scoped, update_scoped
from crm.tenant.tx import Connection

ObjectType = Literal["company", "person", "deal"]
OBJECT_TYPES: tuple[str, ...] = ("company", "person", "deal")
TABLES = {"company": "companies", "person": "people", "deal": "deals"}
CustomType = Literal[
    "text", "long_text", "number", "money", "date", "boolean", "select", "multi_select",
    "url", "email", "user",
]  # fmt: skip
MAX_ACTIVE = 30
PREFIX = "cf_"
GROUP = "recordPage.customFields"
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,49}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL = re.compile(r"^https?://\S+$")
# Number fields: at most this many characters, and 10^-15 .. 10^15 in magnitude.
_MAX_NUMBER_LENGTH = 50
_MAX_NUMBER_EXPONENT = 15


REGISTRY.register(
    EntityType(
        entity_type="custom_field_definition",
        table="custom_field_definitions",
        label_key="entities.custom_field_definition",
        display_sql="label",
        href_template="/o/{org_slug}/settings/fields",
        fields={
            "object_type": FieldSpec(
                "fields.custom_field_definition.object_type", "select", OBJECT_TYPES
            ),
            "key": FieldSpec("fields.custom_field_definition.key", "text"),
            "label": FieldSpec("fields.custom_field_definition.label", "text"),
            "help_text": FieldSpec("fields.custom_field_definition.help_text", "text"),
            "type": FieldSpec("fields.custom_field_definition.type", "text"),
            "is_required": FieldSpec("fields.custom_field_definition.is_required", "boolean"),
            "visible_when": FieldSpec("fields.custom_field_definition.visible_when", "json"),
            "is_active": FieldSpec("fields.custom_field_definition.is_active", "boolean"),
            "source_template": FieldSpec("fields.custom_field_definition.source_template", "text"),
        },
        unique_constraints={"custom_field_definitions_key_key": ("object_type", "key")},
    )
)

# The column itself, for history labels (`custom_fields.<key>`); not offered as a column.
for _object_type in TABLES:
    REGISTRY.add_history_field(
        _object_type, "custom_fields", FieldSpec("fields.common.custom_fields", "json")
    )


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def key_from_label(label: str) -> str:
    """`Alumn i företaget` -> `alumn_i_foretaget` (å/ä -> a, ö -> o)."""
    folded = unicodedata.normalize("NFKD", label.lower()).encode("ascii", "ignore").decode()
    key = re.sub(r"[^a-z0-9]+", "_", folded).strip("_")
    if not key or not key[0].isalpha():
        key = f"falt_{key}" if key else "falt"
    return key[:50].rstrip("_")


def options_key(key: str) -> str:
    return f"custom.{key}"


# --- definitions ------------------------------------------------------------------------------


class VisibleWhen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_key: str = Field(max_length=63)
    equals: Any = None


class DefinitionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object_type: ObjectType | None = None
    label: str | None = Field(default=None, max_length=200)
    help_text: str | None = Field(default=None, max_length=500)
    type: CustomType | None = None
    is_required: bool | None = None
    visible_when: VisibleWhen | None = None
    is_active: bool | None = None
    # select / multi_select: the options to create with the field.
    options: list[str] | None = Field(default=None, max_length=100)

    @field_validator("label")
    @classmethod
    def _label(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not 1 <= len(value) <= 100:
            raise ValueError("length")
        return value


def definition_out(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "object_type": row["object_type"],
        "key": row["key"],
        "field_name": PREFIX + row["key"],
        "label": row["label"],
        "help_text": row["help_text"],
        "type": row["type"],
        "is_required": row["is_required"],
        "visible_when": row["visible_when"],
        "position": row["position"],
        "is_active": row["is_active"],
        "source_template": row["source_template"],
        "updated_at": row["updated_at"].isoformat(),
    }


async def definitions(
    conn: Connection,
    org_id: UUID,
    object_type: str | None = None,
    *,
    active_only: bool = False,
) -> list[dict[str, Any]]:
    query = (
        "select * from custom_field_definitions where organization_id = %s and deleted_at is null"
    )
    params: list[Any] = [org_id]
    if object_type is not None:
        query += " and object_type = %s"
        params.append(object_type)
    if active_only:
        query += " and is_active"
    cur = await conn.execute(query + " order by object_type, position, label, id", params)
    return [dict(row) for row in await cur.fetchall()]


async def _active_count(conn: Connection, org_id: UUID, object_type: str) -> int:
    cur = await conn.execute(
        "select count(*) as n from custom_field_definitions where organization_id = %s"
        " and object_type = %s and is_active and deleted_at is null",
        (org_id, object_type),
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


async def _free_key(conn: Connection, org_id: UUID, object_type: str, key: str) -> str:
    candidate, n = key, 2
    while True:
        cur = await conn.execute(
            "select 1 from custom_field_definitions where organization_id = %s"
            " and object_type = %s and key = %s and deleted_at is null",
            (org_id, object_type, candidate),
        )
        if await cur.fetchone() is None:
            return candidate
        candidate = f"{key[:46]}_{n}"
        n += 1


async def _check_visible_when(
    conn: Connection, org_id: UUID, object_type: str, rule: VisibleWhen | None, own_key: str | None
) -> dict[str, Any] | None:
    if rule is None:
        return None
    field = rule.field_key.removeprefix(PREFIX)
    entity = REGISTRY.get(object_type)
    if rule.field_key in entity.fields or field == own_key:
        if field == own_key:
            raise invalid("visible_when", "self")
        return rule.model_dump()
    known = {d["key"] for d in await definitions(conn, org_id, object_type)}
    if field not in known:
        raise invalid("visible_when", "unknown_field")
    return {"field_key": PREFIX + field, "equals": rule.equals}


async def _seed_options(
    conn: Connection,
    org_id: UUID,
    object_type: str,
    key: str,
    labels: Sequence[str | tuple[str, str]],
) -> None:
    """Options as labels (the value is made from the label) or `(value, label)` pairs."""
    from crm.kunder.options import OptionSeed, seed_options

    await seed_options(
        conn,
        org_id,
        object_type,
        options_key(key),
        [
            OptionSeed(item[0], item[1])
            if isinstance(item, tuple)
            else OptionSeed(key_from_label(item), item.strip())
            for item in labels
            if (item[1] if isinstance(item, tuple) else item).strip()
        ],
    )


async def create_definition(
    conn: Connection,
    ctx: OrgContext,
    body: DefinitionInput,
    *,
    source_template: str | None = None,
    key: str | None = None,
    audit: bool = True,
    option_pairs: Sequence[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    if body.object_type is None or body.label is None or body.type is None:
        raise invalid("type" if body.label else "label", "required")
    if await _active_count(conn, ctx.org.id, body.object_type) >= MAX_ACTIVE:
        raise ApiError(409, "too_many_custom_fields", details={"max": MAX_ACTIVE})
    key = await _free_key(conn, ctx.org.id, body.object_type, key or key_from_label(body.label))
    visible = await _check_visible_when(conn, ctx.org.id, body.object_type, body.visible_when, key)
    cur = await conn.execute(
        "select coalesce(max(position), 0) + 1 as next from custom_field_definitions"
        " where organization_id = %s and object_type = %s",
        (ctx.org.id, body.object_type),
    )
    row = await cur.fetchone()
    inserted = await insert_scoped(
        conn,
        ctx,
        "custom_field_definitions",
        {
            "object_type": body.object_type,
            "key": key,
            "label": body.label,
            "help_text": body.help_text,
            "type": body.type,
            "is_required": bool(body.is_required),
            "visible_when": Jsonb(visible) if visible else None,
            "position": row["next"] if row else 1,
            "source_template": source_template,
        },
    )
    if body.type in ("select", "multi_select") and (option_pairs or body.options):
        await _seed_options(
            conn, ctx.org.id, body.object_type, key, option_pairs or body.options or []
        )
    if not audit:
        return definition_out(inserted)
    await log_audit(
        conn,
        ctx,
        "org.settings_updated",
        target=("organization", ctx.org.id),
        metadata={"section": "custom_fields", "keys": [f"{body.object_type}.{key}"]},
    )
    return definition_out(inserted)


async def _live_definition(
    conn: Connection, ctx: OrgContext, definition_id: UUID
) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from custom_field_definitions where organization_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.org.id, definition_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def update_definition(
    conn: Connection,
    ctx: OrgContext,
    definition_id: UUID,
    body: DefinitionInput,
    *,
    audit: bool = True,
    option_pairs: Sequence[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    current = await _live_definition(conn, ctx, definition_id)
    if body.type is not None and body.type != current["type"]:
        raise ApiError(422, "custom_field_type_immutable")
    if body.object_type is not None and body.object_type != current["object_type"]:
        raise invalid("object_type", "immutable")
    values: dict[str, Any] = {}
    for name in ("label", "help_text", "is_required"):
        if name in body.model_fields_set and getattr(body, name) is not None:
            values[name] = getattr(body, name)
    if "help_text" in body.model_fields_set and body.help_text is None:
        values["help_text"] = None
    if "visible_when" in body.model_fields_set:
        visible = await _check_visible_when(
            conn, ctx.org.id, current["object_type"], body.visible_when, current["key"]
        )
        values["visible_when"] = Jsonb(visible) if visible else None
    if body.is_active is not None and body.is_active != current["is_active"]:
        if (
            body.is_active
            and await _active_count(conn, ctx.org.id, current["object_type"]) >= MAX_ACTIVE
        ):
            raise ApiError(409, "too_many_custom_fields", details={"max": MAX_ACTIVE})
        values["is_active"] = body.is_active
    if (option_pairs or body.options) and current["type"] in ("select", "multi_select"):
        await _seed_options(
            conn,
            ctx.org.id,
            current["object_type"],
            current["key"],
            option_pairs or body.options or [],
        )
    if not values:
        return definition_out(current)
    row = await update_scoped(conn, ctx, "custom_field_definitions", definition_id, values)
    if row is None:
        raise ApiError(404, "not_found")
    if not audit:
        return definition_out(row)
    await log_audit(
        conn,
        ctx,
        "org.settings_updated",
        target=("organization", ctx.org.id),
        metadata={
            "section": "custom_fields",
            "keys": [f"{current['object_type']}.{current['key']}"],
            "changed": sorted(values),
        },
    )
    return definition_out(row)


async def reorder_definitions(
    conn: Connection, ctx: OrgContext, object_type: str, ids: Sequence[UUID]
) -> list[dict[str, Any]]:
    current = {d["id"] for d in await definitions(conn, ctx.org.id, object_type)}
    if set(ids) != current or len(ids) != len(current):
        raise invalid("ids", "mismatch")
    for position, definition_id in enumerate(ids, start=1):
        await conn.execute(
            "update custom_field_definitions set position = %s, updated_by_user_id = %s"
            " where organization_id = %s and id = %s and position <> %s",
            (position, ctx.user.id, ctx.org.id, definition_id, position),
        )
    await log_audit(
        conn,
        ctx,
        "org.settings_updated",
        target=("organization", ctx.org.id),
        metadata={"section": "custom_fields", "keys": [f"{object_type}.order"]},
    )
    return [definition_out(d) for d in await definitions(conn, ctx.org.id, object_type)]


# --- the registry, per request ----------------------------------------------------------------


def _hint(definition: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """A field template's hint for one of its fields (e.g. #48's tier suggestion)."""
    if not definition["source_template"]:
        return None
    from crm.kunder.field_templates import field_hint

    return field_hint(definition["source_template"], definition["key"])


def _spec(definition: Mapping[str, Any]) -> FieldSpec:
    """The registry field of a definition: SQL over the list's row `t` from the validated key."""
    key = definition["key"]
    if not _KEY.match(key):  # never: the database checks the same pattern
        raise RuntimeError("invalid custom field key")
    raw = sql.SQL("(t.custom_fields ->> {})").format(sql.Literal(key))
    kind = definition["type"]
    common: dict[str, Any] = {
        "editable": kind != "multi_select",
        "group": GROUP,
        "label": definition["label"],
        "help_text": definition["help_text"],
        "custom_key": key,
        "visible_when": definition["visible_when"],
        "hint": _hint(definition),
    }
    label = "fields.common.custom"
    if kind == "multi_select":
        # Shown, not filtered or sorted (the record filters have no multi-value kind).
        expr = sql.SQL("(t.custom_fields -> {})").format(sql.Literal(key))
        return FieldSpec(label, "json", sql_expr=expr, **common)
    if kind == "select":
        options = OrgOptions(definition["object_type"], options_key(key))
        return FieldSpec(
            label, "select", org_options=options, sortable=True, filterable=True,
            editor="select", sql_expr=raw, **common,
        )  # fmt: skip
    # type: (registry type, editor, cast, sortable)
    shapes: dict[str, tuple[str, str, str | None, bool]] = {
        "text": ("text", "text", None, True),
        "url": ("text", "url", None, True),
        "email": ("text", "email", None, True),
        "long_text": ("longtext", "longtext", None, False),
        "number": ("text", "number", "numeric", True),
        "money": ("money_minor", "money", "bigint", True),
        "date": ("date", "date", "date", True),
        "boolean": ("boolean", "boolean", "boolean", True),
        "user": ("user", "user", "uuid", True),
    }
    field_type, editor, cast, sortable = shapes[kind]
    expr = raw if cast is None else sql.SQL("({})::{}").format(raw, sql.SQL(cast))  # type: ignore[arg-type]
    return FieldSpec(
        label, field_type, sortable=sortable, filterable=True, editor=editor, sql_expr=expr,
        **common,
    )  # fmt: skip


async def org_entity(conn: Connection, ctx: OrgContext, entity_type: str) -> EntityType:
    """The registry entity with this organization's active custom fields (`cf_<key>`)."""
    entity = REGISTRY.get(entity_type)
    if entity_type not in TABLES:
        return entity
    active = await definitions(conn, ctx.org.id, entity_type, active_only=True)
    if not active:
        return entity
    extra = {PREFIX + d["key"]: _spec(d) for d in active}
    return replace(entity, fields={**entity.fields, **extra})


async def history_labels(conn: Connection, org_id: UUID) -> dict[str, dict[str, dict[str, Any]]]:
    """Every definition (also deactivated), for the timeline: {type: {key: {label, type}}}."""
    out: dict[str, dict[str, dict[str, Any]]] = {t: {} for t in OBJECT_TYPES}
    for d in await definitions(conn, org_id):
        out[d["object_type"]][d["key"]] = {"label": d["label"], "type": d["type"]}
    return out


# --- values -----------------------------------------------------------------------------------


async def _clean_value(
    conn: Connection, ctx: OrgContext, definition: Mapping[str, Any], value: Any
) -> Any:
    name = PREFIX + definition["key"]
    kind = definition["type"]
    if value is None or (isinstance(value, str) and not value.strip()) or value == []:
        return None
    if kind in ("text", "long_text"):
        text = str(value).strip()
        if len(text) > (10_000 if kind == "long_text" else 500):
            raise invalid(name, "length")
        return text
    if kind == "url":
        text = str(value).strip()
        if len(text) > 2000 or not _URL.match(text):
            raise invalid(name, "url")
        return text
    if kind == "email":
        text = str(value).strip().lower()
        if len(text) > 320 or not _EMAIL.match(text):
            raise invalid(name, "email")
        return text
    if kind == "number":
        if isinstance(value, bool):
            raise invalid(name, "number")
        text = str(value).replace(" ", "").replace(",", ".")
        if len(text) > _MAX_NUMBER_LENGTH:
            raise invalid(name, "number")
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise invalid(name, "number") from None
        # `1e10000000` parses instantly but int() of it never returns and would block the
        # event loop (security review 2026-12-06, finding 3): bound the magnitude first.
        if not number.is_finite() or abs(number.adjusted()) > _MAX_NUMBER_EXPONENT:
            raise invalid(name, "number")
        return int(number) if number == number.to_integral_value() else float(number)
    if kind == "money":
        if isinstance(value, int) and not isinstance(value, bool):
            if value < 0 or value > MAX_MINOR:
                raise invalid(name, "money")
            return value
        try:
            return parse_swedish_amount(str(value))
        except InvalidAmount:
            raise invalid(name, "money") from None
    if kind == "date":
        try:
            return date.fromisoformat(str(value)[:10]).isoformat()
        except ValueError:
            raise invalid(name, "date") from None
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        raise invalid(name, "boolean")
    if kind in ("select", "multi_select"):
        from crm.kunder.options import assert_active_option

        values = value if kind == "multi_select" else [value]
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise invalid(name)
        for item in values:
            await assert_active_option(
                conn, ctx.org.id, definition["object_type"], options_key(definition["key"]), item
            )
        return sorted(set(values)) if kind == "multi_select" else values[0]
    # user: an active member who can own records.
    try:
        user = UUID(str(value))
    except ValueError:
        raise invalid(name) from None
    if not await can_own_records(conn, ctx, user):
        raise ApiError(422, "owner_not_assignable", details={"field": name})
    return str(user)


def split_custom(
    changes: Sequence[tuple[str, Any, Any]],
) -> tuple[list[tuple[str, Any, Any]], list[tuple[str, Any, Any]]]:
    """(custom `cf_*` changes, the others)."""
    custom = [c for c in changes if c[0].startswith(PREFIX)]
    return custom, [c for c in changes if not c[0].startswith(PREFIX)]


async def clean_custom_values(
    conn: Connection,
    ctx: OrgContext,
    object_type: str,
    values: Mapping[str, Any],
    *,
    creating: bool,
) -> dict[str, Any]:
    """`{key or cf_key: value}` -> `{key: clean value}` (None removes the key). Unknown or
    deactivated keys are refused; required fields must have a value on create, and when
    they are edited."""
    active = {
        d["key"]: d for d in await definitions(conn, ctx.org.id, object_type, active_only=True)
    }
    out: dict[str, Any] = {}
    for raw_key, value in values.items():
        key = str(raw_key).removeprefix(PREFIX)
        definition = active.get(key)
        if definition is None:
            raise invalid(PREFIX + key, "unknown_custom_field")
        clean = await _clean_value(conn, ctx, definition, value)
        if clean is None and definition["is_required"]:
            raise invalid(PREFIX + key, "required")
        out[key] = clean
    if creating:
        missing = [k for k, d in active.items() if d["is_required"] and out.get(k) is None]
        if missing:
            raise invalid(PREFIX + missing[0], "required")
    return out


def stored(values: Mapping[str, Any]) -> dict[str, Any]:
    """The jsonb to insert: keys without a value are left out."""
    return {k: v for k, v in values.items() if v is not None}


async def write_custom_values(
    conn: Connection,
    ctx: OrgContext,
    object_type: str,
    record_id: UUID,
    values: Mapping[str, Any],
    expected: Mapping[str, Any] | None = None,
) -> None:
    """Set (or remove, for None) each key on its own; with `expected`, a key whose stored
    value moved on is a 409 `record_conflict`, like any field (#35). Other keys, including
    deactivated fields' values, are never touched."""
    if not values:
        return
    table = sql.Identifier(TABLES[object_type])
    cur = await conn.execute(
        sql.SQL(
            "select custom_fields, updated_by_user_id from {} where organization_id = %s"
            " and id = %s and deleted_at is null for update"
        ).format(table),
        (ctx.org.id, record_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    current = row["custom_fields"] or {}
    if expected is not None:
        for key in values:
            if key in expected and comparable(current.get(key)) != comparable(expected[key]):
                name = None
                if row["updated_by_user_id"]:
                    users = await conn.execute(
                        "select display_name from users where id = %s", (row["updated_by_user_id"],)
                    )
                    found = await users.fetchone()
                    name = found["display_name"] if found else None
                raise ConflictError(PREFIX + key, comparable(current.get(key)), name)
    expr: sql.Composable = sql.SQL("custom_fields")
    params: list[Any] = []
    for key, value in values.items():
        if value is None:
            expr = sql.SQL("({} - %s)").format(expr)
            params.append(key)
        else:
            expr = sql.SQL("jsonb_set({}, %s, %s, true)").format(expr)
            params += [[key], Jsonb(value)]
    await conn.execute(
        sql.SQL(
            "update {} set custom_fields = {}, updated_by_user_id = %s"
            " where organization_id = %s and id = %s"
        ).format(table, expr),
        [*params, ctx.user.id, ctx.org.id, record_id],
    )


async def apply_changes(
    conn: Connection,
    ctx: OrgContext,
    object_type: str,
    record_id: UUID,
    changes: Sequence[tuple[str, Any, Any]],
) -> None:
    """Inline edits of `cf_<key>` fields: `(field, expected, value)` each."""
    cleaned = await clean_custom_values(
        conn, ctx, object_type, {field: value for field, _, value in changes}, creating=False
    )
    expected = {field.removeprefix(PREFIX): exp for field, exp, _ in changes}
    await write_custom_values(conn, ctx, object_type, record_id, cleaned, expected)


# --- presenting -------------------------------------------------------------------------------


async def decorate(
    conn: Connection,
    ctx: OrgContext,
    object_type: str,
    rows: Sequence[Mapping[str, Any]],
    out: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add the active custom fields to presented rows as `cf_<key>` (users with a
    `cf_<key>_display` name), plus every stored value under `custom_fields`."""
    if not rows:
        return out
    active = await definitions(conn, ctx.org.id, object_type, active_only=True)
    users: dict[str, str] = {}
    user_keys = [d["key"] for d in active if d["type"] == "user"]
    if user_keys:
        ids = {
            str(row.get("custom_fields", {}).get(k))
            for row in rows
            for k in user_keys
            if (row.get("custom_fields") or {}).get(k)
        }
        if ids:
            cur = await conn.execute(
                "select id, display_name from users where id = any(%s)",
                (list(UUID(i) for i in ids),),
            )
            users = {str(r["id"]): r["display_name"] for r in await cur.fetchall()}
    by_id = {str(row["id"]): row.get("custom_fields") or {} for row in rows}
    for item in out:
        values = by_id.get(str(item["id"]), {})
        item["custom_fields"] = values
        for d in active:
            value = values.get(d["key"])
            item[PREFIX + d["key"]] = value
            if d["type"] == "user":
                item[f"{PREFIX}{d['key']}_display"] = users.get(str(value)) if value else None
    return out


# --- the entity services' hooks ---------------------------------------------------------------


async def values_for_create(
    conn: Connection, ctx: OrgContext, object_type: str, raw: Any
) -> dict[str, Any]:
    """`{"custom_fields": …}` for an insert (required fields checked), from the API's
    `custom_fields` object (keys or `cf_` names)."""
    if raw is not None and not isinstance(raw, Mapping):
        raise invalid("custom_fields")
    cleaned = await clean_custom_values(conn, ctx, object_type, raw or {}, creating=True)
    return {"custom_fields": Jsonb(stored(cleaned))}


async def save_form_values(
    conn: Connection, ctx: OrgContext, object_type: str, record_id: UUID, raw: Any
) -> None:
    """A full-form save's `custom_fields`: the given keys only (its stale check is the
    form's `expected_updated_at`)."""
    if raw is None:
        return
    if not isinstance(raw, Mapping):
        raise invalid("custom_fields")
    cleaned = await clean_custom_values(conn, ctx, object_type, raw, creating=False)
    await write_custom_values(conn, ctx, object_type, record_id, cleaned)
