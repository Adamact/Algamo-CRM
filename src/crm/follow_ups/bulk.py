"""Bulk actions of the "Följ upp idag" queue (#90): snooze, complete or reassign many
follow-ups at once, after a holiday or an exam period.

The rows go through the same functions as a single-row action (crm.follow_ups.actions),
one after the other in the caller's transaction, each inside its own savepoint: a row
that somebody else changed since the page loaded it (`stale_write`), that is not open any
more (`follow_up_state`), that does not exist in this organization (`not_found`) or that
the action does not apply to (`invalid_action`) is skipped and nothing of it changes; the
others are applied. Sequential on purpose: in parallel they would fight over the
per-contact advisory locks.

What is wrong with the request itself (a picked day off that was not confirmed, a new
owner who is not an active member who can edit records) rejects the whole batch before
any row changes.

There is no bulk skip and no bulk draft (R9: outreach is one contact at a time).

The undo plans of the applied rows are merged into one plan, so one **Ångra** reverts
exactly the rows the batch changed.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from crm.follow_ups import actions, engine
from crm.follow_ups.events import BatchReassigned, collect_reassigned, emit_batch_reassigned
from crm.follow_ups.models import InvalidState, NotInOrganization, NotVoidable
from crm.tenant.tx import Connection

Row = dict[str, Any]
BulkAction = Literal["snooze", "complete", "reassign"]
ACTIONS: tuple[BulkAction, ...] = ("snooze", "complete", "reassign")
MAX_ITEMS = 200

# Why a row was skipped (the API answers these codes per id).
STALE = "stale_write"
STATE = "follow_up_state"
NOT_FOUND = "not_found"
INVALID = "invalid_action"


@dataclass(frozen=True)
class BulkItem:
    id: UUID
    expected_updated_at: datetime | None


@dataclass
class BulkResult:
    applied: list[Row] = field(default_factory=list)
    skipped: list[tuple[UUID, str]] = field(default_factory=list)
    undo: actions.UndoPlan = field(default_factory=lambda: actions.UndoPlan("bulk"))


def _skip_reason(error: Exception) -> str:
    if isinstance(error, actions.StaleFollowUp):
        return STALE
    if isinstance(error, NotInOrganization):
        return NOT_FOUND
    if isinstance(error, actions.InvalidAction):
        return INVALID
    if isinstance(error, InvalidState | NotVoidable):
        return STATE
    raise error


def _merge(plan: actions.UndoPlan, part: actions.UndoPlan) -> None:
    plan.restore.extend(part.restore)
    plan.cancel.extend(part.cancel)
    plan.void_events.extend(part.void_events)


async def run_bulk(
    conn: Connection,
    org_id: UUID,
    *,
    action: BulkAction,
    items: list[BulkItem],
    actor_user_id: UUID,
    batch_id: str | None,
    preset: str | None = None,
    to: date | None = None,
    confirm_non_working: bool = False,
    channel: str | None = None,
    schedule_next: bool = True,
    owner_user_id: UUID | None = None,
) -> BulkResult:
    """Apply `action` to every item that still allows it. Raises `actions.InvalidAction`
    (nothing changed) when the request itself is wrong: `invalid_field` (owner_user_id,
    the same refusal as the single reassign) for a reassign to
    somebody who cannot own a follow-up, the snooze date's own refusals, a missing
    channel."""
    if action not in ACTIONS:
        raise actions.InvalidAction("invalid_field", field="action", reason="unknown")
    if action == "reassign" and not await engine._active_member(conn, org_id, owner_user_id):
        raise actions.InvalidAction(
            "invalid_field", field="owner_user_id", reason="not_an_active_member"
        )
    due: date | None = None
    if action == "snooze" and preset is not None:
        # A preset counts from each row's own due date (#349), so it is resolved per row.
        actions.check_preset(preset)
    elif action == "snooze":
        # A picked date is one date for the whole batch, checked once (a day off needs
        # the confirmation).
        due = await actions.snooze_date(
            conn, org_id, preset=None, to=to, confirm_non_working=confirm_non_working
        )
    if action == "complete":
        if channel is not None and channel not in actions.CHANNELS:
            raise actions.InvalidAction("invalid_field", field="channel", reason="unknown")
        if schedule_next and channel is None:
            raise actions.InvalidAction("invalid_field", field="channel", reason="required")

    result = BulkResult(undo=actions.UndoPlan(f"bulk_{action}"))
    with collect_reassigned() as reassigned:
        for item in items:
            collected = len(reassigned)
            try:
                async with conn.transaction():  # a savepoint per row
                    done = await _apply(
                        conn,
                        org_id,
                        action,
                        item,
                        actor_user_id=actor_user_id,
                        due=due,
                        preset=preset,
                        channel=channel,
                        schedule_next=schedule_next,
                        owner_user_id=owner_user_id,
                    )
            except actions.EngineError as error:
                del reassigned[collected:]
                result.skipped.append((item.id, _skip_reason(error)))
                continue
            result.applied.append(done.follow_up)
            _merge(result.undo, done.undo)
    if reassigned:
        assert owner_user_id is not None  # noqa: S101 - only a reassign collects events
        await emit_batch_reassigned(
            conn,
            BatchReassigned(org_id, owner_user_id, actor_user_id, batch_id, tuple(reassigned)),
        )
    return result


async def _apply(
    conn: Connection,
    org_id: UUID,
    action: BulkAction,
    item: BulkItem,
    *,
    actor_user_id: UUID,
    due: date | None,
    preset: str | None,
    channel: str | None,
    schedule_next: bool,
    owner_user_id: UUID | None,
) -> actions.ActionResult:
    if action == "snooze":
        # A picked date was checked for the batch, a confirmed day off included; a preset
        # is counted from this row's due date.
        return await actions.snooze(
            conn,
            org_id,
            item.id,
            actor_user_id=actor_user_id,
            expected_updated_at=item.expected_updated_at,
            preset=preset if due is None else None,
            to=due,
            confirm_non_working=True,
        )
    if action == "complete":
        # A final review is closed or continued, never completed: the action does not
        # apply to the row (it is still open, so not `follow_up_state`).
        cur = await conn.execute(
            "select kind from follow_ups where organization_id = %s and id = %s"
            " and status = 'open' and deleted_at is null",
            (org_id, item.id),
        )
        row = await cur.fetchone()
        if row is not None and row["kind"] == "final_review":
            raise actions.InvalidAction("invalid_action", reason="final_review")
        return await actions.complete(
            conn,
            org_id,
            item.id,
            actor_user_id=actor_user_id,
            expected_updated_at=item.expected_updated_at,
            channel=channel,
            schedule_next=schedule_next,
        )
    assert owner_user_id is not None  # noqa: S101 - checked before the first row
    return await actions.reassign(
        conn,
        org_id,
        item.id,
        actor_user_id=actor_user_id,
        expected_updated_at=item.expected_updated_at,
        owner_user_id=owner_user_id,
    )
