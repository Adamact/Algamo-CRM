"""Logging outreach and replies by hand (#88), for members without a connected mailbox
and for phone calls and LinkedIn. The follow-up engine (#87) does the rest.

POST /api/o/{org_slug}/people/{person_id}/outreach-log   {date, channel, deal_id?, subject?}
POST /api/o/{org_slug}/deals/{deal_id}/outreach-log      {date, channel, contact_id, subject?}
POST /api/o/{org_slug}/people/{person_id}/reply-log      {date, channel, deal_id?}

Undoing an entry ("Makulera") is `POST /outreach-events/{event_id}/void`
(crm.api.outreach_events). Nothing here sends anything: an entry records what a person
did themselves (R1, R8).
"""

from datetime import date as Day
from datetime import datetime, time
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from crm.api.calendar import org_today
from crm.core import clock
from crm.core.errors import ApiError
from crm.follow_ups import engine
from crm.follow_ups.models import NotInOrganization
from crm.mail.outreach_events import mark_contacted, mark_replied
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["follow-ups"])

Channel = Literal["email", "phone", "linkedin", "other"]


def other_org_person_log(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller logs against organization B's contact."""
    return {
        "path": {"person_id": f.b.person.id},
        "json": {"date": "2026-01-15", "channel": "phone"},
    }


def other_org_deal_log(f: Any) -> dict[str, Any]:
    return {
        "path": {"deal_id": f.b.deal.id},
        "json": {"date": "2026-01-15", "channel": "phone", "contact_id": str(f.b.person.id)},
    }


class LogBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The organization's local date; today by default. A future date is refused.
    date: Day | None = None
    channel: Channel = "email"
    deal_id: UUID | None = None
    subject: str | None = Field(default=None, max_length=200)


class DealLogBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Day | None = None
    channel: Channel = "email"
    contact_id: UUID
    subject: str | None = Field(default=None, max_length=200)


class ReplyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Day | None = None
    channel: Channel = "email"
    deal_id: UUID | None = None


def occurred_at(ctx: OrgContext, day: Day | None) -> datetime:
    """Now for today; noon in the organization's time zone for an earlier day."""
    today = org_today(ctx)
    if day is None or day == today:
        return clock.now()
    if day > today:
        raise ApiError(422, "invalid_field", details={"field": "date", "reason": "future"})
    return datetime.combine(day, time(12), tzinfo=ZoneInfo(ctx.org.time_zone))


async def _live(conn: Connection, ctx: OrgContext, table: str, record_id: UUID) -> None:
    """404 for a record of another organization or in the Papperskorg."""
    query = {
        "people": "select 1 from people where organization_id = %s and id = %s"
        " and deleted_at is null",
        "deals": "select 1 from deals where organization_id = %s and id = %s"
        " and deleted_at is null",
    }[table]
    cur = await conn.execute(query.encode(), (ctx.org.id, record_id))
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")


async def _log(
    ctx: OrgContext,
    *,
    person_id: UUID,
    deal_id: UUID | None,
    day: Day | None,
    channel: str,
    subject: str | None,
    reply: bool,
) -> dict[str, Any]:
    at = occurred_at(ctx, day)
    async with org_tx(ctx) as conn:
        await _live(conn, ctx, "people", person_id)
        if deal_id is not None:
            await _live(conn, ctx, "deals", deal_id)
        try:
            if reply:
                event_id = await engine.record_reply(
                    conn,
                    ctx.org.id,
                    contact_id=person_id,
                    deal_id=deal_id,
                    occurred_at=at,
                    actor_user_id=ctx.user.id,
                    channel=channel,
                )
            else:
                event_id = await engine.record_outreach_sent(
                    conn,
                    ctx.org.id,
                    contact_id=person_id,
                    deal_id=deal_id,
                    occurred_at=at,
                    actor_user_id=ctx.user.id,
                    channel=channel,
                    subject=subject,
                )
        except NotInOrganization:
            raise ApiError(404, "not_found") from None
        if reply:
            # The same status rule as a detected reply (#82): -> Har svarat, unless the
            # contact's status is already further along.
            await mark_replied(conn, ctx.org.id, person_id, at)
        else:
            # The same status rule as a detected send (#81): Ej kontaktad -> Kontaktad.
            await mark_contacted(conn, ctx.org.id, person_id, at)
        cur = await conn.execute(
            "select id, kind, attempt_number, due_date from follow_ups"
            " where organization_id = %s and trigger_event_id = %s and status = 'open'",
            (ctx.org.id, event_id),
        )
        follow_up = await cur.fetchone()
    return {
        "event_id": str(event_id),
        "occurred_at": at.isoformat(),
        # The follow-up this outreach started, if the organization's rules start one.
        "follow_up": (
            {
                "id": str(follow_up["id"]),
                "kind": follow_up["kind"],
                "attempt_number": follow_up["attempt_number"],
                "due_date": follow_up["due_date"].isoformat(),
            }
            if follow_up
            else None
        ),
    }


@org_endpoint(
    router, "POST", "/people/{person_id}/outreach-log", permission="records.write",
    kind="write", isolation=other_org_person_log,
)  # fmt: skip
async def log_outreach(ctx: OrgContextDep, person_id: UUID, body: LogBody) -> dict[str, Any]:
    return await _log(
        ctx,
        person_id=person_id,
        deal_id=body.deal_id,
        day=body.date,
        channel=body.channel,
        subject=body.subject,
        reply=False,
    )


@org_endpoint(
    router, "POST", "/deals/{deal_id}/outreach-log", permission="records.write",
    kind="write", isolation=other_org_deal_log,
)  # fmt: skip
async def log_deal_outreach(ctx: OrgContextDep, deal_id: UUID, body: DealLogBody) -> dict[str, Any]:
    return await _log(
        ctx,
        person_id=body.contact_id,
        deal_id=deal_id,
        day=body.date,
        channel=body.channel,
        subject=body.subject,
        reply=False,
    )


@org_endpoint(
    router, "POST", "/people/{person_id}/reply-log", permission="records.write",
    kind="write", isolation=other_org_person_log,
)  # fmt: skip
async def log_reply(ctx: OrgContextDep, person_id: UUID, body: ReplyBody) -> dict[str, Any]:
    return await _log(
        ctx,
        person_id=person_id,
        deal_id=body.deal_id,
        day=body.date,
        channel=body.channel,
        subject=None,
        reply=True,
    )
