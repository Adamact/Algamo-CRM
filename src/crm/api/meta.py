"""The entity registry for the frontend.

- `GET /api/o/{org_slug}/meta/entities`: every entity's names and field labels (#22), with
  the organization's current option labels for org-option select fields (#35).
- `GET /api/o/{org_slug}/meta/{entity_type}`: one entity's field list for tables (#38),
  editors and record pages (#39) and the import mapping: types, labels, groups, list
  metadata and option lists (#35).

Catalogue keys, not texts (R5): an entity's names are `<label_key>.singular` and
`<label_key>.definite`; a field's label is `<field label_key>.label` and a select option's
`<field label_key>.<value>`. The keys are listed in
frontend/src/components/timeline/registryLabels.ts so check-i18n knows they are used, and
tests/unit/test_entity_labels.py keeps registry, that list and sv.json in sync.
"""

from typing import Any

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, FieldSpec, RegistryError
from crm.kunder import custom_fields
from crm.kunder.options import all_options
from crm.records.filters import filter_kind
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["meta"])


def entity_meta(entity: EntityType) -> dict[str, Any]:
    return {
        "entity_type": entity.entity_type,
        "singular_key": f"{entity.label_key}.singular",
        "definite_key": f"{entity.label_key}.definite",
        "href_template": entity.href_template,
        "ownable": entity.ownable.column if entity.ownable else None,
        "fields": {
            name: {
                "type": spec.type,
                "label_key": f"{spec.label_key}.label",
                "options": (
                    {option: f"{spec.label_key}.{option}" for option in spec.options}
                    if spec.options
                    else None
                ),
                "org_options": _org_options(spec),
            }
            for name, spec in entity.fields.items()
        },
    }


def _org_options(spec: FieldSpec) -> dict[str, str] | None:
    if spec.org_options is None:
        return None
    return {"object_type": spec.org_options.object_type, "field_key": spec.org_options.field_key}


async def _options_by_type(
    conn: Connection, ctx: OrgContextDep, object_types: set[str]
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    return {t: await all_options(conn, ctx.org.id, t) for t in sorted(object_types)}


def _org_object_types(entities: list[EntityType]) -> set[str]:
    return {
        spec.org_options.object_type
        for entity in entities
        for spec in entity.fields.values()
        if spec.org_options is not None
    }


def field_list(
    entity: EntityType, options: dict[str, dict[str, list[dict[str, Any]]]]
) -> list[dict[str, Any]]:
    fields = []
    for name, spec in entity.fields.items():
        if name == "custom_fields":
            continue  # history only (#47); the values are the `cf_<key>` fields
        if spec.options:
            choices: list[dict[str, Any]] | None = [
                {"value": option, "label_key": f"{spec.label_key}.{option}", "is_active": True}
                for option in spec.options
            ]
        elif spec.org_options is not None:
            rows = options.get(spec.org_options.object_type, {}).get(spec.org_options.field_key, [])
            choices = [
                {
                    "value": row["value"],
                    "label": row["label"],
                    # Shown as `systemValues.<system_key>` while not renamed (#134).
                    "system_key": row["system_key"],
                    "color": row["color"],
                    "is_default": row["is_default"],
                    "is_active": row["is_active"],
                }
                for row in rows
            ]
        else:
            choices = None
        fields.append(
            {
                "name": name,
                "type": spec.type,
                "label_key": f"{spec.label_key}.label",
                "group_key": spec.group,
                "editor": spec.editor,
                "sortable": spec.sortable,
                "filterable": spec.filterable,
                "editable": spec.editable,
                "default_visible": spec.default_visible,
                "width": spec.width,
                "computed": spec.computed,
                # Which filter operators apply (#38); None: not filterable.
                "filter_kind": filter_kind(spec) if spec.filterable else None,
                # A deadline (#93): the date filters also offer "Försenad".
                "due": spec.due,
                # Never empty (the Nyhetsbrev status): no "är tom" / "är inte tom".
                "always_set": spec.always_set,
                "relation_to": spec.relation_to,
                "options": choices,
                # Custom fields (#47): the organization's own label, help and rule.
                "label": spec.label,
                "help_text": spec.help_text,
                "custom_key": spec.custom_key,
                "visible_when": spec.visible_when,
                "hint": spec.hint,
            }
        )
    return fields


@org_endpoint(
    router,
    "GET",
    "/meta/entities",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="static registry metadata, the same for every organization",
)
async def entities(ctx: OrgContextDep) -> dict[str, Any]:
    registered = list(REGISTRY)
    async with org_tx(ctx) as conn:
        options = await _options_by_type(conn, ctx, _org_object_types(registered))
        custom = await custom_fields.history_labels(conn, ctx.org.id)
    result = []
    for entity in registered:
        meta = entity_meta(entity)
        for name, spec in entity.fields.items():
            if spec.org_options is not None:
                rows = options[spec.org_options.object_type].get(spec.org_options.field_key, [])
                # The org's current labels; a value without an option shows as stored.
                meta["fields"][name]["option_labels"] = {r["value"]: r["label"] for r in rows}
                # Those still shown in the UI language (#134): `systemValues.<key>`.
                meta["fields"][name]["option_system_keys"] = {
                    r["value"]: r["system_key"] for r in rows if r["system_key"]
                }
        if entity.entity_type in custom and "custom_fields" in meta["fields"]:
            # History rows `custom_fields.<key>` (#47): every definition, also inactive.
            meta["fields"]["custom_fields"]["custom"] = custom[entity.entity_type]
        result.append(meta)
    return {"entities": result}


@org_endpoint(
    router,
    "GET",
    "/meta/{entity_type}",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="registry metadata plus the caller's own organization's option lists; the path "
    "names an entity type, not a record",
)
async def entity_fields(ctx: OrgContextDep, entity_type: str) -> dict[str, Any]:
    try:
        REGISTRY.get(entity_type)
    except RegistryError:
        raise ApiError(404, "not_found") from None
    async with org_tx(ctx) as conn:
        # With this organization's active custom fields (#47).
        entity = await custom_fields.org_entity(conn, ctx, entity_type)
        options = await _options_by_type(conn, ctx, _org_object_types([entity]))
    meta = entity_meta(entity)
    return {
        "entity_type": entity.entity_type,
        "singular_key": meta["singular_key"],
        "definite_key": meta["definite_key"],
        "href_template": entity.href_template,
        "ownable": meta["ownable"],
        "fields": field_list(entity, options),
    }
