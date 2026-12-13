"""Möte bokat from the calendar (#128): a booked meeting moves, or suggests moving, the
contact's open deals to the "Möte bokat" stage.

Calendar sync (#127) calls `on_meetings_stored()` after each page, in the organization's
transaction. It reads `calendar_events`, never Graph, so any calendar provider works.

A meeting qualifies when:
- it has an iCalUId, is not cancelled and starts at most a day ago;
- it is the first live occurrence of its series (in that mailbox);
- it has a participant matched to a contact who has not declined.

Who organised it does not matter.

Candidates are the open deals of such a contact (`primary_contact_id`) or of the contact's
company, in a stage positioned before the target stage of their pipeline. The target is the
`meeting_booked.stage_id` setting in its own pipeline, else the pipeline's `meeting_booked`
("Möte bokat") or `meeting` ("Möte/presentation") stage.

What happens, by the setting "När ett möte bokas":
- `off` ("Gör ingenting"): nothing.
- `suggest` ("Föreslå flytt", the default): one pending suggestion per candidate deal.
- `auto` ("Flytta automatiskt") with exactly one candidate: the deal moves through the deal
  service, with history source `calendar_sync` ("Kalendersynk"). With several candidates
  it suggests instead.

One row per (deal, meeting iCalUId), whatever its status, so re-running, or a second
member syncing the same meeting, adds nothing. A deal with a pending suggestion gets no
second one. An automatic move is an `accepted` row without a deciding user.

A meeting cancelled, or gone from every member's calendar, expires its pending
suggestions. A deal it moved stays where it is: the row gets `meeting_cancelled_at`, and
"Följ upp idag" shows "Mötet ... ställdes in" until a member has seen it.

Newly matched contacts of a qualifying meeting also get their open automatic follow-ups
closed with the resolution `meeting_booked` (R8), whatever the mode.
"""

import logging
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid5

from pydantic import BaseModel

from crm.audit.service import log_audit, log_audit_as
from crm.core import clock
from crm.core.errors import ApiError
from crm.follow_ups import engine as follow_up_engine
from crm.kunder import deals as deal_service
from crm.kunder.field_templates import SystemContext
from crm.kunder.person_entity import DISPLAY_SQL
from crm.kunder.timeline_children import register_child_items
from crm.tenant.context import OrgContext
from crm.tenant.settings import register_settings_section
from crm.tenant.tx import Connection
from crm.timeline.sources import SourceQuery, TimelineItem

# A pipeline's own "Möte bokat" stage when the setting names none (or another pipeline's).
MEETING_STAGE_KEYS = ("meeting_booked", "meeting")
# A meeting that started longer ago than this is not "booked" any more.
RECENT = timedelta(days=1)
SOURCE_TYPE = "calendar_event"
logger = logging.getLogger("crm.meetings.meeting_booked")
FOLLOW_UP_RESOLUTION = "meeting_booked"


# --- settings (Inställningar → Pipelines) --------------------------------------------------


class MeetingBookedSettings(BaseModel):
    # "När ett möte bokas": Gör ingenting / Föreslå flytt / Flytta automatiskt.
    mode: Literal["off", "suggest", "auto"] = "suggest"
    # "Steg för bokat möte": None means each pipeline's own "Möte bokat" stage.
    stage_id: UUID | None = None


async def _validate_settings(conn: Connection, ctx: OrgContext, values: BaseModel) -> None:
    stage_id = getattr(values, "stage_id", None)
    if stage_id is None:
        return
    cur = await conn.execute(
        "select category from pipeline_stages where organization_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.org.id, stage_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise deal_service.invalid("stage_id", "not_found")
    if row["category"] != "open":
        # A meeting never closes a deal: won and lost stay a human decision.
        raise deal_service.invalid("stage_id", "closed_stage")


MEETING_BOOKED_SETTINGS = register_settings_section(
    "meeting_booked", MeetingBookedSettings, validate=_validate_settings
)


async def meeting_booked_settings(conn: Connection, org_id: UUID) -> MeetingBookedSettings:
    """The organization's settings without a permission check (the sync job)."""
    cur = await conn.execute(
        "select settings -> 'meeting_booked' as value from organizations where id = %s",
        (org_id,),
    )
    row = await cur.fetchone()
    stored = row["value"] if row and isinstance(row["value"], dict) else {}
    return MeetingBookedSettings.model_validate(stored)


# --- the trigger ---------------------------------------------------------------------------


@dataclass
class StoredMeeting:
    """A meeting calendar sync stored in this page, and the contacts matched to it that
    were not matched to it before (new participants, or a contact found since)."""

    event_id: UUID
    newly_matched: set[UUID] = field(default_factory=set)


@asynccontextmanager
async def _calendar_source(conn: Connection, ref: str) -> AsyncIterator[None]:
    """Writes inside are the calendar's ("Kalendersynk"), naming the suggestion; the sync's
    own source is restored after."""
    cur = await conn.execute(
        "select current_setting('app.source', true) as source,"
        " current_setting('app.source_ref', true) as ref"
    )
    saved = await cur.fetchone()
    await conn.execute(
        "select set_config('app.source', 'calendar_sync', true),"
        " set_config('app.source_ref', %s, true)",
        (ref,),
    )
    try:
        yield
    finally:
        await conn.execute(
            "select set_config('app.source', %s, true), set_config('app.source_ref', %s, true)",
            ((saved["source"] if saved else None) or "", (saved["ref"] if saved else None) or ""),
        )


async def on_meetings_stored(
    conn: Connection,
    org_id: UUID,
    stored: Sequence[StoredMeeting],
    removed_event_ids: Iterable[UUID] = (),
) -> None:
    """Calendar sync's hook, after one page of one organization (see the module doc). Each
    meeting runs in a savepoint: one that fails (a deal moved meanwhile, a stage hook) is
    logged and skipped, and never stops the calendar from syncing."""
    removed = list(removed_event_ids)
    if not stored and not removed:
        return
    settings = await meeting_booked_settings(conn, org_id)
    for meeting in stored:
        await _guarded(conn, org_id, meeting.event_id, settings, meeting.newly_matched)
    for event_id in removed:
        await _guarded(conn, org_id, event_id, None, set())


async def _guarded(
    conn: Connection,
    org_id: UUID,
    event_id: UUID,
    settings: MeetingBookedSettings | None,
    newly_matched: set[UUID],
) -> None:
    try:
        async with conn.transaction():
            event = await _event(conn, org_id, event_id)
            if event is None or not event["ical_uid"]:
                return
            if settings is None or event["is_cancelled"] or event["deleted_at"] is not None:
                await meeting_gone(conn, org_id, event["ical_uid"])
                return
            await _consider(conn, org_id, settings, event, newly_matched)
    except Exception:
        logger.exception(
            "meeting booked hook failed",
            extra={"organization_id": str(org_id), "event_id": str(event_id)},
        )


async def _event(conn: Connection, org_id: UUID, event_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select id, mail_account_id, ical_uid, series_master_id, starts_at, is_cancelled,"
        " deleted_at from calendar_events where organization_id = %s and id = %s",
        (org_id, event_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _consider(
    conn: Connection,
    org_id: UUID,
    settings: MeetingBookedSettings,
    event: dict[str, Any],
    newly_matched: set[UUID],
) -> None:
    if event["starts_at"] < clock.now() - RECENT:
        return
    if event["series_master_id"] and await _later_occurrence(conn, org_id, event):
        return
    cur = await conn.execute(
        "select distinct person_id from calendar_event_participants"
        " where organization_id = %s and event_id = %s and deleted_at is null"
        " and person_id is not null and coalesce(response_status, '') <> 'declined'",
        (org_id, event["id"]),
    )
    contacts = [row["person_id"] for row in await cur.fetchall()]
    if not contacts:
        return
    for contact_id in sorted(set(contacts) & newly_matched):
        await follow_up_engine.cancel_for_contact(conn, org_id, contact_id, FOLLOW_UP_RESOLUTION)
    if settings.mode == "off":
        return
    candidates = await _candidates(conn, org_id, settings, contacts, event["ical_uid"])
    if not candidates:
        return
    if settings.mode == "auto" and len(candidates) == 1:
        await _move_automatically(conn, org_id, candidates[0], event)
        return
    for deal in candidates:
        await conn.execute(
            "insert into stage_suggestions (organization_id, deal_id, suggested_stage_id,"
            " source_type, source_key, meeting_starts_at)"
            " values (%s, %s, %s, %s, %s, %s) on conflict do nothing",
            (
                org_id,
                deal["id"],
                deal["target_stage_id"],
                SOURCE_TYPE,
                event["ical_uid"],
                event["starts_at"],
            ),
        )


async def _later_occurrence(conn: Connection, org_id: UUID, event: dict[str, Any]) -> bool:
    """True when an earlier live occurrence of the event's series is stored: only the
    first occurrence of a series is a booked meeting."""
    cur = await conn.execute(
        "select 1 from calendar_events where organization_id = %s and mail_account_id = %s"
        " and series_master_id = %s and id <> %s and deleted_at is null and not is_cancelled"
        " and starts_at < %s limit 1",
        (
            org_id,
            event["mail_account_id"],
            event["series_master_id"],
            event["id"],
            event["starts_at"],
        ),
    )
    return await cur.fetchone() is not None


async def _candidates(
    conn: Connection,
    org_id: UUID,
    settings: MeetingBookedSettings,
    contacts: list[UUID],
    source_key: str,
) -> list[dict[str, Any]]:
    """Open deals of the contacts (or their companies) before their pipeline's target
    stage, without a row for this meeting and without another pending suggestion."""
    cur = await conn.execute(
        """
        select d.id, d.pipeline_id, d.updated_at, s.position
        from deals d
        join pipeline_stages s on s.organization_id = d.organization_id and s.id = d.stage_id
        where d.organization_id = %(org)s and d.deleted_at is null and s.category = 'open'
          and (d.primary_contact_id = any(%(contacts)s) or d.company_id in (
              select p.company_id from people p where p.organization_id = %(org)s
                and p.id = any(%(contacts)s) and p.company_id is not null))
          and not exists (
              select 1 from stage_suggestions x where x.organization_id = d.organization_id
                and x.deal_id = d.id and (x.status = 'pending'
                  or (x.source_type = %(source_type)s and x.source_key = %(key)s)))
        order by d.id
        for update of d
        """,
        {
            "org": org_id,
            "contacts": contacts,
            "source_type": SOURCE_TYPE,
            "key": source_key,
        },
    )
    targets: dict[UUID, dict[str, Any] | None] = {}
    found = []
    for deal in await cur.fetchall():
        pipeline_id = deal["pipeline_id"]
        if pipeline_id not in targets:
            targets[pipeline_id] = await target_stage(conn, org_id, settings, pipeline_id)
        target = targets[pipeline_id]
        if target is not None and deal["position"] < target["position"]:
            found.append({**dict(deal), "target_stage_id": target["id"]})
    return found


async def target_stage(
    conn: Connection, org_id: UUID, settings: MeetingBookedSettings, pipeline_id: UUID
) -> dict[str, Any] | None:
    """The pipeline's "Möte bokat" stage: the setting's stage when it is an open stage of
    this pipeline, else the pipeline's `meeting_booked` or `meeting` stage; None when the
    pipeline has neither."""
    cur = await conn.execute(
        "select id, key, position from pipeline_stages where organization_id = %s"
        " and pipeline_id = %s and deleted_at is null and category = 'open'"
        " and (id = %s or key = any(%s))",
        (org_id, pipeline_id, settings.stage_id, list(MEETING_STAGE_KEYS)),
    )
    rows = [dict(row) for row in await cur.fetchall()]
    for row in rows:
        if row["id"] == settings.stage_id:
            return row
    for key in MEETING_STAGE_KEYS:
        for row in rows:
            if row["key"] == key:
                return row
    return None


async def _move_automatically(
    conn: Connection, org_id: UUID, deal: dict[str, Any], event: dict[str, Any]
) -> None:
    now = clock.now()
    cur = await conn.execute(
        "insert into stage_suggestions (organization_id, deal_id, suggested_stage_id,"
        " source_type, source_key, meeting_starts_at, status, reason, decided_at)"
        " values (%s, %s, %s, %s, %s, %s, 'accepted', 'auto', %s)"
        " on conflict do nothing returning id",
        (
            org_id,
            deal["id"],
            deal["target_stage_id"],
            SOURCE_TYPE,
            event["ical_uid"],
            event["starts_at"],
            now,
        ),
    )
    row = await cur.fetchone()
    if row is None:
        return  # another member's sync moved it in the meantime
    ctx = SystemContext.for_org(org_id)
    async with _calendar_source(conn, f"stage_suggestion:{row['id']}"):
        await deal_service.move_deal_to_stage(
            conn,
            ctx,  # type: ignore[arg-type] - the system actor (no user), as in quote_backfill
            deal["id"],
            deal["target_stage_id"],
            expected_updated_at=deal["updated_at"],
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="stage_suggestion.auto_moved",
            target=("deal", deal["id"]),
            metadata={"suggestion_id": str(row["id"]), "stage_id": str(deal["target_stage_id"])},
        )


async def meeting_gone(conn: Connection, org_id: UUID, ical_uid: str) -> None:
    """The meeting was cancelled, or is gone from every member's calendar: its pending
    suggestions expire, and the deals it moved get the "ställdes in" notice."""
    cur = await conn.execute(
        "select 1 from calendar_events where organization_id = %s and ical_uid = %s"
        " and deleted_at is null and not is_cancelled limit 1",
        (org_id, ical_uid),
    )
    if await cur.fetchone() is not None:
        return  # still in someone's calendar
    now = clock.now()
    await conn.execute(
        "update stage_suggestions set status = 'expired', reason = 'meeting_cancelled',"
        " decided_at = %s where organization_id = %s and source_type = %s"
        " and source_key = %s and status = 'pending'",
        (now, org_id, SOURCE_TYPE, ical_uid),
    )
    await conn.execute(
        "update stage_suggestions set meeting_cancelled_at = %s"
        " where organization_id = %s and source_type = %s and source_key = %s"
        " and status = 'accepted' and meeting_cancelled_at is null",
        (now, org_id, SOURCE_TYPE, ical_uid),
    )


# --- a member decides ----------------------------------------------------------------------


async def suggestion_row(
    conn: Connection, ctx: OrgContext, suggestion_id: UUID, *, lock: bool = False
) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from stage_suggestions where organization_id = %s and id = %s"  # noqa: S608
        + (" for update" if lock else ""),  # a fixed suffix, never input
        (ctx.org.id, suggestion_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def accept(conn: Connection, ctx: OrgContext, suggestion_id: UUID) -> dict[str, Any]:
    """ "Flytta": move the deal as the member. If the deal was moved meanwhile (at or past
    the stage, closed, in the Papperskorg), the suggestion expires instead:
    "Affären har redan flyttats"."""
    row = await suggestion_row(conn, ctx, suggestion_id, lock=True)
    if row["status"] != "pending":
        raise ApiError(409, "not_pending", details={"status": row["status"]})
    now = clock.now()
    try:
        deal = await deal_service.live_deal(conn, ctx, row["deal_id"], lock=True)
    except ApiError:
        deal = None
    target = await _stage(conn, ctx.org.id, row["suggested_stage_id"])
    current = await _stage(conn, ctx.org.id, deal["stage_id"]) if deal else None
    if (
        deal is None
        or target is None
        or current is None
        or deal["_category"] != "open"
        or current["pipeline_id"] != target["pipeline_id"]
        or current["position"] >= target["position"]
    ):
        return await _decide(conn, ctx, row["id"], "expired", "already_moved", now)
    from crm.history.context import set_history_context

    await set_history_context(conn, source="ui", source_ref=f"stage_suggestion:{row['id']}")
    await deal_service.move_deal_to_stage(
        conn, ctx, deal["id"], target["id"], expected_updated_at=deal["updated_at"]
    )
    decided = await _decide(conn, ctx, row["id"], "accepted", None, now)
    await _audit(conn, ctx, "stage_suggestion.accepted", decided)
    return decided


async def dismiss(conn: Connection, ctx: OrgContext, suggestion_id: UUID) -> dict[str, Any]:
    """ "Ignorera" a pending suggestion, or "OK" on a cancelled meeting's notice."""
    row = await suggestion_row(conn, ctx, suggestion_id, lock=True)
    now = clock.now()
    if row["status"] == "pending":
        decided = await _decide(conn, ctx, row["id"], "dismissed", None, now)
        await _audit(conn, ctx, "stage_suggestion.dismissed", decided)
        return decided
    if row["meeting_cancelled_at"] is not None and row["notice_dismissed_at"] is None:
        cur = await conn.execute(
            "update stage_suggestions set notice_dismissed_at = %s, updated_by_user_id = %s"
            " where organization_id = %s and id = %s returning *",
            (now, ctx.user.id, ctx.org.id, row["id"]),
        )
        updated = await cur.fetchone()
        assert updated is not None  # noqa: S101 - locked above
        return dict(updated)
    raise ApiError(409, "not_pending", details={"status": row["status"]})


async def _audit(conn: Connection, ctx: OrgContext, action: str, row: dict[str, Any]) -> None:
    await log_audit(
        conn,
        ctx,
        action,
        target=("deal", row["deal_id"]),
        metadata={
            "suggestion_id": str(row["id"]),
            "stage_id": str(row["suggested_stage_id"]),
            "status": row["status"],
        },
    )


async def _decide(
    conn: Connection,
    ctx: OrgContext,
    suggestion_id: UUID,
    status: str,
    reason: str | None,
    now: datetime,
) -> dict[str, Any]:
    cur = await conn.execute(
        "update stage_suggestions set status = %s, reason = %s, decided_at = %s,"
        " decided_by_user_id = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s returning *",
        (status, reason, now, ctx.user.id, ctx.user.id, ctx.org.id, suggestion_id),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - locked by the caller
    return dict(row)


async def _stage(conn: Connection, org_id: UUID, stage_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select id, pipeline_id, position, category from pipeline_stages"
        " where organization_id = %s and id = %s and deleted_at is null",
        (org_id, stage_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


# --- reading -------------------------------------------------------------------------------

ListStatus = Literal["open", "pending", "accepted", "dismissed", "expired"]

# "open": what a member still has to see: pending suggestions, and moves whose meeting was
# cancelled afterwards ("Mötet ... ställdes in") until someone pressed OK.
_STATUS_SQL = {
    "open": "(s.status = 'pending' or (s.meeting_cancelled_at is not null"
    " and s.notice_dismissed_at is null))",
    "pending": "s.status = 'pending'",
    "accepted": "s.status = 'accepted'",
    "dismissed": "s.status = 'dismissed'",
    "expired": "s.status = 'expired'",
}

_LIST_SQL = """
select s.id, s.deal_id, s.suggested_stage_id, s.status, s.reason, s.meeting_starts_at,
       s.meeting_cancelled_at, s.notice_dismissed_at, s.decided_at, s.decided_by_user_id,
       s.created_at,
       d.name as deal_name, d.updated_at as deal_updated_at,
       st.name as stage_name, st.system_key as stage_system_key,
       contact.id as contact_id, contact.name as contact_name
  from stage_suggestions s
  join deals d on d.organization_id = s.organization_id and d.id = s.deal_id
  join pipeline_stages st on st.organization_id = s.organization_id
   and st.id = s.suggested_stage_id
  left join lateral (
      select people.id, {display} as name
        from calendar_events e
        join calendar_event_participants cp on cp.organization_id = e.organization_id
         and cp.event_id = e.id
        join people on people.organization_id = cp.organization_id and people.id = cp.person_id
       where e.organization_id = s.organization_id and e.ical_uid = s.source_key
         and people.deleted_at is null
         and (people.id = d.primary_contact_id or people.company_id = d.company_id)
       order by people.id = d.primary_contact_id desc, cp.deleted_at nulls first, people.id
       limit 1
  ) contact on true
 where s.organization_id = %(org)s and s.deleted_at is null and d.deleted_at is null
   and {status}
   and (%(deal)s::uuid is null or s.deal_id = %(deal)s)
 order by s.meeting_starts_at, s.created_at, s.id
 limit %(limit)s
"""


async def list_suggestions(
    conn: Connection,
    ctx: OrgContext,
    *,
    status: ListStatus = "open",
    deal_id: UUID | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Suggestions of the organization (or of one deal), each with its deal, stage and the
    contact the meeting was with (None when nobody of the deal is matched any more)."""
    query = _LIST_SQL.format(display=DISPLAY_SQL, status=_STATUS_SQL[status])
    cur = await conn.execute(
        query,  # type: ignore[arg-type] - fixed fragments, values as parameters
        {"org": ctx.org.id, "deal": deal_id, "limit": limit},
    )
    return [present(row) for row in await cur.fetchall()]


def present(row: Any) -> dict[str, Any]:
    cancelled = row["meeting_cancelled_at"] is not None or row["reason"] == "meeting_cancelled"
    return {
        "id": row["id"],
        # "suggestion": "Flytta affären till ...?"; "cancelled": the meeting of a move was
        # cancelled ("Mötet ... ställdes in").
        "kind": "suggestion"
        if row["status"] == "pending"
        else ("cancelled" if cancelled else "decided"),
        "status": row["status"],
        "reason": row["reason"],
        "meeting_starts_at": row["meeting_starts_at"],
        "meeting_cancelled_at": row["meeting_cancelled_at"],
        "decided_at": row["decided_at"],
        "deal": {
            "id": row["deal_id"],
            "name": row["deal_name"],
            "updated_at": row["deal_updated_at"],
        },
        "stage": {
            "id": row["suggested_stage_id"],
            "name": row["stage_name"],
            # "stages.meeting_booked": shown in the reader's language (#134).
            "system_key": row["stage_system_key"],
        },
        "contact": (
            {"id": row["contact_id"], "name": row["contact_name"]}
            if row["contact_id"] is not None
            else None
        ),
    }


async def suggestion(conn: Connection, ctx: OrgContext, suggestion_id: UUID) -> dict[str, Any]:
    """One suggestion, presented (after accept or dismiss)."""
    query = _LIST_SQL.format(display=DISPLAY_SQL, status="s.id = %(id)s")
    cur = await conn.execute(
        query,  # type: ignore[arg-type] - fixed fragments, values as parameters
        {"org": ctx.org.id, "deal": None, "limit": 1, "id": suggestion_id},
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return present(row)


# --- the deal's timeline -------------------------------------------------------------------

_ITEM_NAMESPACE = UUID("6f1c0b52-6a43-4f63-9a43-0d6c2f1d1280")


async def _timeline_items(query: SourceQuery) -> list[TimelineItem]:
    """On the Affär: "Affären flyttades till Möte bokat (möte {datum} med {namn})",
    "Mötet {datum} med {namn} ställdes in" and a dismissed suggestion. An accepted
    suggestion is the stage change itself (field history, the member as actor)."""
    cur = await query.conn.execute(
        _LIST_SQL.format(
            display=DISPLAY_SQL,
            status="(s.reason = 'auto' or s.meeting_cancelled_at is not null"
            " or s.status = 'dismissed')",
        ),  # type: ignore[arg-type] - fixed fragments, values as parameters
        {"org": query.organization_id, "deal": query.entity_id, "limit": 200},
    )
    items: list[TimelineItem] = []
    for row in await cur.fetchall():
        contact = row["contact_name"]
        params: dict[str, Any] = {
            "stage": row["stage_name"],
            "meeting_at": row["meeting_starts_at"].isoformat(),
        }
        if row["stage_system_key"]:
            params["stage_system_key"] = row["stage_system_key"]
        if contact:
            params["contact"] = contact
        suffix = "" if contact else "NoContact"
        if row["reason"] == "auto" and row["decided_at"] is not None:
            items.append(_item(row, "auto", row["decided_at"], None, f"autoMoved{suffix}", params))
        if row["meeting_cancelled_at"] is not None:
            items.append(
                _item(
                    row,
                    "cancelled",
                    row["meeting_cancelled_at"],
                    None,
                    f"meetingCancelled{suffix}",
                    params,
                )
            )
        if row["status"] == "dismissed" and row["decided_at"] is not None:
            items.append(
                _item(
                    row,
                    "dismissed",
                    row["decided_at"],
                    row["decided_by_user_id"],
                    "suggestionDismissed",
                    params,
                )
            )
    if query.before:
        items = [item for item in items if item.key < query.before]
    items.sort(key=lambda item: item.key, reverse=True)
    return items[: query.limit]


def _item(
    row: Any,
    what: str,
    occurred_at: datetime,
    member: UUID | None,
    message: str,
    params: dict[str, Any],
) -> TimelineItem:
    return TimelineItem(
        kind="child",
        id=uuid5(_ITEM_NAMESPACE, f"{row['id']}:{what}"),
        occurred_at=occurred_at,
        actor_type="user" if member else "system",
        actor_user_id=member,
        source="ui" if member else "calendar_sync",
        payload={
            "child_entity_type": "stage_suggestion",
            "child_id": str(row["id"]),
            "action": "created",
            "message_key": f"meetings.child.{message}",
            "params": params,
        },
    )


register_child_items("deal", _timeline_items)
