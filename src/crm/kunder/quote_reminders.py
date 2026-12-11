"""Offert expiry (#121): sent quotes past their "Giltig till" expire, and a sent quote gets
a reminder in "Följ upp idag" a few working days before it does.

- `reminder_date(valid_until, n, calendar)`: `valid_until` minus `n` working days of the
  organization's calendar (Swedish holidays, aftnar, its own ranges, #85); `valid_until`
  itself is not counted. Pure, so the holiday rules are a fast unit test.
- `sync_quote_reminder(conn, org_id, quote_id)`: makes the quote's reminder match the
  quote, in the caller's transaction. A live `sent` quote with a `valid_until` gets one
  follow-up of kind `quote_expiry` once its reminder date has come (and until the date
  has passed): reason "Offerten går ut {datum}". At most one per quote and `valid_until`
  (unique index), whatever became of it: a reminder marked "Klar" never comes back for the
  same date. An open reminder whose quote is accepted, rejected, withdrawn, expired,
  deleted or has another date now is cancelled (`quote_closed`). Every path that changes a
  quote's status, date, contact or Papperskorg state calls it; the daily job does too.
- `run_for_org(conn, org_id)`: the daily job for one organization (crm.worker.jobs
  .quote_expiry): expire, then bring every reminder up to date.

Everything runs in an `org_tx` or a `system_tx` for `org_id`, filters by it in every
statement and only prepares work for people: nothing is sent (R1, R8). The reminder's
draft ("Öppna utkast", crm.follow_ups.drafts) uses the template "Påminnelse om offert".
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.calendar.dates import to_org_local_date
from crm.calendar.working import WorkingCalendar
from crm.core import clock
from crm.follow_ups import engine
from crm.follow_ups.events import emit_follow_up_changed
from crm.kunder.quote_status import AWAITING_ANSWER
from crm.kunder.quotes import quote_settings
from crm.tenant.tx import Connection

Row = dict[str, Any]
KIND = "quote_expiry"
RESOLUTION = "quote_closed"


def reminder_date(valid_until: date, working_days: int, calendar: WorkingCalendar) -> date:
    """The day a quote valid until `valid_until` is due a reminder: `working_days` working
    days before it, not counting `valid_until` itself (0: the last valid day)."""
    if working_days <= 0:
        return valid_until
    return calendar.subtract_working_days(valid_until, working_days)


def latest_valid_until_due(today: date, working_days: int, calendar: WorkingCalendar) -> date:
    """The latest `valid_until` whose reminder date is today or earlier: a quote valid
    longer than this is not due yet. (The n-th working day after today: every later date
    has n working days between today and itself.)"""
    if working_days <= 0:
        return today
    return calendar.add_working_days(today, working_days)


async def _quote(conn: Connection, org_id: UUID, quote_id: UUID) -> Row | None:
    cur = await conn.execute(
        "select * from quotes where organization_id = %s and id = %s", (org_id, quote_id)
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _owner(conn: Connection, org_id: UUID, quote: Row) -> UUID:
    """The quote's Ansvarig if they can still own a follow-up, else the deal's, else the
    longest-standing admin (the engine's last resort)."""
    cur = await conn.execute(
        "select owner_user_id from deals where organization_id = %s and id = %s",
        (org_id, quote["deal_id"]),
    )
    deal = await cur.fetchone()
    for candidate in (quote["owner_user_id"], deal["owner_user_id"] if deal else None):
        if await engine._active_member(conn, org_id, candidate):
            assert candidate is not None  # noqa: S101 - _active_member is False for None
            return candidate
    return await engine._longest_standing_admin(conn, org_id)


async def sync_quote_reminder(
    conn: Connection,
    org_id: UUID,
    quote_id: UUID,
    *,
    actor_user_id: UUID | None = None,
    now: datetime | None = None,
) -> bool:
    """Bring the quote's reminder in line with the quote (see the module docstring).
    True when it created a reminder."""
    now = now or clock.now()
    quote = await _quote(conn, org_id, quote_id)
    if quote is None:
        return False
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and quote_id = %s"
        " and kind = %s and status = 'open' and deleted_at is null for update",
        (org_id, quote_id, KIND),
    )
    open_rows = [dict(r) for r in await cur.fetchall()]
    awaiting = (
        quote["deleted_at"] is None
        and quote["status"] == AWAITING_ANSWER
        and quote["valid_until"] is not None
    )
    kept: Row | None = None
    for row in open_rows:
        if awaiting and row["quote_valid_until"] == quote["valid_until"]:
            kept = row
            continue
        await engine._close(conn, org_id, row, "cancelled", RESOLUTION, actor_user_id)
    if not awaiting:
        return False
    if kept is not None:
        # The quote's Kontaktperson is whom the reminder's draft is for.
        if kept["contact_id"] != quote["contact_person_id"]:
            await conn.execute(
                "update follow_ups set contact_id = %s, updated_by_user_id = %s"
                " where organization_id = %s and id = %s",
                (quote["contact_person_id"], actor_user_id, org_id, kept["id"]),
            )
        return False
    org_calendar = await engine.org_calendar_at(conn, org_id, now)
    today = to_org_local_date(now, org_calendar.timezone)
    valid_until: date = quote["valid_until"]
    working_days = (await quote_settings(conn, org_id)).expiry_reminder_working_days
    if not reminder_date(valid_until, working_days, org_calendar.calendar) <= today <= valid_until:
        return False
    cur = await conn.execute(
        "select 1 from follow_ups where organization_id = %s and quote_id = %s"
        " and quote_valid_until = %s and kind = %s",
        (org_id, quote_id, valid_until, KIND),
    )
    if await cur.fetchone() is not None:
        return False  # done or cancelled earlier: once per date
    owner = await _owner(conn, org_id, quote)
    cur = await conn.execute(
        "insert into follow_ups (organization_id, contact_id, company_id, deal_id,"
        " owner_user_id, kind, due_date, original_due_date, quote_id, quote_valid_until,"
        " created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (organization_id, quote_id, quote_valid_until)"
        " where kind = 'quote_expiry' do nothing returning *",
        (
            org_id,
            quote["contact_person_id"],
            quote["company_id"],
            quote["deal_id"],
            owner,
            KIND,
            today,
            today,
            quote_id,
            valid_until,
            actor_user_id,
            actor_user_id,
        ),
    )
    created = await cur.fetchone()
    if created is not None:
        await emit_follow_up_changed(conn, org_id, created["contact_id"], created["deal_id"])
    return created is not None


async def expire_quotes(conn: Connection, org_id: UUID, today: date) -> list[UUID]:
    """Sent quotes whose "Giltig till" is before `today` become `expired`, as the
    transaction's actor (the system in the job): history records sent -> expired and the
    audit log `quote.status_changed`. A second run the same day finds none."""
    cur = await conn.execute(
        "update quotes set status = 'expired', updated_by_user_id = null"
        " where organization_id = %s and status = 'sent' and valid_until < %s"
        " and deleted_at is null returning id",
        (org_id, today),
    )
    expired = [row["id"] for row in await cur.fetchall()]
    for quote_id in expired:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="quote.status_changed",
            target=("quote", quote_id),
            metadata={"action": "expire", "from": "sent", "to": "expired"},
        )
        await sync_quote_reminder(conn, org_id, quote_id)
    return expired


async def run_for_org(
    conn: Connection, org_id: UUID, now: datetime | None = None
) -> dict[str, int]:
    """The daily expiry job for one organization, in its `system_tx`."""
    now = now or clock.now()
    org_calendar = await engine.org_calendar_at(conn, org_id, now)
    today = to_org_local_date(now, org_calendar.timezone)
    expired = await expire_quotes(conn, org_id, today)
    working_days = (await quote_settings(conn, org_id)).expiry_reminder_working_days
    latest = latest_valid_until_due(today, working_days, org_calendar.calendar)
    # Quotes that may be due a reminder, and every quote with an open one (a reminder whose
    # quote changed by a path that did not sync it is closed here at the latest).
    cur = await conn.execute(
        "select id from quotes where organization_id = %s and status = 'sent'"
        " and deleted_at is null and valid_until between %s and %s"
        " union select quote_id from follow_ups where organization_id = %s and kind = %s"
        " and status = 'open' and deleted_at is null",
        (org_id, today, latest, org_id, KIND),
    )
    candidates = sorted({row["id"] for row in await cur.fetchall()})
    created = 0
    for quote_id in candidates:
        created += await sync_quote_reminder(conn, org_id, quote_id, now=now)
    return {"expired": len(expired), "reminders": created}
