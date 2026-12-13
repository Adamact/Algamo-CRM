"""The calendar sync (#127): one run for one mailbox.

    status = await sync_calendar(db, settings, mail_provider, source, mail_account_id, user_id)

1. **Lease** on `calendar_sync_states.locked_until`: two workers never sync one calendar.
2. **Consent.** Without Calendars.ReadBasic among the granted scopes the run stops
   (`needs_consent`); the E-post page offers "Anslut kalender" again.
3. **Links.** Every active link of the mailbox with the calendar on. The calendar is read
   once and each organization keeps what concerns its own contacts.
4. **Window.** An initial pass reads `calendarView/delta` from 30 days back to 90 days
   ahead; later runs follow the stored deltaLink. After a week the window slides with a
   new initial pass (stored meetings outside the new window stay).
5. **What an organization keeps.** Never private events, never an event with a
   participant on the organization's exclusions (#78), never an event where every
   participant is a member or shares the mailbox owner's own (non-free-mail) domain.
   With "Endast tid och deltagare" the subject is not stored. Participants are matched
   to that organization's contacts and members only (crm.mail.ingest.matcher's
   directory). `@removed`, and an event that became private or internal, soft-deletes.
6. **Errors.** 410 / `syncStateNotFound` / `resyncRequired` restarts the window once; 429
   and 503 wait for Retry-After; 401 refreshes the token once, then the mailbox needs a
   new sign-in; 403 means the calendar consent is gone. Five failures in a row:
   `failing` (the E-post page says so; it keeps trying).

Logs carry counts and codes only, never addresses or subjects.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.mail import tokens
from crm.mail.exclusions import active_patterns
from crm.mail.exclusions import matches as excluded_by
from crm.mail.free_email_domains import is_free_email_domain
from crm.mail.graph.client import GraphError
from crm.mail.ingest.matcher import OrgDirectory
from crm.mail.ingest.normalize import domain_of, normalize_address
from crm.mail.provider import MailProvider
from crm.mail.repo.accounts import mail_sync_tx
from crm.mail.repo.messages_internal import load_directory
from crm.mail.scopes import has_calendar_scope
from crm.meetings import state as states
from crm.meetings.graph import (
    Attendee,
    CalendarEvent,
    CalendarPage,
    CalendarSource,
    UnexpectedCalendarCursor,
)
from crm.meetings.meeting_booked import StoredMeeting, on_meetings_stored
from crm.security.keyring import Keyring, KeyringError, keyring_from_settings
from crm.tenant.tx import Connection, set_context

logger = logging.getLogger("crm.meetings.sync")

WINDOW_BACK = timedelta(days=30)
WINDOW_AHEAD = timedelta(days=90)
SLIDE_AFTER = timedelta(days=7)
LEASE_MINUTES = 10
TIME_BUDGET_SECONDS = 240.0
FAILING_AFTER = 5
DEFAULT_THROTTLE_SECONDS = 60.0
RESYNC_CODES = frozenset(
    {"syncStateNotFound", "SyncStateNotFound", "resyncRequired", "syncStateInvalid"}
)


@dataclass(frozen=True)
class CalendarLink:
    organization_id: UUID
    link_id: UUID
    share: str


@dataclass
class Counts:
    pages: int = 0
    stored: int = 0
    removed: int = 0


class _Stop(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


async def _org_context(conn: Connection, org_id: UUID, user_id: UUID) -> None:
    await set_context(
        conn, org_id=org_id, user_id=user_id, actor_type="system", source="email-sync"
    )


async def calendar_links(db: Database, user_id: UUID, mail_account_id: UUID) -> list[CalendarLink]:
    found: list[CalendarLink] = []
    async with mail_sync_tx(db, user_id) as conn:
        cur = await conn.execute("select crm_mail_link_orgs(%s) as org_id", (mail_account_id,))
        org_ids = [row["org_id"] for row in await cur.fetchall()]
        for org_id in org_ids:
            await _org_context(conn, org_id, user_id)
            cur = await conn.execute(
                "select id, calendar_share from mail_account_org_links"
                " where organization_id = %s and mail_account_id = %s and deleted_at is null"
                " and status = 'active' and calendar_enabled",
                (org_id, mail_account_id),
            )
            found += [
                CalendarLink(org_id, row["id"], row["calendar_share"])
                for row in await cur.fetchall()
            ]
    return found


async def _account(db: Database, user_id: UUID, mail_account_id: UUID) -> dict[str, Any] | None:
    async with mail_sync_tx(db, user_id) as conn:
        cur = await conn.execute(
            "select email_address, granted_scopes from mail_accounts"
            " where id = %s and user_id = %s and status = 'active' and deleted_at is null",
            (mail_account_id, user_id),
        )
        row = await cur.fetchone()
    return dict(row) if row else None


def _window(now: datetime) -> tuple[datetime, datetime]:
    today = datetime(now.year, now.month, now.day, tzinfo=UTC)
    return today - WINDOW_BACK, today + WINDOW_AHEAD


def _participants(event: CalendarEvent) -> list[tuple[str, Attendee, bool]]:
    """(normalized address, attendee, is organizer), one per address, organizer first."""
    seen: dict[str, tuple[str, Attendee, bool]] = {}
    entries = [(event.organizer, True)] if event.organizer else []
    entries += [(a, False) for a in event.attendees]
    for attendee, organizer in entries:
        if attendee is None:
            continue
        address = normalize_address(attendee.email) or attendee.email.lower()
        if address in seen:
            if organizer:
                continue
            # The organizer's own attendee entry carries the response.
            kept = seen[address]
            seen[address] = (address, Attendee(address, kept[1].name, attendee.response), kept[2])
            continue
        seen[address] = (address, attendee, organizer)
    return list(seen.values())


def is_internal(addresses: list[str], directory: OrgDirectory, owner_domain: str | None) -> bool:
    """Every participant is a member, or at the mailbox owner's own company domain."""
    for address in addresses:
        if address in directory.members:
            continue
        domain = domain_of(address) if "@" in address else ""
        if owner_domain and domain == owner_domain and not is_free_email_domain(domain):
            continue
        return False
    return True


async def _soft_delete(
    conn: Connection, org_id: UUID, mail_account_id: UUID, external_ids: list[str]
) -> list[UUID]:
    """The ids of the events removed now."""
    if not external_ids:
        return []
    cur = await conn.execute(
        "update calendar_events set deleted_at = now()"
        " where organization_id = %s and mail_account_id = %s and external_id = any(%s)"
        " and deleted_at is null returning id",
        (org_id, mail_account_id, external_ids),
    )
    return [UUID(str(row["id"])) for row in await cur.fetchall()]


_EVENT_FIELDS = (
    "ical_uid",
    "series_master_id",
    "subject",
    "starts_at",
    "ends_at",
    "is_all_day",
    "is_cancelled",
    "organizer_email",
    "is_online_meeting",
    "show_as",
    "external_last_modified_at",
)
_SELECT_EVENT = (
    "select id, deleted_at, "  # noqa: S608 - fixed column list
    + ", ".join(_EVENT_FIELDS)
    + " from calendar_events where organization_id = %s and mail_account_id = %s"
    " and external_id = %s for update"
)
_INSERT_EVENT = (
    "insert into calendar_events (organization_id, mail_account_id, external_id, "  # noqa: S608
    + ", ".join(_EVENT_FIELDS)
    + ") values (%s, %s, %s, "
    + ", ".join(["%s"] * len(_EVENT_FIELDS))
    + ") returning id"
)


async def _upsert_event(
    conn: Connection, org_id: UUID, mail_account_id: UUID, event: CalendarEvent, share: str
) -> UUID:
    values = {
        "ical_uid": event.ical_uid,
        "series_master_id": event.series_master_id,
        "subject": event.subject if share == "subject" else None,
        "starts_at": event.starts_at,
        "ends_at": event.ends_at,
        "is_all_day": event.is_all_day,
        "is_cancelled": event.is_cancelled,
        "organizer_email": (
            normalize_address(event.organizer.email) or event.organizer.email
            if event.organizer
            else None
        ),
        "is_online_meeting": event.is_online_meeting,
        "show_as": event.show_as,
        "external_last_modified_at": event.last_modified_at,
    }
    cur = await conn.execute(
        _SELECT_EVENT,
        (org_id, mail_account_id, event.external_id),
    )
    row = await cur.fetchone()
    if row is None:
        cur = await conn.execute(
            _INSERT_EVENT,
            (org_id, mail_account_id, event.external_id, *values.values()),
        )
        created = await cur.fetchone()
        assert created is not None  # noqa: S101 - returning id
        return UUID(str(created["id"]))
    changed = {k: v for k, v in values.items() if row[k] != v}
    if changed or row["deleted_at"] is not None:
        sets = ", ".join(f"{k} = %s" for k in changed)
        await conn.execute(
            "update calendar_events set "  # noqa: S608 - column names from _EVENT_FIELDS
            + (sets + ", " if sets else "")
            + "deleted_at = null, deleted_by_user_id = null"
            " where organization_id = %s and id = %s",
            (*changed.values(), org_id, row["id"]),
        )
    return UUID(str(row["id"]))


async def _sync_participants(
    conn: Connection,
    org_id: UUID,
    event_id: UUID,
    wanted: list[tuple[str, Attendee, bool]],
    directory: OrgDirectory,
) -> set[UUID]:
    """Store the event's participants; returns the contacts matched to it now that were
    not before (#128: a booked meeting closes their follow-ups)."""
    newly_matched: set[UUID] = set()
    cur = await conn.execute(
        "select id, email, display_name, person_id, user_id, response_status, is_organizer"
        " from calendar_event_participants"
        " where organization_id = %s and event_id = %s and deleted_at is null",
        (org_id, event_id),
    )
    existing = {row["email"]: row for row in await cur.fetchall()}
    for address, attendee, organizer in wanted:
        user_id = directory.members.get(address)
        contact = directory.contacts.get(address) if user_id is None else None
        values = {
            "display_name": attendee.name,
            "person_id": contact[0] if contact else None,
            "user_id": user_id,
            "response_status": attendee.response,
            "is_organizer": organizer,
        }
        row = existing.pop(address, None)
        if values["person_id"] is not None and (row is None or row["person_id"] is None):
            newly_matched.add(values["person_id"])
        if row is None:
            await conn.execute(
                "insert into calendar_event_participants (organization_id, event_id, email,"
                " display_name, person_id, user_id, response_status, is_organizer)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s)",
                (org_id, event_id, address, *values.values()),
            )
            continue
        changed = {k: v for k, v in values.items() if row[k] != v}
        if changed:
            sets = ", ".join(f"{k} = %s" for k in changed)
            await conn.execute(
                f"update calendar_event_participants set {sets}"  # noqa: S608 - fixed names
                " where organization_id = %s and id = %s",
                (*changed.values(), org_id, row["id"]),
            )
    for row in existing.values():
        await conn.execute(
            "update calendar_event_participants set deleted_at = now()"
            " where organization_id = %s and id = %s",
            (org_id, row["id"]),
        )
    return newly_matched


async def store_page(
    conn: Connection,
    link: CalendarLink,
    user_id: UUID,
    mail_account_id: UUID,
    owner_domain: str | None,
    page: CalendarPage,
) -> tuple[int, int]:
    """One organization's share of a page, in that organization's context. Returns
    (stored, removed)."""
    org_id = link.organization_id
    patterns = await active_patterns(conn, org_id, user_id)
    wanted = {event.external_id: _participants(event) for event in page.events}
    addresses = {address for entries in wanted.values() for address, _, _ in entries}
    directory = await load_directory(conn, org_id, addresses)
    gone = list(page.removed_ids)
    meetings: list[StoredMeeting] = []
    for event in page.events:
        entries = wanted[event.external_id]
        event_addresses = [address for address, _, _ in entries]
        if (
            event.is_private
            or not entries
            or any(excluded_by(a, p) for a in event_addresses for p in patterns)
            or is_internal(event_addresses, directory, owner_domain)
        ):
            gone.append(event.external_id)
            continue
        event_id = await _upsert_event(conn, org_id, mail_account_id, event, link.share)
        matched = await _sync_participants(conn, org_id, event_id, entries, directory)
        meetings.append(StoredMeeting(event_id, matched))
    removed = await _soft_delete(conn, org_id, mail_account_id, gone)
    # "Möte bokat" (#128): suggest or move deals, close follow-ups, expire cancelled ones.
    await on_meetings_stored(conn, org_id, meetings, removed)
    return len(meetings), len(removed)


class _Run:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        provider: MailProvider,
        source: CalendarSource,
        keyring: Keyring,
        user_id: UUID,
        mail_account_id: UUID,
        token: str,
        deadline: float,
        monotonic: Callable[[], float],
    ) -> None:
        self.db = db
        self.settings = settings
        self.provider = provider
        self.source = source
        self.keyring = keyring
        self.user_id = user_id
        self.mail_account_id = mail_account_id
        self.token = token
        self.refreshed = False
        self.deadline = deadline
        self.monotonic = monotonic
        self.counts = Counts()

    async def refresh(self) -> None:
        if self.refreshed:
            async with mail_sync_tx(self.db, self.user_id) as conn:
                await conn.execute(
                    "update mail_accounts set status = 'needs_reauth',"
                    " status_reason = 'unauthorized', auth_failed_at = now()"
                    " where id = %s and user_id = %s and status = 'active'",
                    (self.mail_account_id, self.user_id),
                )
            raise _Stop("needs_reauth")
        self.refreshed = True
        try:
            self.token = await tokens.get_valid_access_token(
                self.db,
                self.settings,
                self.provider,
                self.user_id,
                self.mail_account_id,
                force_refresh=True,
            )
        except tokens.MailReauthRequired:
            raise _Stop("needs_reauth") from None

    async def fetch(self, cursor: str | None, start: datetime, end: datetime) -> CalendarPage:
        while True:
            try:
                return await self.source.list_events(
                    self.token, cursor=cursor, start=start, end=end
                )
            except GraphError as error:
                if error.status != 401:
                    raise
                await self.refresh()

    async def hand_over(
        self, links: list[CalendarLink], owner_domain: str | None, page: CalendarPage
    ) -> None:
        self.counts.pages += 1
        async with mail_sync_tx(self.db, self.user_id) as conn:
            for link in links:
                await _org_context(conn, link.organization_id, self.user_id)
                stored, removed = await store_page(
                    conn, link, self.user_id, self.mail_account_id, owner_domain, page
                )
                self.counts.stored += stored
                self.counts.removed += removed

    async def run(self, links: list[CalendarLink], owner_domain: str | None) -> str:
        async with mail_sync_tx(self.db, self.user_id) as conn:
            current = await states.read(conn, self.keyring, self.user_id, self.mail_account_id)
        now = clock.now()
        start, end = current.window_start, current.window_end
        stale = start is None or start + WINDOW_BACK + SLIDE_AFTER <= now
        cursor = current.next_link or current.delta_link
        if stale or cursor is None or end is None:
            start, end = _window(now)
            cursor = None
            async with mail_sync_tx(self.db, self.user_id) as conn:
                await states.start_window(conn, self.user_id, self.mail_account_id, start, end)
        assert start is not None and end is not None  # noqa: S101 - set above
        resynced = False
        while True:
            if self.monotonic() >= self.deadline:
                return "partial"
            try:
                page = await self.fetch(cursor, start, end)
            except (GraphError, UnexpectedCalendarCursor) as error:
                status = getattr(error, "status", 0)
                code = str(getattr(error, "code", "unexpected_cursor"))
                if (
                    status == 410 or code in RESYNC_CODES or not isinstance(error, GraphError)
                ) and not resynced:
                    resynced = True
                    start, end = _window(clock.now())
                    cursor = None
                    async with mail_sync_tx(self.db, self.user_id) as conn:
                        await states.start_window(
                            conn, self.user_id, self.mail_account_id, start, end
                        )
                    logger.info("calendar sync resync")
                    continue
                async with mail_sync_tx(self.db, self.user_id) as conn:
                    if status in (429, 503):
                        wait = getattr(error, "retry_after", None) or DEFAULT_THROTTLE_SECONDS
                        await states.throttle(
                            conn,
                            self.user_id,
                            self.mail_account_id,
                            clock.now() + timedelta(seconds=wait),
                        )
                        logger.info("calendar sync throttled", extra={"seconds": wait})
                        return "throttled"
                    if status == 403:
                        await states.set_status(
                            conn, self.user_id, self.mail_account_id, "needs_consent", code
                        )
                        return "needs_consent"
                    failures = await states.record_failure(
                        conn, self.user_id, self.mail_account_id, code, FAILING_AFTER
                    )
                logger.warning("calendar sync failed", extra={"code": code, "failures": failures})
                return "failed"
            await self.hand_over(links, owner_domain, page)
            async with mail_sync_tx(self.db, self.user_id) as conn:
                if page.next_cursor:
                    await states.save_next(
                        conn, self.keyring, self.user_id, self.mail_account_id, page.next_cursor
                    )
                else:
                    await states.complete(
                        conn, self.keyring, self.user_id, self.mail_account_id, page.delta_cursor
                    )
            if not page.next_cursor:
                return "synced"
            cursor = page.next_cursor


async def sync_calendar(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    source: CalendarSource,
    mail_account_id: UUID,
    user_id: UUID,
    *,
    budget_seconds: float = TIME_BUDGET_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
) -> str:
    """synced, partial, throttled, failed, locked, needs_consent, needs_reauth,
    unavailable or no_links."""
    started = monotonic()
    async with mail_sync_tx(db, user_id) as conn:
        if not await states.acquire(conn, user_id, mail_account_id, LEASE_MINUTES):
            return "locked"
    status = "unavailable"
    counts = Counts()
    try:
        status, counts = await _sync(
            db,
            settings,
            provider,
            source,
            mail_account_id,
            user_id,
            started + budget_seconds,
            monotonic,
        )
    finally:
        async with mail_sync_tx(db, user_id) as conn:
            await states.release(
                conn, user_id, mail_account_id, status in ("synced", "partial", "no_links")
            )
        logger.info(
            "calendar sync run",
            extra={
                "status": status,
                "pages": counts.pages,
                "stored": counts.stored,
                "removed": counts.removed,
                "duration_ms": int((monotonic() - started) * 1000),
            },
        )
    return status


async def _sync(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    source: CalendarSource,
    mail_account_id: UUID,
    user_id: UUID,
    deadline: float,
    monotonic: Callable[[], float],
) -> tuple[str, Counts]:
    account = await _account(db, user_id, mail_account_id)
    if account is None:
        return "unavailable", Counts()
    if not has_calendar_scope(account["granted_scopes"] or []):
        async with mail_sync_tx(db, user_id) as conn:
            await states.set_status(conn, user_id, mail_account_id, "needs_consent", None)
        return "needs_consent", Counts()
    links = await calendar_links(db, user_id, mail_account_id)
    if not links:
        return "no_links", Counts()
    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        return "unavailable", Counts()
    try:
        token = await tokens.get_valid_access_token(
            db, settings, provider, user_id, mail_account_id
        )
    except tokens.MailReauthRequired:
        return "needs_reauth", Counts()
    except tokens.MailTokenUnavailable:
        return "unavailable", Counts()
    owner = normalize_address(account["email_address"])
    owner_domain = domain_of(owner) if owner else None
    run = _Run(
        db,
        settings,
        provider,
        source,
        keyring,
        user_id,
        mail_account_id,
        token,
        deadline,
        monotonic,
    )
    try:
        status = await run.run(links, owner_domain)
    except _Stop as stop:
        return stop.status, run.counts
    return status, run.counts
