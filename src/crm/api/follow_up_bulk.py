"""Bulk actions of the "Följ upp idag" queue (#90).

POST /api/o/{org_slug}/follow-ups/bulk
    {"action": "snooze" | "complete" | "reassign",
     "items": [{"id", "expected_updated_at"}, ...],       1..200 unique ids
     "params": snooze   {"preset"} or {"date", "confirm_non_working"?}
               complete {"channel"?, "schedule_next"?}
               reassign {"owner_user_id"}}

Answers `{batch_id, applied, skipped: [{id, reason}], undo_token, undo_seconds}`. The
batch id is the request id that every history row of the batch carries; the undo token
reverts exactly the applied rows through the existing `POST /follow-ups/undo/{token}`.
A row of another organization is skipped as `not_found` and nothing of it changes. No
bulk skip and no bulk draft (R9). Rules: crm.follow_ups.bulk.
"""

from collections import Counter
from datetime import date as Day
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from crm.api.follow_up_actions import Channel, UndoDep, _refusal
from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.follow_ups import actions, bulk
from crm.follow_ups.undo import UNDO_SECONDS
from crm.mail.outreach_hooks import after_commit
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["follow-ups"])


def other_org_items(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's batch names B's follow-up. It is skipped as not
    found (a 2xx no-op) and B is unchanged."""
    return {
        "path": {},
        "json": {
            "action": "snooze",
            "items": [
                {
                    "id": str(f.b.follow_up.id),
                    "expected_updated_at": "2026-01-01T00:00:00+00:00",
                }
            ],
            "params": {"preset": "tomorrow"},
        },
        "expect": "no_effect",
    }


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(_Strict):
    id: UUID
    expected_updated_at: datetime


class BulkBody(_Strict):
    action: Literal["snooze", "complete", "reassign"]
    items: list[Item] = Field(min_length=1, max_length=bulk.MAX_ITEMS)
    params: dict[str, Any] = Field(default_factory=dict)


class SnoozeParams(_Strict):
    preset: Literal["tomorrow", "two_working_days", "next_week"] | None = None
    date: Day | None = None
    confirm_non_working: bool = False


class CompleteParams(_Strict):
    channel: Channel | None = None
    schedule_next: bool = True


class ReassignParams(_Strict):
    owner_user_id: UUID


_PARAMS: dict[str, type[_Strict]] = {
    "snooze": SnoozeParams,
    "complete": CompleteParams,
    "reassign": ReassignParams,
}


def _params(body: BulkBody) -> dict[str, Any]:
    """The action's options as keyword arguments of crm.follow_ups.bulk.run_bulk."""
    try:
        parsed = _PARAMS[body.action].model_validate(body.params)
    except ValidationError as error:
        raise RequestValidationError(
            [{**e, "loc": ("body", "params", *e["loc"])} for e in error.errors()]
        ) from None
    if isinstance(parsed, SnoozeParams):
        if (parsed.preset is None) == (parsed.date is None):
            raise ApiError(
                422, "invalid_field", details={"field": "date", "reason": "preset_or_date"}
            )
        return {
            "preset": parsed.preset,
            "to": parsed.date,
            "confirm_non_working": parsed.confirm_non_working,
        }
    if isinstance(parsed, CompleteParams):
        return {"channel": parsed.channel, "schedule_next": parsed.schedule_next}
    assert isinstance(parsed, ReassignParams)  # noqa: S101 - _PARAMS has three models
    return {"owner_user_id": parsed.owner_user_id}


def _audit_params(options: dict[str, Any]) -> dict[str, Any]:
    """Option values only, JSON-ready."""

    def plain(value: Any) -> Any:
        if isinstance(value, Day):
            return value.isoformat()
        if isinstance(value, UUID):
            return str(value)
        return value

    return {key: plain(value) for key, value in options.items()}


@org_endpoint(
    router,
    "POST",
    "/follow-ups/bulk",
    permission="records.write",
    kind="write",
    isolation=other_org_items,
)
async def bulk_action(ctx: OrgContextDep, undo: UndoDep, body: BulkBody) -> dict[str, Any]:
    ids = [item.id for item in body.items]
    if len(set(ids)) != len(ids):
        raise ApiError(422, "invalid_field", details={"field": "items", "reason": "duplicate"})
    options = _params(body)
    items = [bulk.BulkItem(item.id, item.expected_updated_at) for item in body.items]
    try:
        async with after_commit(), org_tx(ctx) as conn:
            result = await bulk.run_bulk(
                conn,
                ctx.org.id,
                action=body.action,
                items=items,
                actor_user_id=ctx.user.id,
                batch_id=ctx.request_id,
                **options,
            )
            reasons = Counter(reason for _, reason in result.skipped)
            await log_audit(
                conn,
                ctx,
                f"follow_up.bulk_{body.action}",
                metadata={
                    "batch_id": ctx.request_id,
                    "requested": len(items),
                    "applied": len(result.applied),
                    "skipped": len(result.skipped),
                    "skipped_reasons": dict(sorted(reasons.items())),
                    "params": _audit_params(options),
                },
            )
    except actions.EngineError as error:
        raise _refusal(error) from None
    token = None
    if result.applied:
        # After the commit, never before: a token must not undo a rolled-back change.
        token = await undo.put(ctx.org.id, ctx.user.id, result.undo.as_json())
    return {
        "batch_id": ctx.request_id,
        "applied": [str(row["id"]) for row in result.applied],
        "skipped": [{"id": str(item_id), "reason": reason} for item_id, reason in result.skipped],
        "undo_token": token,
        "undo_seconds": UNDO_SECONDS if token else 0,
    }
