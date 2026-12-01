"""`GET /api/o/{org_slug}/meta/entities`: the entity registry for the frontend (#22).

Catalogue keys, not texts (R5): an entity's names are `<label_key>.singular` and
`<label_key>.definite`; a field's label is `<field label_key>.label` and a select option's
`<field label_key>.<value>`. The keys are listed in
frontend/src/components/timeline/registryLabels.ts so check-i18n knows they are used, and
tests/unit/test_entity_labels.py keeps registry, that list and sv.json in sync.
"""

from typing import Any

from crm.entities.registry import REGISTRY, EntityType
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router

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
            }
            for name, spec in entity.fields.items()
        },
    }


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
    return {"entities": [entity_meta(entity) for entity in REGISTRY]}
