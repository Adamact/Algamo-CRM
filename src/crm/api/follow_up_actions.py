"""What a member does with a follow-up (#91). The queue page is #90; the CRM never sends
anything itself (R1, R8).

GET   /api/o/{org_slug}/follow-ups?contact_id=&deal_id=    open follow-ups (of a record)
POST  /api/o/{org_slug}/follow-ups                         a manual reminder
PATCH /api/o/{org_slug}/follow-ups/{id}                    {note}
POST  /api/o/{org_slug}/follow-ups/{id}/snooze             {preset | date, confirm_non_working?}
POST  /api/o/{org_slug}/follow-ups/{id}/skip               {mode, reason?}
POST  /api/o/{org_slug}/follow-ups/{id}/complete           {channel?, schedule_next?}
POST  /api/o/{org_slug}/follow-ups/{id}/mark-replied       {channel?}
POST  /api/o/{org_slug}/follow-ups/{id}/reassign           {owner_user_id}
POST  /api/o/{org_slug}/follow-ups/{id}/close-sequence
POST  /api/o/{org_slug}/follow-ups/{id}/continue-sequence
POST  /api/o/{org_slug}/follow-ups/{id}/cancel             manual reminders only
POST  /api/o/{org_slug}/follow-ups/undo/{token}            "Ångra" within a few seconds

Every mutation of an existing follow-up carries `expected_updated_at`; 409 `stale_write`
when somebody else changed it first. An action answers `{follow_up, created, undo_token,
undo_seconds}`: the token undoes it (404 once it expired, was used, or is not the
caller's). Any member who can edit records may act on any follow-up of the organization;
another organization's ids are 404.
"""

from datetime import date as Day
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.follow_ups import actions
from crm.follow_ups.models import InvalidState, NotInOrganization, NotVoidable
from crm.follow_ups.undo import UNDO_SECONDS, UndoStore, get_undo_store
from crm.mail.outreach_hooks import after_commit
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["follow-ups"])
UndoDep = Annotated[UndoStore, Depends(get_undo_store)]
LIST_LIMIT = 100
Channel = Literal["email", "phone", "linkedin", "other"]


def other_org_follow_up(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller acts on organization B's follow-up."""
    return {"path": {"follow_up_id": f.b.follow_up.id}, "json": {}}


def _other(extra: dict[str, Any]) -> Any:
    def fixture(f: Any) -> dict[str, Any]:
        return {"path": {"follow_up_id": f.b.follow_up.id}, "json": extra}

    return fixture


def other_org_reminder(f: Any) -> dict[str, Any]:
    return {
        "path": {},
        "json": {"contact_id": str(f.b.follow_up.contact_id), "due_date": "2099-01-01"},
    }


def unknown_token(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): a token is bound to its organization and member, so
    anybody else's (here: one that was never issued) does not exist."""
    return {"path": {"token": "t" * 32}}


class Expected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_updated_at: datetime | None = None


class SnoozeBody(Expected):
    preset: Literal["tomorrow", "two_working_days", "next_week"] | None = None
    date: Day | None = None
    # "Det här är en ledig dag (Julafton). Välj ändå?"
    confirm_non_working: bool = False


class SkipBody(Expected):
    mode: Literal["next_attempt", "end_sequence"] = "next_attempt"
    reason: str | None = Field(default=None, max_length=actions.REASON_LIMIT)


class CompleteBody(Expected):
    channel: Channel | None = None
    schedule_next: bool = True


class RepliedBody(Expected):
    channel: Channel = "email"


class ReassignBody(Expected):
    owner_user_id: UUID | None = None


class NoteBody(Expected):
    note: str | None = Field(default=None, max_length=actions.NOTE_LIMIT)


class ReminderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_id: UUID | None = None
    deal_id: UUID | None = None
    due_date: Day
    owner_user_id: UUID | None = None
    note: str | None = Field(default=None, max_length=actions.NOTE_LIMIT)


def follow_up_out(row: dict[str, Any]) -> dict[str, Any]:
    def uid(value: UUID | None) -> str | None:
        return str(value) if value else None

    return {
        "id": str(row["id"]),
        "contact_id": uid(row["contact_id"]),
        "company_id": uid(row["company_id"]),
        "deal_id": uid(row["deal_id"]),
        "owner_user_id": uid(row["owner_user_id"]),
        "kind": row["kind"],
        "attempt_number": row["attempt_number"],
        # A quote's expiry reminder (#121): the quote and the date it reminds about.
        "quote_id": uid(row.get("quote_id")),
        "quote_valid_until": row["quote_valid_until"].isoformat()
        if row.get("quote_valid_until")
        else None,
        "due_date": row["due_date"].isoformat(),
        "original_due_date": row["original_due_date"].isoformat(),
        "status": row["status"],
        "resolution": row["resolution"],
        "resolution_note": row["resolution_note"],
        "manually_rescheduled": row["manually_rescheduled"],
        "snooze_count": row["snooze_count"],
        "last_signal": row["last_signal"],
        "note": row["note"],
        "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
        "created_at": row["created_at"].isoformat(),
        # The concurrency token of the next action.
        "updated_at": row["updated_at"].isoformat(),
    }


def _refusal(error: Exception) -> ApiError:
    if isinstance(error, NotInOrganization):
        return ApiError(404, "not_found")
    if isinstance(error, actions.StaleFollowUp):
        return ApiError(409, "stale_write")
    if isinstance(error, actions.UndoConflict):
        return ApiError(409, "undo_conflict")
    if isinstance(error, actions.InvalidAction):
        status = 409 if error.code == "non_working_day" else 422
        return ApiError(status, error.code, details=error.details)
    if isinstance(error, InvalidState | NotVoidable):
        return ApiError(409, "follow_up_state")
    raise error


async def _audit(
    conn: Connection, ctx: OrgContext, action: str, row: dict[str, Any], **metadata: Any
) -> None:
    await log_audit(
        conn,
        ctx,
        f"follow_up.{action}",
        target=("follow_up", row["id"]),
        metadata={
            "contact_id": str(row["contact_id"]) if row["contact_id"] else None,
            "deal_id": str(row["deal_id"]) if row["deal_id"] else None,
            **metadata,
        },
    )


async def _answer(ctx: OrgContext, undo: UndoStore, result: actions.ActionResult) -> dict[str, Any]:
    """After the commit: keep the undo plan and answer. Never before, or a token could
    undo something that was rolled back."""
    token = await undo.put(ctx.org.id, ctx.user.id, result.undo.as_json())
    return {
        "follow_up": follow_up_out(result.follow_up),
        "created": follow_up_out(result.created) if result.created else None,
        "undo_token": token,
        "undo_seconds": UNDO_SECONDS if token else 0,
    }


@org_endpoint(
    router,
    "GET",
    "/follow-ups",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="filters the caller's own organization's follow-ups; a foreign id matches nothing",
)
async def list_follow_ups(
    ctx: OrgContextDep, contact_id: UUID | None = None, deal_id: UUID | None = None
) -> dict[str, Any]:
    """The open follow-ups of a contact or a deal (record pages); without a filter, the
    organization's next ones. The queue with its sections is #90."""
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            "select * from follow_ups where organization_id = %s and status = 'open'"
            " and deleted_at is null and (%s::uuid is null or contact_id = %s)"
            " and (%s::uuid is null or deal_id = %s) order by due_date, id limit %s",
            (ctx.org.id, contact_id, contact_id, deal_id, deal_id, LIST_LIMIT),
        )
        rows = await cur.fetchall()
    return {"follow_ups": [follow_up_out(row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/follow-ups",
    permission="records.write",
    kind="write",
    isolation=other_org_reminder,
)
async def create_reminder(
    ctx: OrgContextDep, undo: UndoDep, body: ReminderBody, response: Response
) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            result = await actions.create_manual(
                conn,
                ctx.org.id,
                actor_user_id=ctx.user.id,
                contact_id=body.contact_id,
                deal_id=body.deal_id,
                due_date=body.due_date,
                owner_user_id=body.owner_user_id,
                note=body.note,
            )
            await _audit(conn, ctx, "created", result.follow_up)
    except (actions.EngineError, NotInOrganization) as error:
        raise _refusal(error) from None
    response.status_code = 201
    return await _answer(ctx, undo, result)


@org_endpoint(
    router,
    "PATCH",
    "/follow-ups/{follow_up_id}",
    permission="records.write",
    kind="write",
    isolation=_other({"note": "x"}),
)
async def update_note(ctx: OrgContextDep, follow_up_id: UUID, body: NoteBody) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            row = await actions.set_note(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
                note=body.note,
            )
    except actions.EngineError as error:
        raise _refusal(error) from None
    return {"follow_up": follow_up_out(row)}


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/snooze",
    permission="records.write",
    kind="write",
    isolation=_other({"preset": "tomorrow"}),
)
async def snooze(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: SnoozeBody
) -> dict[str, Any]:
    if (body.preset is None) == (body.date is None):
        raise ApiError(422, "invalid_field", details={"field": "date", "reason": "preset_or_date"})
    try:
        async with org_tx(ctx) as conn:
            result = await actions.snooze(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
                preset=body.preset,
                to=body.date,
                confirm_non_working=body.confirm_non_working,
            )
            await _audit(
                conn, ctx, "snoozed", result.follow_up,
                due_date=result.follow_up["due_date"].isoformat(),
            )  # fmt: skip
    except actions.EngineError as error:
        raise _refusal(error) from None
    return await _answer(ctx, undo, result)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/skip",
    permission="records.write",
    kind="write",
    isolation=other_org_follow_up,
)
async def skip(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: SkipBody
) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            result = await actions.skip(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
                mode=body.mode,
                reason=body.reason,
            )
            await _audit(conn, ctx, "skipped", result.follow_up, mode=body.mode)
    except actions.EngineError as error:
        raise _refusal(error) from None
    return await _answer(ctx, undo, result)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/complete",
    permission="records.write",
    kind="write",
    isolation=_other({"channel": "phone"}),
)
async def complete(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: CompleteBody
) -> dict[str, Any]:
    try:
        async with after_commit(), org_tx(ctx) as conn:
            result = await actions.complete(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
                channel=body.channel,
                schedule_next=body.schedule_next,
            )
            await _audit(
                conn, ctx, "completed", result.follow_up,
                channel=body.channel, scheduled_next=result.created is not None,
            )  # fmt: skip
    except actions.EngineError as error:
        raise _refusal(error) from None
    return await _answer(ctx, undo, result)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/mark-replied",
    permission="records.write",
    kind="write",
    isolation=other_org_follow_up,
)
async def mark_replied(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: RepliedBody
) -> dict[str, Any]:
    try:
        async with after_commit(), org_tx(ctx) as conn:
            result = await actions.mark_replied(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
                channel=body.channel,
            )
            await _audit(conn, ctx, "marked_replied", result.follow_up, channel=body.channel)
    except actions.EngineError as error:
        raise _refusal(error) from None
    return await _answer(ctx, undo, result)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/reassign",
    permission="records.write",
    kind="write",
    isolation=other_org_follow_up,
)
async def reassign(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: ReassignBody
) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            # The follow-up first: another organization's id is 404 whatever the body says.
            await actions._load(conn, ctx.org.id, follow_up_id, None)
            if body.owner_user_id is None:
                raise ApiError(
                    422, "invalid_field", details={"field": "owner_user_id", "reason": "required"}
                )
            result = await actions.reassign(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
                owner_user_id=body.owner_user_id,
            )
            await _audit(
                conn, ctx, "reassigned", result.follow_up, to_user_id=str(body.owner_user_id)
            )
    except actions.EngineError as error:
        raise _refusal(error) from None
    return await _answer(ctx, undo, result)


async def _sequence(
    ctx: OrgContext, undo: UndoStore, follow_up_id: UUID, body: Expected, close: bool
) -> dict[str, Any]:
    action = actions.close_sequence if close else actions.continue_sequence
    try:
        async with org_tx(ctx) as conn:
            result = await action(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
            )
            await _audit(
                conn, ctx, "sequence_closed" if close else "sequence_continued", result.follow_up
            )
    except actions.EngineError as error:
        raise _refusal(error) from None
    return await _answer(ctx, undo, result)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/close-sequence",
    permission="records.write",
    kind="write",
    isolation=other_org_follow_up,
)
async def close_sequence(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: Expected
) -> dict[str, Any]:
    return await _sequence(ctx, undo, follow_up_id, body, close=True)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/continue-sequence",
    permission="records.write",
    kind="write",
    isolation=other_org_follow_up,
)
async def continue_sequence(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: Expected
) -> dict[str, Any]:
    return await _sequence(ctx, undo, follow_up_id, body, close=False)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/cancel",
    permission="records.write",
    kind="write",
    isolation=other_org_follow_up,
)
async def cancel(
    ctx: OrgContextDep, undo: UndoDep, follow_up_id: UUID, body: Expected
) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            result = await actions.cancel(
                conn,
                ctx.org.id,
                follow_up_id,
                actor_user_id=ctx.user.id,
                expected_updated_at=body.expected_updated_at,
            )
            await _audit(conn, ctx, "cancelled", result.follow_up)
    except actions.EngineError as error:
        raise _refusal(error) from None
    return await _answer(ctx, undo, result)


@org_endpoint(
    router,
    "POST",
    "/follow-ups/undo/{token}",
    permission="records.write",
    kind="write",
    isolation=unknown_token,
)
async def undo_action(ctx: OrgContextDep, undo: UndoDep, token: str) -> dict[str, Any]:
    """**Ångra**: apply the compensating change of the caller's own recent action."""
    if not 16 <= len(token) <= 64:
        raise ApiError(404, "not_found")
    plan = await undo.take(token, ctx.org.id, ctx.user.id)
    if plan is None:
        raise ApiError(404, "not_found")
    try:
        async with org_tx(ctx) as conn:
            restored = await actions.apply_undo(conn, ctx.org.id, plan, ctx.user.id)
            await log_audit(
                conn,
                ctx,
                "follow_up.undone",
                target=("follow_up", restored[0]["id"]) if restored else None,
                metadata={"action": str(plan.get("action"))},
            )
    except actions.EngineError as error:
        raise _refusal(error) from None
    return {"follow_ups": [follow_up_out(row) for row in restored]}
