"""Pipeline settings (Inställningar → Pipelines, #46): pipelines and their stages.

- A pipeline always keeps at least one open, one won and one lost stage
  (`pipeline_stage_categories`); the check runs after every change, inside the
  transaction, so a rejected change writes nothing.
- A stage's `key` and a pipeline's `kind` never change (`immutable_field`).
- Removing a stage or a pipeline that still has deals needs a target stage; the deals
  move with the #37 stage rules (`deals.relocate_stage_deals`), each with a history row.
- The org's last pipeline cannot be removed (`last_pipeline`).
- Edits carry `expected_updated_at`; a row that changed meanwhile is 409 `stale_write`.

Stages and pipelines are soft-deleted; the history trigger records every change. An
offert stays a stage (R7).
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from crm.core.errors import ApiError
from crm.kunder import deals
from crm.kunder.keys import unique_key
from crm.kunder.pipeline_templates import PIPELINE_TEMPLATES, StageTemplate
from crm.tenant.context import OrgContext
from crm.tenant.scoped import StaleWriteError, insert_scoped, update_scoped
from crm.tenant.tx import Connection

CATEGORIES = ("open", "won", "lost")
KINDS = ("sales", "sponsorship")

# "Tom": one open, one won and one lost stage.
BLANK_STAGES = (
    StageTemplate("new", "Ny", "New", "open", 10),
    StageTemplate("won", "Vunnen", "Won", "won", 100, "won"),
    StageTemplate("lost", "Förlorad", "Lost", "lost", 0),
)
TEMPLATES = (*PIPELINE_TEMPLATES, "blank")


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def _name(value: Any, field: str = "name") -> str:
    if not isinstance(value, str) or not " ".join(value.split()):
        raise invalid(field, "required")
    name = " ".join(value.split())
    if len(name) > 100:
        raise invalid(field, "too_long")
    return name


def _probability(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise invalid("probability")
    return value


def _category(value: Any) -> str:
    if value not in CATEGORIES:
        raise invalid("category")
    return str(value)


# --- reads -----------------------------------------------------------------------------


async def pipeline_row(conn: Connection, ctx: OrgContext, pipeline_id: UUID) -> dict[str, Any]:
    """A live pipeline of this organization, locked for the change, or 404."""
    cur = await conn.execute(
        "select * from pipelines where organization_id = %s and id = %s and deleted_at is null"
        " for update",
        (ctx.org.id, pipeline_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def stage_in_pipeline(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID, stage_id: UUID
) -> dict[str, Any]:
    """A live stage of the live pipeline, both locked for the change, or 404."""
    await pipeline_row(conn, ctx, pipeline_id)
    cur = await conn.execute(
        "select * from pipeline_stages where organization_id = %s and pipeline_id = %s"
        " and id = %s and deleted_at is null for update",
        (ctx.org.id, pipeline_id, stage_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def _live_stages(conn: Connection, ctx: OrgContext, pipeline_id: UUID) -> list[dict]:
    cur = await conn.execute(
        "select * from pipeline_stages where organization_id = %s and pipeline_id = %s"
        " and deleted_at is null order by position, name",
        (ctx.org.id, pipeline_id),
    )
    return [dict(row) for row in await cur.fetchall()]


async def deal_counts(conn: Connection, ctx: OrgContext) -> dict[str, int]:
    """Live deals per stage id, for the delete dialogs."""
    cur = await conn.execute(
        "select stage_id, count(*) as n from deals where organization_id = %s"
        " and deleted_at is null group by stage_id",
        (ctx.org.id,),
    )
    return {str(row["stage_id"]): int(row["n"]) for row in await cur.fetchall()}


async def _assert_categories(conn: Connection, ctx: OrgContext, pipeline_id: UUID) -> None:
    present = {stage["category"] for stage in await _live_stages(conn, ctx, pipeline_id)}
    if not set(CATEGORIES) <= present:
        raise ApiError(422, "pipeline_stage_categories")


def _check_token(row: Mapping[str, Any], expected_updated_at: datetime | None) -> None:
    if expected_updated_at is not None and row["updated_at"] != expected_updated_at:
        raise StaleWriteError


# --- pipelines -------------------------------------------------------------------------


async def create_pipeline(
    conn: Connection, ctx: OrgContext, *, name: Any, kind: Any, template: Any
) -> dict[str, Any]:
    """ "Ny pipeline": a pipeline of `kind` with the stages of `template` (#37's templates
    or `blank`). The first pipeline of the organization becomes its default."""
    name = _name(name)
    if kind not in KINDS:
        raise invalid("kind")
    if template not in TEMPLATES:
        raise invalid("template")
    cur = await conn.execute(
        "select default_locale, currency from organizations where id = %s", (ctx.org.id,)
    )
    org = await cur.fetchone()
    english = bool(org and org["default_locale"] == "en")
    cur = await conn.execute(
        "select coalesce(max(position), -1) + 1 as next,"
        " count(*) filter (where is_default) = 0 as no_default"
        " from pipelines where organization_id = %s and deleted_at is null",
        (ctx.org.id,),
    )
    top = await cur.fetchone()
    assert top is not None  # noqa: S101 - an aggregate always returns a row
    pipeline = await insert_scoped(
        conn,
        ctx,
        "pipelines",
        {
            "name": name,
            "kind": kind,
            "is_default": bool(top["no_default"]),
            "currency": (org["currency"] if org else None) or "SEK",
            "position": int(top["next"]),
        },
    )
    stages = BLANK_STAGES if template == "blank" else PIPELINE_TEMPLATES[template].stages
    for position, stage in enumerate(stages):
        await insert_scoped(
            conn,
            ctx,
            "pipeline_stages",
            {
                "pipeline_id": pipeline["id"],
                "key": stage.key,
                "name": stage.en if english else stage.sv,
                "category": stage.category,
                "probability": stage.probability,
                "position": position,
                "funnel_step": stage.funnel_step,
                # Template stages show in the UI language (#134); the pipeline's own
                # name is typed by the admin, so it has no key.
                "system_key": stage.system_key,
            },
        )
    return dict(pipeline)


async def update_pipeline(
    conn: Connection,
    ctx: OrgContext,
    pipeline_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime | None,
) -> dict[str, Any]:
    """Rename and/or make the default ("Standardpipeline"). `kind` never changes."""
    if "kind" in values or "currency" in values:
        raise ApiError(422, "immutable_field", details={"field": "kind"})
    current = await pipeline_row(conn, ctx, pipeline_id)
    _check_token(current, expected_updated_at)
    changes: dict[str, Any] = {}
    if "name" in values:
        changes["name"] = _name(values["name"])
    if values.get("is_default") is True and not current["is_default"]:
        await conn.execute(
            "update pipelines set is_default = false, updated_by_user_id = %s"
            " where organization_id = %s and is_default and deleted_at is null",
            (ctx.user.id, ctx.org.id),
        )
        changes["is_default"] = True
    elif values.get("is_default") is False and current["is_default"]:
        # There is always a default: choose another pipeline instead.
        raise invalid("is_default", "required")
    if not changes:
        return current
    row = await update_scoped(conn, ctx, "pipelines", pipeline_id, changes)
    assert row is not None  # noqa: S101 - locked above
    return dict(row)


async def _move_target(
    conn: Connection,
    ctx: OrgContext,
    target_id: UUID | None,
    *,
    kind: str,
    exclude: UUID | None = None,
) -> dict[str, Any] | None:
    """The target stage of a delete: live, in another live pipeline of the same kind (for
    a pipeline delete) or in the same pipeline (for a stage delete; see the caller)."""
    if target_id is None:
        return None
    cur = await conn.execute(
        "select s.*, p.kind from pipeline_stages s join pipelines p"
        " on p.id = s.pipeline_id and p.organization_id = s.organization_id"
        " where s.organization_id = %s and s.id = %s and s.deleted_at is null"
        " and p.deleted_at is null",
        (ctx.org.id, target_id),
    )
    row = await cur.fetchone()
    if row is None or row["id"] == exclude or row["kind"] != kind:
        raise invalid("move_to_stage_id", "not_found")
    return dict(row)


async def _live_deal_count(conn: Connection, ctx: OrgContext, stage_ids: Sequence[UUID]) -> int:
    cur = await conn.execute(
        "select count(*) as n from deals where organization_id = %s and stage_id = any(%s)"
        " and deleted_at is null",
        (ctx.org.id, list(stage_ids)),
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


async def delete_pipeline(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID, move_to_stage_id: UUID | None
) -> int:
    """Soft-delete the pipeline and its stages; its deals move to `move_to_stage_id`, a
    stage of another pipeline of the same kind. Returns how many deals moved."""
    current = await pipeline_row(conn, ctx, pipeline_id)
    cur = await conn.execute(
        "select count(*) as n from pipelines where organization_id = %s and deleted_at is null",
        (ctx.org.id,),
    )
    count = await cur.fetchone()
    if count is None or int(count["n"]) <= 1:
        raise ApiError(409, "last_pipeline")
    stage_ids = [stage["id"] for stage in await _live_stages(conn, ctx, pipeline_id)]
    target = await _move_target(conn, ctx, move_to_stage_id, kind=current["kind"])
    if target is not None and target["pipeline_id"] == pipeline_id:
        raise invalid("move_to_stage_id", "same_pipeline")
    live = await _live_deal_count(conn, ctx, stage_ids)
    if live and target is None:
        raise ApiError(409, "move_target_required", details={"deals": live})
    moved = 0
    if target is not None:
        # Also the stages removed earlier: deals in the Papperskorg may still point there.
        cur = await conn.execute(
            "select id from pipeline_stages where organization_id = %s and pipeline_id = %s",
            (ctx.org.id, pipeline_id),
        )
        all_stage_ids = [row["id"] for row in await cur.fetchall()]
        moved = await deals.relocate_stage_deals(conn, ctx, all_stage_ids, target["id"])
    await conn.execute(
        "update pipeline_stages set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and pipeline_id = %s"
        " and deleted_at is null",
        (ctx.user.id, ctx.user.id, ctx.org.id, pipeline_id),
    )
    await conn.execute(
        "update pipelines set deleted_at = now(), deleted_by_user_id = %s, is_default = false,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, pipeline_id),
    )
    if current["is_default"]:
        # The default moves to the target's pipeline, or else the first one left.
        await conn.execute(
            "update pipelines set is_default = true, updated_by_user_id = %s"
            " where id = (select id from pipelines where organization_id = %s"
            " and deleted_at is null order by (id = %s) desc, position, name limit 1)",
            (
                ctx.user.id,
                ctx.org.id,
                target["pipeline_id"] if target is not None else None,
            ),
        )
    return moved


# --- stages ----------------------------------------------------------------------------


async def create_stage(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID, values: Mapping[str, Any]
) -> dict[str, Any]:
    """ "Nytt steg": open stages go after the last open stage, closed ones at the end."""
    await pipeline_row(conn, ctx, pipeline_id)
    name = _name(values.get("name"))
    category = _category(values.get("category", "open"))
    probability = _probability(values.get("probability"))
    if probability is None:
        probability = {"open": 50, "won": 100, "lost": 0}[category]
    stages = await _live_stages(conn, ctx, pipeline_id)
    cur = await conn.execute(
        "select key from pipeline_stages where organization_id = %s and pipeline_id = %s",
        (ctx.org.id, pipeline_id),
    )
    taken = {row["key"] for row in await cur.fetchall()}
    key = unique_key(name, taken=taken, fallback="stage")
    if category == "open":
        index = max((i + 1 for i, s in enumerate(stages) if s["category"] == "open"), default=0)
    else:
        index = len(stages)
    ordered = [s["id"] for s in stages]
    row = await insert_scoped(
        conn,
        ctx,
        "pipeline_stages",
        {
            "pipeline_id": pipeline_id,
            "key": key,
            "name": name,
            "category": category,
            "probability": probability,
            "color": values.get("color"),
            "position": len(stages),
            # A won stage is the funnel's last step (#98) until an admin maps it otherwise.
            "funnel_step": "won" if category == "won" else None,
        },
    )
    ordered.insert(index, row["id"])
    await _write_positions(conn, ctx, pipeline_id, ordered)
    return dict(row)


async def update_stage(
    conn: Connection,
    ctx: OrgContext,
    pipeline_id: UUID,
    stage_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime | None,
) -> dict[str, Any]:
    """Inline edit of Namn, Kategori, Sannolikhet and Färg. `key` never changes."""
    if "key" in values:
        raise ApiError(422, "immutable_field", details={"field": "key"})
    current = await stage_in_pipeline(conn, ctx, pipeline_id, stage_id)
    _check_token(current, expected_updated_at)
    changes: dict[str, Any] = {}
    if "name" in values:
        changes["name"] = _name(values["name"])
    if "category" in values:
        changes["category"] = _category(values["category"])
    if "probability" in values:
        changes["probability"] = _probability(values["probability"])
    if "color" in values:
        changes["color"] = values["color"]
    changes = {k: v for k, v in changes.items() if current[k] != v}
    if not changes:
        return current
    row = await update_scoped(conn, ctx, "pipeline_stages", stage_id, changes)
    assert row is not None  # noqa: S101 - locked above
    await _assert_categories(conn, ctx, pipeline_id)
    return dict(row)


async def delete_stage(
    conn: Connection,
    ctx: OrgContext,
    pipeline_id: UUID,
    stage_id: UUID,
    move_to_stage_id: UUID | None,
) -> int:
    """ "Ta bort steg": its deals move to `move_to_stage_id` (same pipeline) first."""
    current = await stage_in_pipeline(conn, ctx, pipeline_id, stage_id)
    pipeline = await pipeline_row(conn, ctx, pipeline_id)
    target = await _move_target(
        conn, ctx, move_to_stage_id, kind=pipeline["kind"], exclude=current["id"]
    )
    if target is not None and target["pipeline_id"] != pipeline_id:
        raise invalid("move_to_stage_id", "other_pipeline")
    live = await _live_deal_count(conn, ctx, [stage_id])
    if live and target is None:
        raise ApiError(409, "move_target_required", details={"deals": live})
    moved = 0
    if target is not None:
        moved = await deals.relocate_stage_deals(conn, ctx, [stage_id], target["id"])
    await conn.execute(
        "update pipeline_stages set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, stage_id),
    )
    await _assert_categories(conn, ctx, pipeline_id)
    return moved


async def _write_positions(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID, ordered: Sequence[UUID]
) -> None:
    # `position` is excluded from history: reordering writes no history rows.
    for position, stage_id in enumerate(ordered):
        await conn.execute(
            "update pipeline_stages set position = %s where organization_id = %s"
            " and pipeline_id = %s and id = %s and position is distinct from %s",
            (position, ctx.org.id, pipeline_id, stage_id, position),
        )


async def reorder_stages(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID, stage_ids: Sequence[UUID]
) -> None:
    """The pipeline's live stages in the new order; exactly those ids, each once."""
    await pipeline_row(conn, ctx, pipeline_id)
    live = {stage["id"] for stage in await _live_stages(conn, ctx, pipeline_id)}
    if len(stage_ids) != len(set(stage_ids)) or set(stage_ids) != live:
        raise invalid("stage_ids", "mismatch")
    await _write_positions(conn, ctx, pipeline_id, stage_ids)
