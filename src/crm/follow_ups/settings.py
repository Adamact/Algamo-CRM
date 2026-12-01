"""Per-organization follow-up rules (#86), read by the follow-up engine (#87).

`get_follow_up_settings` returns an immutable value: pass it into the engine once, never
re-read it inside loops. An organization without a settings row (created before #86)
gets the defaults; reads never insert (#103), the first save does.

Stop stages: deals reaching one of these stages end automatic follow-up. Won and lost
stages always do and are never stored. Each addition is a row and each removal a soft
delete, so the history shows both; a deleted pipeline stage is no longer listed.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

ReplyScope = Literal["person", "company"]
AutoCreateFor = Literal["crm_outreach", "all_sent_to_contacts"]
DefaultOwner = Literal["sender", "record_owner"]

RULE_COLUMNS = (
    "auto_follow_up_enabled",
    "first_wait_working_days",
    "next_wait_working_days",
    "max_attempts",
    "reply_scope",
    "auto_create_for",
    "default_owner",
)
MAX_STOP_STAGES = 200


class FollowUpRules(BaseModel):
    """The rule values; the defaults are Älgamo's (4 working days, at most 3 follow-ups)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    auto_follow_up_enabled: bool = True
    first_wait_working_days: int = Field(default=4, ge=1, le=30)
    next_wait_working_days: int = Field(default=4, ge=1, le=30)
    max_attempts: int = Field(default=3, ge=1, le=10)
    reply_scope: ReplyScope = "company"
    auto_create_for: AutoCreateFor = "crm_outreach"
    default_owner: DefaultOwner = "sender"


class FollowUpSettingsInput(FollowUpRules):
    """PUT /settings/follow-ups: every rule, the stop stages and the concurrency token."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stop_stage_ids: list[UUID] = Field(default_factory=list, max_length=MAX_STOP_STAGES)
    expected_updated_at: datetime | None


@dataclass(frozen=True)
class FollowUpSettings:
    id: UUID | None  # None until the organization first saves
    rules: FollowUpRules
    stop_stage_ids: frozenset[UUID]
    updated_at: datetime | None
    updated_by_user_id: UUID | None


_SELECT = sql.SQL(
    "select id, updated_at, updated_by_user_id, {columns}"
    "  from org_follow_up_settings where organization_id = %s"
).format(columns=sql.SQL(", ").join(sql.Identifier(c) for c in RULE_COLUMNS))


async def stop_stage_ids(conn: Connection, org_id: UUID) -> frozenset[UUID]:
    """Stored stop stages that are still live open stages."""
    cur = await conn.execute(
        "select s.stage_id from org_follow_up_stop_stages s"
        "  join pipeline_stages p on p.organization_id = s.organization_id and p.id = s.stage_id"
        "  join pipelines pl on pl.organization_id = p.organization_id and pl.id = p.pipeline_id"
        " where s.organization_id = %s and s.deleted_at is null"
        "   and p.deleted_at is null and pl.deleted_at is null and p.category = 'open'",
        (org_id,),
    )
    return frozenset(row["stage_id"] for row in await cur.fetchall())


async def get_follow_up_settings(conn: Connection, org_id: UUID) -> FollowUpSettings:
    cur = await conn.execute(_SELECT, (org_id,))
    row = await cur.fetchone()
    stops = await stop_stage_ids(conn, org_id)
    if row is None:
        return FollowUpSettings(None, FollowUpRules(), stops, None, None)
    rules = FollowUpRules.model_validate({c: row[c] for c in RULE_COLUMNS})
    return FollowUpSettings(row["id"], rules, stops, row["updated_at"], row["updated_by_user_id"])


async def insert_default_follow_up_settings(
    conn: Connection, org_id: UUID, user_id: UUID | None
) -> bool:
    """The default row (the organization-creation hook, or the first save of an
    organization from before #86). False if the row already existed."""
    cur = await conn.execute(
        "insert into org_follow_up_settings"
        " (id, organization_id, created_by_user_id, updated_by_user_id) values (%s, %s, %s, %s)"
        " on conflict (organization_id) do nothing",
        (org_id, org_id, user_id, user_id),
    )
    return cur.rowcount == 1


async def _check_stages(conn: Connection, org_id: UUID, stage_ids: set[UUID]) -> None:
    """Every id must be a live open stage of this organization; else 400, nothing saved."""
    if not stage_ids:
        return
    cur = await conn.execute(
        "select p.id from pipeline_stages p"
        "  join pipelines pl on pl.organization_id = p.organization_id and pl.id = p.pipeline_id"
        " where p.organization_id = %s and p.id = any(%s)"
        "   and p.deleted_at is null and pl.deleted_at is null and p.category = 'open'",
        (org_id, list(stage_ids)),
    )
    found = {row["id"] for row in await cur.fetchall()}
    if found != stage_ids:
        raise ApiError(400, "invalid_stage")


async def _save_stop_stages(
    conn: Connection, ctx: OrgContext, wanted: set[UUID]
) -> tuple[set[UUID], set[UUID]]:
    cur = await conn.execute(
        "select stage_id from org_follow_up_stop_stages"
        " where organization_id = %s and deleted_at is null",
        (ctx.org.id,),
    )
    stored = {row["stage_id"] for row in await cur.fetchall()}
    added, removed = wanted - stored, stored - wanted
    if removed:
        await conn.execute(
            "update org_follow_up_stop_stages set deleted_at = now(), deleted_by_user_id = %s,"
            "  updated_by_user_id = %s"
            " where organization_id = %s and stage_id = any(%s) and deleted_at is null",
            (ctx.user.id, ctx.user.id, ctx.org.id, list(removed)),
        )
    for stage_id in sorted(added):
        await conn.execute(
            "insert into org_follow_up_stop_stages"
            " (organization_id, stage_id, created_by_user_id, updated_by_user_id)"
            " values (%s, %s, %s, %s)",
            (ctx.org.id, stage_id, ctx.user.id, ctx.user.id),
        )
    return added, removed


async def update_follow_up_settings(
    conn: Connection, ctx: OrgContext, body: FollowUpSettingsInput
) -> FollowUpSettings:
    """Save every rule and the stop stages. `expected_updated_at` is the value the form was
    loaded with (None: no row yet); anything else is a stale write: 409, nothing saved."""
    current = await get_follow_up_settings(conn, ctx.org.id)
    wanted = set(body.stop_stage_ids)
    await _check_stages(conn, ctx.org.id, wanted)
    rules = FollowUpRules.model_validate(body.model_dump(include=set(RULE_COLUMNS)))
    changed = [c for c in RULE_COLUMNS if getattr(rules, c) != getattr(current.rules, c)]
    values = rules.model_dump()

    expected = body.expected_updated_at
    if current.id is None:
        # The first save of an organization from before #86: the default row first, so the
        # history shows this save as field changes, like every later one. Another first
        # save that got there before us makes this form stale.
        if expected is not None or not await insert_default_follow_up_settings(
            conn, ctx.org.id, ctx.user.id
        ):
            raise ApiError(409, "stale_write")
        cur = await conn.execute(
            "select updated_at from org_follow_up_settings where organization_id = %s",
            (ctx.org.id,),
        )
        row = await cur.fetchone()
        expected = row["updated_at"] if row else None
    elif expected is None:
        raise ApiError(409, "stale_write")
    # Always touches the row (also when only the stop stages change), so a second admin's
    # stale form is refused either way.
    statement = sql.SQL(
        "update org_follow_up_settings set {assignments}, updated_by_user_id = %(user)s"
        " where organization_id = %(org)s and updated_at = %(expected)s"
    ).format(
        assignments=sql.SQL(", ").join(
            sql.SQL("{} = {}").format(sql.Identifier(c), sql.Placeholder(c)) for c in RULE_COLUMNS
        )
    )
    cur = await conn.execute(
        statement, {**values, "org": ctx.org.id, "user": ctx.user.id, "expected": expected}
    )
    if cur.rowcount == 0:
        raise ApiError(409, "stale_write")

    added, removed = await _save_stop_stages(conn, ctx, wanted)
    keys = sorted(changed + (["stop_stage_ids"] if added or removed else []))
    if keys:
        await log_audit(
            conn,
            ctx,
            "org.settings_updated",
            target=("organization", ctx.org.id),
            metadata={"section": "follow_ups", "keys": keys},
        )
    return await get_follow_up_settings(conn, ctx.org.id)
