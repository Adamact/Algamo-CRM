"""Inställningar → Översikt → Tratt (#98): which stage is which step of the funnel
("Steg i tratten") and the name of its last step ("Namn på sista steget").

The mapping is `pipeline_stages.funnel_step`, so a change is a field change of the stage;
the label is `org_dashboard_settings.funnel_last_step_label`, one row per organization
(none: "Kund"). Every save that changes something moves the settings row's `updated_at`,
the form's stale-write token, and writes one `org.settings_updated` audit row.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.dashboard.funnel import DEFAULT_LAST_STEP_LABEL
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

REGISTRY.register(
    EntityType(
        entity_type="dashboard_settings",
        table="org_dashboard_settings",
        label_key="entities.dashboard_settings",
        display_sql="'dashboard'",
        href_template="/o/{org_slug}/settings/dashboard",
        fields={
            "funnel_last_step_label": FieldSpec(
                "fields.dashboard_settings.funnel_last_step_label", "text"
            ),
        },
    )
)

FunnelStepValue = Literal["meeting", "offer", "won"]


class StageMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage_id: UUID
    funnel_step: FunnelStepValue | None


class FunnelSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    last_step_label: str = Field(min_length=1, max_length=40)
    stages: list[StageMapping] = Field(default_factory=list, max_length=500)
    # The settings as the form loaded them; None: there was no row yet.
    expected_updated_at: datetime | None = None


async def _row(conn: Connection, org_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select funnel_last_step_label, updated_at, updated_by_user_id"
        "  from org_dashboard_settings where organization_id = %s",
        (org_id,),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _stages(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select s.id, s.pipeline_id, s.name, s.category, s.funnel_step, p.name as pipeline_name,"
        "       p.kind as pipeline_kind"
        "  from pipeline_stages s"
        "  join pipelines p on p.organization_id = s.organization_id and p.id = s.pipeline_id"
        " where s.organization_id = %s and s.deleted_at is null and p.deleted_at is null"
        " order by p.is_default desc, p.position, p.id, s.position, s.id",
        (org_id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def funnel_settings(conn: Connection, org_id: UUID) -> dict[str, Any]:
    row = await _row(conn, org_id)
    pipelines: dict[UUID, dict[str, Any]] = {}
    for stage in await _stages(conn, org_id):
        pipeline = pipelines.setdefault(
            stage["pipeline_id"],
            {
                "id": stage["pipeline_id"],
                "name": stage["pipeline_name"],
                "kind": stage["pipeline_kind"],
                "stages": [],
            },
        )
        pipeline["stages"].append(
            {
                "id": stage["id"],
                "name": stage["name"],
                "category": stage["category"],
                "funnel_step": stage["funnel_step"],
            }
        )
    return {
        # The row's id (the organization's) once saved; its timeline is the history.
        "id": org_id if row else None,
        "last_step_label": row["funnel_last_step_label"] if row else DEFAULT_LAST_STEP_LABEL,
        "updated_at": row["updated_at"] if row else None,
        "updated_by_user_id": row["updated_by_user_id"] if row else None,
        "pipelines": list(pipelines.values()),
    }


def _stale() -> ApiError:
    return ApiError(409, "stale_write")


async def update_funnel_settings(
    conn: Connection, ctx: OrgContext, body: FunnelSettingsInput
) -> dict[str, Any]:
    """Save the label and the mapping; 409 when the form is stale, nothing saved."""
    label = body.last_step_label.strip()
    if not label:
        raise ApiError(
            422, "invalid_field", details={"field": "last_step_label", "reason": "required"}
        )
    current = await _row(conn, ctx.org.id)
    if current is None:
        if body.expected_updated_at is not None:
            raise _stale()
    elif body.expected_updated_at != current["updated_at"]:
        raise _stale()

    stages = {stage["id"]: stage for stage in await _stages(conn, ctx.org.id)}
    changed_stages: list[tuple[UUID, str | None]] = []
    for mapping in body.stages:
        stage = stages.get(mapping.stage_id)
        if stage is None:
            raise ApiError(422, "invalid_field", details={"field": "stages", "reason": "not_found"})
        if stage["funnel_step"] != mapping.funnel_step:
            changed_stages.append((mapping.stage_id, mapping.funnel_step))
    current_label = current["funnel_last_step_label"] if current else DEFAULT_LAST_STEP_LABEL
    label_changed = label != current_label
    if not label_changed and not changed_stages:
        return await funnel_settings(conn, ctx.org.id)

    if current is None:
        cur = await conn.execute(
            "insert into org_dashboard_settings (id, organization_id, funnel_last_step_label,"
            " created_by_user_id, updated_by_user_id) values (%s, %s, %s, %s, %s)"
            " on conflict (id) do nothing",
            (ctx.org.id, ctx.org.id, label, ctx.user.id, ctx.user.id),
        )
    else:
        # Also for a mapping-only save: the token moves, so another open form is stale.
        cur = await conn.execute(
            "update org_dashboard_settings"
            "   set funnel_last_step_label = %s, updated_by_user_id = %s, updated_at = now()"
            " where organization_id = %s and updated_at = %s",
            (label, ctx.user.id, ctx.org.id, current["updated_at"]),
        )
    if cur.rowcount == 0:
        raise _stale()
    for stage_id, step in changed_stages:
        await conn.execute(
            "update pipeline_stages set funnel_step = %s, updated_by_user_id = %s"
            " where organization_id = %s and id = %s",
            (step, ctx.user.id, ctx.org.id, stage_id),
        )
    keys = (["funnel_last_step_label"] if label_changed else []) + (
        ["funnel_step"] if changed_stages else []
    )
    await log_audit(
        conn,
        ctx,
        "org.settings_updated",
        target=("organization", ctx.org.id),
        metadata={"section": "dashboard", "keys": keys, "stages": len(changed_stages)},
    )
    return await funnel_settings(conn, ctx.org.id)
