"""Working-day and follow-up settings in the registry, on timelines and for new
organizations (#86).

- Entities `calendar_settings` and `follow_up_settings`: one row per organization, whose
  id is the organization's id, so the settings pages show their Ändringshistorik with
  the organization's id.
- Entities `non_working_range` and `follow_up_stop_stage`: their created, deleted and
  restored events also appear on the settings row's timeline ("child" events).
- New organizations get both settings rows with the defaults, and the six default
  follow-up email templates (#92, crm.follow_ups.templates).
"""

from typing import Any

from crm.calendar.org_calendar import insert_default_calendar_settings
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.follow_ups.settings import insert_default_follow_up_settings
from crm.follow_ups.templates import seed_default_templates
from crm.kunder.timeline_children import ChildEvent, Description, register_child_timeline_source
from crm.tenant.hooks import on_organization_created
from crm.tenant.tx import Connection

_C = "fields.calendar_settings"
_F = "fields.follow_up_settings"

REGISTRY.register(
    EntityType(
        entity_type="calendar_settings",
        table="org_calendar_settings",
        label_key="entities.calendar_settings",
        display_sql="'calendar'",
        href_template="/o/{org_slug}/settings/working-days",
        fields={
            "working_weekdays": FieldSpec(f"{_C}.working_weekdays", "json"),
            # Diffed per afton: record_events.field = "afton_rules.julafton".
            "afton_rules": FieldSpec(f"{_C}.afton_rules", "select", ("working", "non_working")),
        },
    )
)

REGISTRY.register(
    EntityType(
        entity_type="non_working_range",
        table="org_non_working_days",
        label_key="entities.non_working_range",
        display_sql="label",
        href_template="/o/{org_slug}/settings/working-days",
        fields={
            "start_date": FieldSpec("fields.non_working_range.start_date", "date"),
            "end_date": FieldSpec("fields.non_working_range.end_date", "date"),
            "label": FieldSpec("fields.non_working_range.label", "text"),
        },
        soft_deletable=True,
    )
)

REGISTRY.register(
    EntityType(
        entity_type="follow_up_settings",
        table="org_follow_up_settings",
        label_key="entities.follow_up_settings",
        display_sql="'follow_ups'",
        href_template="/o/{org_slug}/settings/follow-ups",
        fields={
            "auto_follow_up_enabled": FieldSpec(f"{_F}.auto_follow_up_enabled", "boolean"),
            "first_wait_working_days": FieldSpec(f"{_F}.first_wait_working_days", "text"),
            "next_wait_working_days": FieldSpec(f"{_F}.next_wait_working_days", "text"),
            "max_attempts": FieldSpec(f"{_F}.max_attempts", "text"),
            "reply_scope": FieldSpec(f"{_F}.reply_scope", "select", ("person", "company")),
            "auto_create_for": FieldSpec(
                f"{_F}.auto_create_for", "select", ("crm_outreach", "all_sent_to_contacts")
            ),
            "default_owner": FieldSpec(f"{_F}.default_owner", "select", ("sender", "record_owner")),
        },
    )
)

REGISTRY.register(
    EntityType(
        entity_type="follow_up_stop_stage",
        table="org_follow_up_stop_stages",
        label_key="entities.follow_up_stop_stage",
        display_sql="stage_id::text",
        href_template="/o/{org_slug}/settings/follow-ups",
        fields={
            "stage_id": FieldSpec(
                "fields.follow_up_stop_stage.stage", "relation", relation_to="pipeline_stage"
            ),
        },
        soft_deletable=True,
    )
)


_RANGE_KEYS = {
    "created": "settings.child.rangeAdded",
    "deleted": "settings.child.rangeRemoved",
    "restored": "settings.child.rangeRestored",
}


async def _describe_range(conn: Connection, event: ChildEvent) -> Description | None:
    key = _RANGE_KEYS.get(event.action)
    if key is None:
        return None
    row = event.snapshot or event.child
    return Description(
        key, {"label": row["label"], "start": row["start_date"], "end": row["end_date"]}
    )


_STAGE_KEYS = {
    "created": "settings.child.stopStageAdded",
    "deleted": "settings.child.stopStageRemoved",
    "restored": "settings.child.stopStageAdded",
}


async def _describe_stop_stage(conn: Connection, event: ChildEvent) -> Description | None:
    key = _STAGE_KEYS.get(event.action)
    if key is None:
        return None
    cur = await conn.execute(
        "select s.name as stage, s.system_key as stage_system_key, p.name as pipeline,"
        " p.system_key as pipeline_system_key from pipeline_stages s"
        "  join pipelines p on p.organization_id = s.organization_id and p.id = s.pipeline_id"
        " where s.organization_id = %s and s.id = %s",
        (event.child["organization_id"], event.child["stage_id"]),
    )
    row = await cur.fetchone()
    if row is None:
        return Description(key, {"stage": "", "pipeline": ""})
    # A system-defined stage or pipeline is named in the reader's language (#134).
    params = {"stage": row["stage"], "pipeline": row["pipeline"]}
    for name in ("stage_system_key", "pipeline_system_key"):
        if row[name]:
            params[name] = row[name]
    return Description(key, params)


register_child_timeline_source(
    "non_working_range", "calendar_settings", "organization_id", _describe_range
)
register_child_timeline_source(
    "follow_up_stop_stage", "follow_up_settings", "organization_id", _describe_stop_stage
)


@on_organization_created
async def _default_settings(conn: Connection, organization: dict[str, Any], template: str) -> None:
    await insert_default_calendar_settings(conn, organization["id"], None)
    await insert_default_follow_up_settings(conn, organization["id"], None)
    await seed_default_templates(conn, organization["id"])
