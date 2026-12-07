"""What an import column can be mapped to (#57): `GET /imports/targets?shape=...`.

The standard targets per staged entity use the field names the staging step understands
(crm.imports.staging, crm.normalize.entities), plus a few import-only ones the commit
step (#60) turns into records: `full_name` (split into first and last name),
`extra_email`, `address` (one line, split best-effort), `company_name` (a contact's
company, linked by name, org.nr or domain) and `owner` (an org member, matched in the
browser). Labels live in the Swedish catalog; this module only says which targets exist.

Org-specific parts, always the caller's organization only (R3): active custom fields
(#47) as `cf_<key>`, the active options of select fields (Bransch, Källa, select custom
fields; #35), the pipeline stages for Steg (#37) and the active members for Ansvarig
(#30).
"""

from collections.abc import Mapping
from typing import Any, Literal

from crm.imports.staging import SHAPES
from crm.kunder import custom_fields
from crm.kunder.options import all_options
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

TargetType = Literal[
    "text", "longtext", "email", "phone", "url", "org_number", "amount", "date", "select", "owner"
]

# (field, type) per staged entity, in the order the mapping step lists them.
STANDARD: dict[str, tuple[tuple[str, TargetType], ...]] = {
    "company": (
        ("name", "text"),
        ("org_number", "org_number"),
        ("website_url", "url"),
        ("phone", "phone"),
        ("address_line1", "text"),
        ("postal_code", "text"),
        ("city", "text"),
        ("country", "text"),
        ("address", "text"),
        ("industry", "select"),
        ("lead_source", "select"),
        ("linkedin_url", "url"),
        ("owner", "owner"),
        ("description", "longtext"),
    ),
    "contact": (
        ("first_name", "text"),
        ("last_name", "text"),
        ("full_name", "text"),
        ("email", "email"),
        ("extra_email", "email"),
        ("phone", "phone"),
        ("mobile_phone", "phone"),
        ("job_title", "text"),
        ("linkedin_url", "url"),
        ("company_name", "text"),
        ("owner", "owner"),
        ("description", "longtext"),
    ),
    "deal": (
        ("name", "text"),
        ("stage_id", "select"),
        ("amount", "amount"),
        ("currency", "text"),
        ("expected_close_date", "date"),
        ("owner", "owner"),
        ("description", "longtext"),
    ),
}

# A contact's company is its own staged entity in the wider shapes.
ONLY_IN_SHAPES: dict[tuple[str, str], tuple[str, ...]] = {
    ("contact", "company_name"): ("contacts",),
}

# Standard select targets and where their options live (field_options).
OPTION_FIELDS: dict[tuple[str, str], str] = {
    ("company", "industry"): "industry",
    ("company", "lead_source"): "lead_source",
}

# Staged entity -> custom field object type (#47).
OBJECT_TYPES: dict[str, str] = {"company": "company", "contact": "person", "deal": "deal"}

# Custom field types -> target types.
CUSTOM_TYPES: dict[str, TargetType] = {
    "text": "text",
    "long_text": "longtext",
    "number": "text",
    "money": "amount",
    "date": "date",
    "boolean": "text",
    "select": "select",
    "multi_select": "select",
    "url": "url",
    "email": "email",
    "user": "owner",
}


def _active(options: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"value": option["value"], "label": option["label"]}
        for option in options
        if option.get("is_active", True)
    ]


async def _stages(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select s.id, s.name, p.name as pipeline from pipeline_stages s"
        " join pipelines p on p.id = s.pipeline_id and p.organization_id = s.organization_id"
        " where s.organization_id = %s and s.deleted_at is null and p.deleted_at is null"
        " order by p.position, p.name, s.position, s.name",
        (ctx.org.id,),
    )
    return [
        {"value": str(row["id"]), "label": row["name"], "group": row["pipeline"]}
        for row in await cur.fetchall()
    ]


async def _members(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select u.id, u.display_name, u.email from memberships m"
        " join users u on u.id = m.user_id"
        " where m.organization_id = %s and m.status = 'active'"
        " order by u.display_name, u.email",
        (ctx.org.id,),
    )
    return [
        {"user_id": str(row["id"]), "name": row["display_name"], "email": row["email"]}
        for row in await cur.fetchall()
    ]


async def targets(conn: Connection, ctx: OrgContext, shape: str) -> dict[str, Any]:
    """The targets of one shape's entities, the stages and the active members."""
    entities = []
    for entity in SHAPES[shape]:
        object_type = OBJECT_TYPES[entity]
        options = await all_options(conn, ctx.org.id, object_type)
        fields: list[dict[str, Any]] = []
        for field, type_ in STANDARD[entity]:
            shapes = ONLY_IN_SHAPES.get((entity, field))
            if shapes is not None and shape not in shapes:
                continue
            target: dict[str, Any] = {"field": field, "type": type_, "custom": False}
            if (entity, field) in OPTION_FIELDS:
                target["options"] = _active(options.get(OPTION_FIELDS[(entity, field)], []))
            elif (entity, field) == ("deal", "stage_id"):
                target["options"] = await _stages(conn, ctx)
            fields.append(target)
        for definition in await custom_fields.definitions(
            conn, ctx.org.id, object_type, active_only=True
        ):
            type_ = CUSTOM_TYPES.get(definition["type"], "text")
            target = {
                "field": custom_fields.PREFIX + definition["key"],
                "type": type_,
                "custom": True,
                "label": definition["label"],
            }
            if type_ == "select":
                key = custom_fields.options_key(definition["key"])
                target["options"] = _active(options.get(key, []))
            fields.append(target)
        entities.append({"entity": entity, "fields": fields})
    return {"shape": shape, "entities": entities, "members": await _members(conn, ctx)}
