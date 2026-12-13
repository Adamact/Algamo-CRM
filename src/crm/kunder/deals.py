"""Pipelines and deals (Affärer, #37).

- `list_pipelines`: every live pipeline with its stages, for all members.
- `create_deal`, `update_deal_fields` (inline, through `update_fields`), `update_deal_form`
  (full form with `expected_updated_at`) and `move_deal_to_stage` (kanban, #45).
- Stage rules: a won or lost stage sets `closed_at`; back to an open stage clears
  `closed_at` and `lost_reason`; every stage change sets `stage_changed_at`. A stage
  from another pipeline moves the deal to that pipeline.
- `on_deal_stage_changed(callback)`: callbacks run in the move's transaction as
  `callback(conn, ctx, deal_id, old_stage, new_stage)`; an exception rolls the move back.
- A contact who belongs to another company than the deal's is a warning
  (`contact_other_company`), not an error.

Amounts are integer öre. "Offert skickad" is a stage (R7); quotes are their own records
(crm.kunder.quotes), whose sync moves a deal there when a quote is sent.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from crm.auth.permissions import permissions_for
from crm.core.errors import ApiError
from crm.domain.money import InvalidAmount, annualized_amount, parse_swedish_amount
from crm.entities import soft_delete as trash
from crm.entities.ownership import can_own_records
from crm.kunder import custom_fields
from crm.kunder.conflicts import FieldChange, update_fields
from crm.kunder.fractional import key_between
from crm.kunder.presenting import audit_fields, user_names
from crm.privacy.activity import touch_contact_activity
from crm.tenant.context import OrgContext
from crm.tenant.scoped import StaleWriteError, fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.tx import Connection

TABLE = "deals"
ENTITY = "deal"
INTERVALS = ("one_time", "monthly", "yearly")
EDITABLE = (
    "name",
    "pipeline_id",
    "stage_id",
    "company_id",
    "primary_contact_id",
    "amount_minor",
    "amount",
    "currency",
    "amount_interval",
    "expected_close_date",
    "probability",
    "owner_user_id",
    "lost_reason",
    "description",
    # Sponsorship deals only (#49, crm.kunder.sponsorship).
    "sponsorship_package_id",
    "season",
)

StageHook = Callable[
    [Connection, OrgContext, UUID, dict[str, Any], dict[str, Any]], Awaitable[None]
]
_stage_hooks: list[StageHook] = []


def on_deal_stage_changed(callback: StageHook) -> StageHook:
    """Run `callback(conn, ctx, deal_id, old_stage, new_stage)` inside every stage change's
    transaction (FUP stops follow-ups when a deal is won). Usable as a decorator."""
    _stage_hooks.append(callback)
    return callback


def remove_deal_stage_hook(callback: StageHook) -> None:
    """For tests."""
    if callback in _stage_hooks:
        _stage_hooks.remove(callback)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


# --- pipelines and stages --------------------------------------------------------------


async def list_pipelines(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select id, name, kind, is_default, currency, position, updated_at, system_key"
        " from pipelines"
        " where organization_id = %s and deleted_at is null order by position, name",
        (ctx.org.id,),
    )
    pipelines = [dict(row) for row in await cur.fetchall()]
    # `updated_at` is the optimistic-concurrency token of the pipeline settings (#46).
    cur = await conn.execute(
        "select id, pipeline_id, key, name, category, probability, color, position, updated_at,"
        " system_key from pipeline_stages where organization_id = %s and deleted_at is null"
        " order by position, name",
        (ctx.org.id,),
    )
    stages: dict[UUID, list[dict[str, Any]]] = {}
    for row in await cur.fetchall():
        stage = dict(row)
        stages.setdefault(stage.pop("pipeline_id"), []).append({**stage, "id": str(stage["id"])})
    return [{**p, "id": str(p["id"]), "stages": stages.get(p["id"], [])} for p in pipelines]


async def stage_row(conn: Connection, ctx: OrgContext, stage_id: UUID) -> dict[str, Any]:
    """A live stage of this organization with its pipeline's currency, or 422."""
    cur = await conn.execute(
        "select s.id, s.pipeline_id, s.key, s.name, s.category, s.probability, p.currency"
        " from pipeline_stages s join pipelines p"
        " on p.id = s.pipeline_id and p.organization_id = s.organization_id"
        " where s.organization_id = %s and s.id = %s and s.deleted_at is null"
        " and p.deleted_at is null",
        (ctx.org.id, stage_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise invalid("stage_id", "not_found")
    return dict(row)


async def _default_stage(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID | None
) -> dict[str, Any]:
    """The first open stage of the pipeline (the default pipeline if none is given)."""
    cur = await conn.execute(
        "select s.id from pipeline_stages s join pipelines p"
        " on p.id = s.pipeline_id and p.organization_id = s.organization_id"
        " where s.organization_id = %s and s.deleted_at is null and p.deleted_at is null"
        " and s.category = 'open' and (p.id = %s or (%s::uuid is null and p.is_default))"
        " order by s.position limit 1",
        (ctx.org.id, pipeline_id, pipeline_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise invalid("pipeline_id" if pipeline_id else "stage_id", "not_found")
    return await stage_row(conn, ctx, row["id"])


async def _position_after_last(conn: Connection, ctx: OrgContext, stage_id: UUID) -> str:
    cur = await conn.execute(
        "select max(position) as last from deals where organization_id = %s and stage_id = %s"
        " and deleted_at is null",
        (ctx.org.id, stage_id),
    )
    row = await cur.fetchone()
    return key_between(row["last"] if row else None, None)


# --- validation ------------------------------------------------------------------------


def _text(field: str, value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid(field)
    text = value.strip()
    if len(text) > limit:
        raise invalid(field, "too_long")
    return text or None


def _uuid(field: str, value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise invalid(field) from None


async def _live(conn: Connection, ctx: OrgContext, table: str, field: str, id_: UUID) -> None:
    query = {
        "companies": "select 1 from companies where organization_id = %s and id = %s"
        " and deleted_at is null",
        "people": "select 1 from people where organization_id = %s and id = %s"
        " and deleted_at is null",
    }[table]
    cur = await conn.execute(query, (ctx.org.id, id_))
    if await cur.fetchone() is None:
        raise invalid(field, "not_found")


async def clean(conn: Connection, ctx: OrgContext, values: Mapping[str, Any]) -> dict[str, Any]:
    """Validated values for the given fields; pipeline and stage are checked by the caller."""
    unknown = set(values) - set(EDITABLE)
    if unknown:
        raise invalid(sorted(unknown)[0], "unknown")
    out: dict[str, Any] = {}
    for field, value in values.items():
        if field == "name":
            name = _text("name", value, 200)
            if name is None:
                raise invalid("name", "required")
            out["name"] = name
        elif field in ("pipeline_id", "stage_id"):
            out[field] = _uuid(field, value)
        elif field == "company_id":
            company = _uuid(field, value)
            if company is not None:
                await _live(conn, ctx, "companies", field, company)
            out[field] = company
        elif field == "primary_contact_id":
            contact = _uuid(field, value)
            if contact is not None:
                await _live(conn, ctx, "people", field, contact)
            out[field] = contact
        elif field == "amount":
            # Text as typed ("1 990 kr") -> öre.
            if value is None or (isinstance(value, str) and not value.strip()):
                out["amount_minor"] = None
            else:
                try:
                    out["amount_minor"] = parse_swedish_amount(str(value))
                except InvalidAmount:
                    raise invalid("amount") from None
        elif field == "amount_minor":
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise invalid("amount_minor")
            out[field] = value
        elif field == "currency":
            code = _text("currency", value, 3)
            if code is None or len(code) != 3 or not code.isalpha():
                raise invalid("currency")
            out[field] = code.upper()
        elif field == "amount_interval":
            if value not in INTERVALS:
                raise invalid("amount_interval")
            out[field] = value
        elif field == "expected_close_date":
            if value is None or isinstance(value, date):
                out[field] = value
            else:
                try:
                    out[field] = date.fromisoformat(str(value))
                except ValueError:
                    raise invalid(field) from None
        elif field == "probability":
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100
            ):
                raise invalid("probability")
            out[field] = value
        elif field == "owner_user_id":
            owner = _uuid(field, value)
            if owner is not None and not await can_own_records(conn, ctx, owner):
                raise ApiError(422, "owner_not_assignable")
            out[field] = owner
        elif field == "lost_reason":
            out[field] = _text(field, value, 2000)
        elif field == "description":
            out[field] = _text(field, value, 10_000)
        elif field == "sponsorship_package_id":
            out[field] = _uuid(field, value)
        elif field == "season":
            from crm.kunder.sponsorship import parse_season

            out[field] = parse_season(value)
    return out


async def _check_sponsorship(
    conn: Connection,
    ctx: OrgContext,
    pipeline_id: UUID,
    cleaned: Mapping[str, Any],
    current: Mapping[str, Any] | None,
) -> None:
    from crm.kunder.sponsorship import check_deal_values

    await check_deal_values(conn, ctx, pipeline_id, cleaned, current)


def _transition(
    current: Mapping[str, Any] | None, new_stage: Mapping[str, Any], lost_reason: str | None
) -> dict[str, Any]:
    """The columns a move to `new_stage` sets (closed_at, lost_reason, stage_changed_at)."""
    now = datetime.now(UTC)
    old_category = None if current is None else current.get("_category")
    closed = new_stage["category"] in ("won", "lost")
    out: dict[str, Any] = {
        "stage_id": new_stage["id"],
        "pipeline_id": new_stage["pipeline_id"],
        "stage_changed_at": now,
    }
    if closed:
        if old_category != new_stage["category"] or current is None or not current["closed_at"]:
            out["closed_at"] = now
    else:
        out["closed_at"] = None
    if new_stage["category"] == "lost":
        out["lost_reason"] = (
            lost_reason
            if lost_reason is not None
            else (current["lost_reason"] if current is not None else None)
        )
    else:
        out["lost_reason"] = None
    return out


async def warnings_for(conn: Connection, ctx: OrgContext, deal: Mapping[str, Any]) -> list[str]:
    if not deal.get("primary_contact_id") or not deal.get("company_id"):
        return []
    cur = await conn.execute(
        "select company_id from people where organization_id = %s and id = %s",
        (ctx.org.id, deal["primary_contact_id"]),
    )
    row = await cur.fetchone()
    if row and row["company_id"] and row["company_id"] != deal["company_id"]:
        return ["contact_other_company"]
    return []


async def _run_hooks(
    conn: Connection, ctx: OrgContext, deal_id: UUID, old: dict[str, Any], new: dict[str, Any]
) -> None:
    for hook in list(_stage_hooks):
        await hook(conn, ctx, deal_id, old, new)


# --- deals -----------------------------------------------------------------------------


_LIVE_DEAL = (
    "select d.*, s.category as _category from deals d join pipeline_stages s"
    " on s.id = d.stage_id and s.organization_id = d.organization_id"
    " where d.organization_id = %s and d.id = %s and d.deleted_at is null"
)
_LIVE_DEAL_LOCK = _LIVE_DEAL + " for update of d"


async def live_deal(
    conn: Connection, ctx: OrgContext, deal_id: UUID, *, lock: bool = False
) -> dict[str, Any]:
    cur = await conn.execute(_LIVE_DEAL_LOCK if lock else _LIVE_DEAL, (ctx.org.id, deal_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def create_deal(
    conn: Connection, ctx: OrgContext, values: Mapping[str, Any]
) -> dict[str, Any]:
    values = dict(values)
    custom_raw = values.pop("custom_fields", None)
    cleaned = await clean(conn, ctx, values)
    stage_id = cleaned.pop("stage_id", None)
    pipeline_id = cleaned.pop("pipeline_id", None)
    stage = (
        await stage_row(conn, ctx, stage_id)
        if stage_id
        else await _default_stage(conn, ctx, pipeline_id)
    )
    if pipeline_id is not None and pipeline_id != stage["pipeline_id"]:
        raise invalid("stage_id", "other_pipeline")
    if "name" not in cleaned:
        raise invalid("name", "required")
    await _check_sponsorship(conn, ctx, stage["pipeline_id"], cleaned, None)
    cleaned.setdefault("currency", stage["currency"])
    lost_reason = cleaned.pop("lost_reason", None)
    row = {
        **cleaned,
        **_transition(None, stage, lost_reason),
        "position": await _position_after_last(conn, ctx, stage["id"]),
    }
    if stage["category"] not in ("won", "lost"):
        row.pop("closed_at", None)
    row |= await custom_fields.values_for_create(conn, ctx, ENTITY, custom_raw)
    await touch_contact_activity(conn, ctx.org.id, row.get("primary_contact_id"))
    return dict(await insert_scoped(conn, ctx, TABLE, row))


async def _stage_change(
    conn: Connection,
    ctx: OrgContext,
    current: dict[str, Any],
    cleaned: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Resolve a pipeline/stage change in `cleaned`; returns (new stage, extra columns)."""
    stage_id = cleaned.pop("stage_id", current["stage_id"])
    pipeline_id = cleaned.pop("pipeline_id", current["pipeline_id"])
    if stage_id is None:
        raise invalid("stage_id", "required")
    if stage_id == current["stage_id"] and pipeline_id == current["pipeline_id"]:
        return None, {}
    stage = await stage_row(conn, ctx, stage_id)
    if pipeline_id != stage["pipeline_id"]:
        # Changing the pipeline needs a stage of the new pipeline in the same request.
        raise invalid("stage_id", "other_pipeline")
    extra = _transition(current, stage, cleaned.pop("lost_reason", None))
    extra["position"] = await _position_after_last(conn, ctx, stage["id"])
    return stage, extra


async def _old_stage(conn: Connection, ctx: OrgContext, stage_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select id, pipeline_id, key, name, category, probability from pipeline_stages"
        " where organization_id = %s and id = %s",
        (ctx.org.id, stage_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else {"id": stage_id}


async def _touch_contact(conn: Connection, ctx: OrgContext, deal_id: UUID) -> None:
    """A change of a deal is activity on its contact (Gallring, #117)."""
    cur = await conn.execute(
        "select primary_contact_id from deals where organization_id = %s and id = %s",
        (ctx.org.id, deal_id),
    )
    row = await cur.fetchone()
    if row is not None:
        await touch_contact_activity(conn, ctx.org.id, row["primary_contact_id"])


async def update_deal_fields(
    conn: Connection,
    ctx: OrgContext,
    deal_id: UUID,
    changes: Sequence[tuple[str, Any, Any]],
) -> dict[str, Any]:
    """Inline edit: `(field, expected, value)` per changed field (409 on a conflict)."""
    await _touch_contact(conn, ctx, deal_id)
    custom, changes = custom_fields.split_custom(changes)
    if custom:  # cf_<key> fields (#47), each key on its own
        await custom_fields.apply_changes(conn, ctx, ENTITY, deal_id, custom)
        if not changes:
            return await live_deal(conn, ctx, deal_id)
    current = await live_deal(conn, ctx, deal_id, lock=True)
    cleaned = await clean(conn, ctx, {field: value for field, _, value in changes})
    expected = {field: exp for field, exp, _ in changes}
    if "amount" in expected:
        expected["amount_minor"] = current["amount_minor"]
    stage, extra = await _stage_change(conn, ctx, current, cleaned)
    await _check_sponsorship(
        conn, ctx, stage["pipeline_id"] if stage else current["pipeline_id"], cleaned, current
    )
    field_changes = [
        FieldChange(field, expected.get(field, current[field]), value)
        for field, value in {**cleaned, **extra}.items()
        if field in expected or field in extra
    ]
    if not field_changes:
        return current
    row = await update_fields(conn, ctx, TABLE, deal_id, field_changes)
    if stage is not None:
        await _run_hooks(
            conn, ctx, deal_id, await _old_stage(conn, ctx, current["stage_id"]), stage
        )
    return row


async def update_deal_form(
    conn: Connection,
    ctx: OrgContext,
    deal_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime,
) -> dict[str, Any]:
    """Full-form save, guarded by `expected_updated_at` (409 `stale_write`)."""
    current = await live_deal(conn, ctx, deal_id, lock=True)
    if current["updated_at"] != expected_updated_at:
        raise StaleWriteError
    await touch_contact_activity(conn, ctx.org.id, current.get("primary_contact_id"))
    values = dict(values)
    custom_raw = values.pop("custom_fields", None)
    cleaned = await clean(conn, ctx, values)
    stage, extra = await _stage_change(conn, ctx, current, cleaned)
    await _check_sponsorship(
        conn, ctx, stage["pipeline_id"] if stage else current["pipeline_id"], cleaned, current
    )
    if stage is None and "lost_reason" in cleaned and current["_category"] != "lost":
        cleaned["lost_reason"] = None
    row = await update_scoped(
        conn, ctx, TABLE, deal_id, {**cleaned, **extra}, expected_updated_at=expected_updated_at
    )
    if row is None:
        raise ApiError(404, "not_found")
    if stage is not None:
        await _run_hooks(
            conn, ctx, deal_id, await _old_stage(conn, ctx, current["stage_id"]), stage
        )
    if custom_raw is not None:
        await custom_fields.save_form_values(conn, ctx, ENTITY, deal_id, custom_raw)
        return await live_deal(conn, ctx, deal_id)
    return dict(row)


async def _neighbour_key(
    conn: Connection, ctx: OrgContext, deal_id: UUID | None, stage_id: UUID
) -> str | None:
    if deal_id is None:
        return None
    cur = await conn.execute(
        "select position from deals where organization_id = %s and id = %s and stage_id = %s"
        " and deleted_at is null",
        (ctx.org.id, deal_id, stage_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise invalid("after_id", "not_found")
    return str(row["position"])


async def _rebalance_if_long(
    conn: Connection, ctx: OrgContext, stage_id: UUID, position: str
) -> bool:
    """Repeated moves between the same neighbours grow the key; past ~50 characters the
    stage's keys are rewritten evenly (#45)."""
    from crm.kunder.deals_board import REBALANCE_LENGTH, rebalance_stage

    if len(position) <= REBALANCE_LENGTH:
        return False
    await rebalance_stage(conn, ctx, stage_id)
    return True


async def move_deal_to_stage(
    conn: Connection,
    ctx: OrgContext,
    deal_id: UUID,
    stage_id: UUID,
    *,
    expected_updated_at: datetime,
    after_id: UUID | None = None,
    before_id: UUID | None = None,
    lost_reason: str | None = None,
) -> dict[str, Any]:
    """Move to `stage_id` (any pipeline of the org), between the neighbours `after_id` and
    `before_id` in that stage (the end if neither). A stale `expected_updated_at` is 409."""
    current = await live_deal(conn, ctx, deal_id, lock=True)
    if current["updated_at"] != expected_updated_at:
        raise StaleWriteError
    stage = await stage_row(conn, ctx, stage_id)
    after = await _neighbour_key(conn, ctx, after_id, stage["id"])
    before = await _neighbour_key(conn, ctx, before_id, stage["id"])
    if after is None and before is None:
        position = await _position_after_last(conn, ctx, stage["id"])
    else:
        try:
            position = key_between(after, before)
        except ValueError:
            raise invalid("after_id", "order") from None
    if stage["id"] == current["stage_id"]:
        # Only the order changes: no history row (position is excluded).
        await conn.execute(
            "update deals set position = %s where organization_id = %s and id = %s",
            (position, ctx.org.id, deal_id),
        )
        await _rebalance_if_long(conn, ctx, stage["id"], position)
        return await live_deal(conn, ctx, deal_id)
    values = {
        **_transition(current, stage, _text("lost_reason", lost_reason, 2000)),
        "position": position,
    }
    row = await update_scoped(conn, ctx, TABLE, deal_id, values)
    if row is None:
        raise ApiError(404, "not_found")
    await _run_hooks(conn, ctx, deal_id, await _old_stage(conn, ctx, current["stage_id"]), stage)
    if await _rebalance_if_long(conn, ctx, stage["id"], position):
        return await live_deal(conn, ctx, deal_id)
    return dict(row)


async def relocate_stage_deals(
    conn: Connection, ctx: OrgContext, from_stage_ids: Sequence[UUID], stage_id: UUID
) -> int:
    """Move every deal in `from_stage_ids` to the live stage `stage_id` (pipeline settings,
    #46: removing a stage or a pipeline). Live deals follow the stage rules, get a history
    row and run the stage hooks; deals in the Papperskorg move along so none of them
    points at a removed stage. Returns how many live deals moved."""
    stage = await stage_row(conn, ctx, stage_id)
    cur = await conn.execute(
        "select d.*, s.category as _category from deals d join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.stage_id = any(%s) and d.deleted_at is null"
        " order by s.position, d.position, d.id for update of d",
        (ctx.org.id, list(from_stage_ids)),
    )
    rows = [dict(row) for row in await cur.fetchall()]
    position = await _position_after_last(conn, ctx, stage["id"])
    for current in rows:
        values = {**_transition(current, stage, None), "position": position}
        await update_scoped(conn, ctx, TABLE, current["id"], values)
        await _run_hooks(
            conn, ctx, current["id"], await _old_stage(conn, ctx, current["stage_id"]), stage
        )
        position = key_between(position, None)
    await conn.execute(
        "update deals set pipeline_id = %s, stage_id = %s, updated_by_user_id = %s"
        " where organization_id = %s and stage_id = any(%s) and deleted_at is not null",
        (stage["pipeline_id"], stage["id"], ctx.user.id, ctx.org.id, list(from_stage_ids)),
    )
    return len(rows)


async def move_deals(
    conn: Connection,
    ctx: OrgContext,
    deal_ids: Sequence[UUID],
    stage_id: UUID,
    lost_reason: str | None = None,
) -> list[dict[str, Any]]:
    """Bulk "Flytta till steg" (#44): every live deal of `deal_ids` (locked in id order)
    not already in `stage_id` moves there with the stage rules and the stage hooks; a lost
    stage gets `lost_reason` on all of them. Returns `{id, previous_stage_id,
    previous_lost_reason}` per moved deal."""
    stage = await stage_row(conn, ctx, stage_id)
    cur = await conn.execute(
        "select d.*, s.category as _category from deals d join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.id = any(%s) and d.deleted_at is null"
        " order by d.id for update of d",
        (ctx.org.id, list(deal_ids)),
    )
    rows = [dict(row) for row in await cur.fetchall() if row["stage_id"] != stage["id"]]
    moved = []
    position = await _position_after_last(conn, ctx, stage["id"])
    reason = _text("lost_reason", lost_reason, 2000)
    for current in rows:
        values = {**_transition(current, stage, reason), "position": position}
        await update_scoped(conn, ctx, TABLE, current["id"], values)
        await _run_hooks(
            conn, ctx, current["id"], await _old_stage(conn, ctx, current["stage_id"]), stage
        )
        moved.append(
            {
                "id": current["id"],
                "previous_stage_id": current["stage_id"],
                "previous_lost_reason": current["lost_reason"],
            }
        )
        position = key_between(position, None)
    return moved


async def delete_deal(conn: Connection, ctx: OrgContext, deal_id: UUID) -> None:
    if not await trash.soft_delete(conn, ctx, ENTITY, [deal_id]):
        raise ApiError(404, "not_found")


async def restore_deal(conn: Connection, ctx: OrgContext, deal_id: UUID) -> None:
    result = await trash.restore(conn, ctx, ENTITY, [deal_id], restore_parents=False)
    if deal_id in result.restored:
        return
    failure = result.failed.get(deal_id)
    if failure is None:
        raise ApiError(404, "not_found")
    code = str(failure.get("code"))
    raise ApiError(403 if code == "forbidden" else 409, code, details=failure)


# --- presenting ------------------------------------------------------------------------


async def _newsletter_suppressed(
    conn: Connection, ctx: OrgContext, person_ids: list[UUID]
) -> set[UUID]:
    """Primary contacts under an open marketing suppression (#139); none on a server
    without GDPR_SUPPRESSION_KEY."""
    from crm.core.config import get_settings
    from crm.gdpr.email_hash import SuppressionKeyMissing
    from crm.newsletter.status import suppressed_among

    try:
        return await suppressed_among(conn, get_settings(), ctx.org.id, person_ids)
    except SuppressionKeyMissing:
        return set()


async def present(
    conn: Connection, ctx: OrgContext, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    def ids(field: str) -> list[UUID]:
        return list({row[field] for row in rows if row[field]})

    names = await user_names(conn, rows)

    cur = await conn.execute(
        "select s.id, s.name, s.key, s.category, s.probability, s.system_key,"
        " p.name as pipeline_name, p.kind as pipeline_kind, p.system_key as pipeline_system_key"
        " from pipeline_stages s join pipelines p"
        " on p.id = s.pipeline_id and p.organization_id = s.organization_id"
        " where s.organization_id = %s and s.id = any(%s)",
        (ctx.org.id, ids("stage_id")),
    )
    stages = {r["id"]: dict(r) for r in await cur.fetchall()}
    cur = await conn.execute(
        "select id, name, deleted_at is not null as deleted from companies"
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, ids("company_id")),
    )
    companies = {
        r["id"]: {"id": str(r["id"]), "name": r["name"], "deleted": r["deleted"]}
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select p.id, p.company_id, p.deleted_at is not null as deleted, p.do_not_contact,"
        " coalesce(nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), ''),"
        " (select e.email from person_emails e where e.person_id = p.id and e.is_primary"
        " and e.deleted_at is null limit 1)) as name"
        " from people p where p.organization_id = %s and p.id = any(%s)",
        (ctx.org.id, ids("primary_contact_id")),
    )
    contacts = {r["id"]: dict(r) for r in await cur.fetchall()}
    suppressed = await _newsletter_suppressed(conn, ctx, list(contacts))
    # Sponsorship (#49): the package and how many live contributions decide the amount.
    cur = await conn.execute(
        "select id, name, is_active from sponsorship_packages"
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, list({row.get("sponsorship_package_id") for row in rows} - {None})),
    )
    packages = {
        r["id"]: {"id": str(r["id"]), "name": r["name"], "is_active": r["is_active"]}
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select deal_id, count(*) as n from deal_contributions where organization_id = %s"
        " and deal_id = any(%s) and deleted_at is null group by deal_id",
        (ctx.org.id, ids("id")),
    )
    contribution_counts = {r["deal_id"]: int(r["n"]) for r in await cur.fetchall()}
    cur = await conn.execute(
        "select u.id, u.display_name, m.status, m.role from users u"
        " left join memberships m on m.user_id = u.id and m.organization_id = %s"
        " where u.id = any(%s)",
        (ctx.org.id, ids("owner_user_id")),
    )
    owners = {
        o["id"]: {
            "id": str(o["id"]),
            "name": o["display_name"],
            "active": o["status"] == "active",
            "read_only": o["role"] is not None
            and "records.write" not in permissions_for(o["role"]),
        }
        for o in await cur.fetchall()
    }
    out = []
    for row in rows:
        stage = stages.get(row["stage_id"], {})
        contact = contacts.get(row["primary_contact_id"])
        out.append(
            {
                "id": str(row["id"]),
                "name": row["name"],
                "pipeline_id": str(row["pipeline_id"]),
                "pipeline_name": stage.get("pipeline_name"),
                "pipeline_kind": stage.get("pipeline_kind"),
                # Seeded and not renamed (#134): shown as `systemValues.<key>`.
                "pipeline_system_key": stage.get("pipeline_system_key"),
                "season": row.get("season"),
                "sponsorship_package_id": str(row["sponsorship_package_id"])
                if row.get("sponsorship_package_id")
                else None,
                "sponsorship_package": packages.get(row.get("sponsorship_package_id")),
                "contribution_count": contribution_counts.get(row["id"], 0),
                "stage_id": str(row["stage_id"]),
                "stage": {
                    "id": str(row["stage_id"]),
                    "name": stage.get("name"),
                    "system_key": stage.get("system_key"),
                    "key": stage.get("key"),
                    "category": stage.get("category"),
                    "probability": stage.get("probability"),
                },
                "amount_minor": row["amount_minor"],
                "currency": row["currency"],
                "amount_interval": row["amount_interval"],
                "annualized_minor": annualized_amount(row["amount_minor"], row["amount_interval"]),
                "expected_close_date": row["expected_close_date"].isoformat()
                if row["expected_close_date"]
                else None,
                "probability": row["probability"],
                # Nästa uppföljning (#93).
                "next_follow_up_date": row["next_follow_up_date"].isoformat()
                if row["next_follow_up_date"]
                else None,
                "effective_probability": row["probability"]
                if row["probability"] is not None
                else stage.get("probability"),
                "company_id": str(row["company_id"]) if row["company_id"] else None,
                "company": companies.get(row["company_id"]),
                "primary_contact_id": str(row["primary_contact_id"])
                if row["primary_contact_id"]
                else None,
                "primary_contact": {
                    "id": str(contact["id"]),
                    "name": contact["name"],
                    "deleted": contact["deleted"],
                    # "Kontakta inte" (#111): shown on the kanban card.
                    "do_not_contact": contact["do_not_contact"],
                    # "Spärrad för utskick" (#139): a marketing suppression hits them.
                    "newsletter_suppressed": contact["id"] in suppressed,
                }
                if contact
                else None,
                "stage_changed_at": row["stage_changed_at"].isoformat(),
                "closed_at": row["closed_at"].isoformat() if row["closed_at"] else None,
                "lost_reason": row["lost_reason"],
                "description": row["description"],
                "position": row["position"],
                "owner_user_id": str(row["owner_user_id"]) if row["owner_user_id"] else None,
                "owner": owners.get(row["owner_user_id"]),
                "created_at": row["created_at"].isoformat(),
                "updated_at": row["updated_at"].isoformat(),
                **audit_fields(row, names),
            }
        )
    return await custom_fields.decorate(conn, ctx, ENTITY, rows, out)


async def list_deals(
    conn: Connection,
    ctx: OrgContext,
    *,
    q: str | None,
    pipeline_id: UUID | None,
    company_id: UUID | None,
    contact_id: UUID | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    """Live deals by pipeline, stage order and kanban position."""
    params: dict[str, Any] = {"org": ctx.org.id, "limit": limit, "offset": offset}
    where = "d.organization_id = %(org)s and d.deleted_at is null"
    for name, value, column in (
        ("pipeline", pipeline_id, "pipeline_id"),
        ("company", company_id, "company_id"),
        ("contact", contact_id, "primary_contact_id"),
    ):
        if value is not None:
            where += f" and d.{column} = %({name})s"
            params[name] = value
    if q and q.strip():
        where += " and f_unaccent(lower(d.name)) like '%%' || f_unaccent(lower(%(q)s)) || '%%'"
        params["q"] = q.strip()
    cur = await conn.execute(
        f"select count(*) as n from deals d where {where}",  # noqa: S608 - fixed fragments
        params,
    )
    total = await cur.fetchone()
    cur = await conn.execute(
        "select d.* from deals d"  # noqa: S608 - fixed fragments
        " join pipelines p on p.id = d.pipeline_id and p.organization_id = d.organization_id"
        " join pipeline_stages s on s.id = d.stage_id and s.organization_id = d.organization_id"
        f" where {where} order by p.position, s.position, d.position, d.id"
        " limit %(limit)s offset %(offset)s",
        params,
    )
    rows = await cur.fetchall()
    return await present(conn, ctx, rows), int(total["n"]) if total else 0


async def get_deal(conn: Connection, ctx: OrgContext, deal_id: UUID) -> dict[str, Any]:
    row = await fetch_one_scoped(conn, ctx, TABLE, deal_id)
    if row is None:
        raise ApiError(404, "not_found")
    [deal] = await present(conn, ctx, [row])
    return deal


async def get_deal_row(conn: Connection, ctx: OrgContext, deal_id: UUID) -> dict[str, Any]:
    """The deal, also from the Papperskorg (404 unless it exists in this organization)."""
    row = await fetch_one_scoped(conn, ctx, TABLE, deal_id, include_deleted=True)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)
