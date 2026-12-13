"""The newsletter sync to the organization's ESP (#141). Nothing here sends anything (R1):
the client can only manage contacts and lists (crm.esp.allowlist).

    await sync_org(db, settings, keyring, org_id, factory)

One run, for one organization, under a per-organization advisory lock (a second run at
the same time returns `{"skipped": "running"}`). Each step commits on its own, so a run
that fails half way keeps what it finished; every read and write is in a `system_tx` of
the organization, so row-level security applies throughout.

1. Erased contacts (their link lost its person when the contact was deleted) are deleted
   in the ESP by address, then their link row.
2. The audience (crm.newsletter.eligibility.newsletter_audience_sql) and, per active
   segment, its shared people view intersected with the audience: a segment can never
   add anyone outside it. Each segment gets its own ESP list on its first sync.
3. Every list the CRM put an address on that it no longer belongs on is left: opted out,
   suppressed, erased, no longer in the segment, the segment deleted or switched off, or
   the address changed. A link left on no list is deleted (with its address).
4. The rest is upserted, new or changed people first to the audience list, then to their
   segment lists. Right before each batch every address is checked against the
   suppression list once more, so an address suppressed during the run is never sent.

The payload is the minimum (`payload()`): address, first and last name, company name,
`crm_basis` (`subscriber` or `customer`) and the contact's id. The result (counts and
error codes only) goes to `esp_connections.last_sync_result`; a run that changed
something writes `esp.sync_completed`, a failed one `esp.sync_failed`, and the next
attempt waits with backoff (the definer function `crm_esp_sync_due_orgs`).
"""

import hashlib
import json
import logging
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from crm.audit.service import log_audit_as
from crm.auth.deps import CurrentUser
from crm.auth.permissions import permissions_for
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.esp.base import (
    EspAuthError,
    EspClient,
    EspContact,
    EspError,
    EspNotFound,
    EspRateLimited,
    EspUnavailable,
    EspValidationError,
)
from crm.gdpr.email_hash import SuppressionKeyMissing, email_hash
from crm.kunder.view_config import ViewConfig
from crm.newsletter.eligibility import newsletter_audience_sql
from crm.newsletter.esp_connection import ENTITY, decrypt_key, get_connection, is_connected
from crm.newsletter.terms import CHANNEL
from crm.records.query import matching_ids
from crm.security.keyring import Keyring, KeyringError
from crm.tenant.context import Membership, Organization, OrgContext
from crm.tenant.tx import Connection, system_tx

logger = logging.getLogger("crm.newsletter.esp_sync")

EspFactory = Callable[[str, str], EspClient]
SOURCE = "newsletter_sync"
BATCH = 500
# Contacts in one segment's view; a bigger view is cut off (and reported).
SEGMENT_LIMIT = 50_000

_AUDIENCE = """
select a.person_id, a.email, p.first_name, p.last_name, c.name as company_name,
       exists (
           select 1 from marketing_consents mc
           where mc.organization_id = p.organization_id and mc.person_id = p.id
             and mc.channel = {channel} and mc.status = 'confirmed'
             and mc.basis = 'double_opt_in' and mc.email = a.email
       ) as subscriber
from ({audience}) a
join people p on p.organization_id = {org} and p.id = a.person_id
left join companies c
  on c.organization_id = p.organization_id and c.id = p.company_id and c.deleted_at is null
"""


@dataclass(frozen=True)
class Member:
    person_id: UUID
    email: str
    attributes: dict[str, str]

    @property
    def payload_hash(self) -> str:
        return payload_hash(self.email, self.attributes)

    def contact(self) -> EspContact:
        return EspContact(self.email, self.attributes)


@dataclass
class Segment:
    id: UUID
    name: str
    list_id: str | None
    members: set[UUID] = field(default_factory=set)


def payload(row: dict[str, Any]) -> dict[str, str]:
    """The attributes the ESP gets for a contact, and nothing else (data minimisation):
    no phone number, note, deal or custom field."""
    values = {
        "first_name": row.get("first_name"),
        "last_name": row.get("last_name"),
        "company": row.get("company_name"),
        "crm_basis": "subscriber" if row.get("subscriber") else "customer",
        "crm_id": str(row["person_id"]),
    }
    return {key: str(value) for key, value in values.items() if value not in (None, "")}


def payload_hash(email: str, attributes: dict[str, str]) -> str:
    text = json.dumps(
        {"email": email.lower(), "attributes": attributes}, sort_keys=True, ensure_ascii=False
    )
    return hashlib.sha256(text.encode()).hexdigest()


def failure_code(error: BaseException) -> str:
    """A short code for the settings page ("Synken misslyckades: …") and the audit log."""
    if isinstance(error, EspAuthError):
        return "auth_failed"
    if isinstance(error, EspRateLimited):
        return "rate_limited"
    if isinstance(error, EspUnavailable):
        return "unavailable"
    if isinstance(error, EspNotFound):
        return "list_not_found"
    if isinstance(error, EspError):
        return error.code[:60]
    if isinstance(error, KeyringError):
        return "key_unreadable"
    if isinstance(error, SuppressionKeyMissing):
        return "suppression_key_missing"
    return "internal_error"


# -- reading --------------------------------------------------------------------------------


async def _audience(conn: Connection, org_id: UUID) -> dict[UUID, Member]:
    query = sql.SQL(_AUDIENCE).format(  # type: ignore[arg-type] - a constant, not input
        channel=sql.Literal(CHANNEL),
        audience=newsletter_audience_sql(org_id),
        org=sql.Literal(org_id),
    )
    cur = await conn.execute(query)
    members: dict[UUID, Member] = {}
    for row in await cur.fetchall():
        members[row["person_id"]] = Member(row["person_id"], row["email"], payload(row))
    return members


async def _view_context(
    conn: Connection, db: Database, org_id: UUID, user_id: UUID | None
) -> OrgContext:
    """The context a segment's view is evaluated in: the organization, as the segment's
    creator (a "mine" filter means theirs). Never used for a permission check."""
    cur = await conn.execute(
        "select id, name, slug, kind, default_locale, time_zone, currency, accent_color"
        " from organizations where id = %s",
        (org_id,),
    )
    org = await cur.fetchone()
    assert org is not None  # noqa: S101 - the transaction's own organization
    return OrgContext(
        org=Organization(
            id=org["id"],
            name=org["name"],
            slug=org["slug"],
            kind=org["kind"],
            default_locale=org["default_locale"],
            time_zone=org["time_zone"],
            currency=str(org["currency"]).strip(),
            accent_color=org["accent_color"],
        ),
        membership=Membership(
            id=UUID(int=0), role="reader", status="active", title=None, last_seen_at=None
        ),
        user=CurrentUser(
            id=user_id or UUID(int=0),
            email="",
            display_name="Nyhetsbrevssynk",
            locale=None,
            session_id=UUID(int=0),
        ),
        request_id=None,
        db=db,
        permissions=permissions_for("reader"),
    )


async def _segments(
    conn: Connection, db: Database, org_id: UUID, audience: dict[UUID, Member]
) -> tuple[list[Segment], list[str]]:
    """The active segments with their members (always inside the audience), and the
    codes of segments that could not be evaluated."""
    cur = await conn.execute(
        "select s.id, s.name, s.esp_list_id, s.created_by_user_id, v.config, v.object_type,"
        " v.visibility, v.deleted_at as view_deleted_at"
        " from newsletter_segments s left join saved_views v"
        " on v.organization_id = s.organization_id and v.id = s.saved_view_id"
        " where s.organization_id = %s and s.deleted_at is null and s.is_active"
        " order by s.name, s.id",
        (org_id,),
    )
    segments: list[Segment] = []
    problems: list[str] = []
    for row in await cur.fetchall():
        segment = Segment(row["id"], row["name"], row["esp_list_id"])
        segments.append(segment)
        usable = (
            row["config"] is not None
            and row["view_deleted_at"] is None
            and row["object_type"] == "person"
            and row["visibility"] == "organization"
        )
        if not usable:
            # The view was deleted or made private: the segment is empty until it is
            # pointed at another view, so its list is emptied rather than left stale.
            problems.append("view_unavailable")
            continue
        config = ViewConfig.model_validate(row["config"])
        ctx = await _view_context(conn, db, org_id, row["created_by_user_id"])
        ids = await matching_ids(
            conn,
            ctx,
            "person",
            search=config.search or None,
            filters=config.filters,
            limit=SEGMENT_LIMIT,
        )
        if len(ids) > SEGMENT_LIMIT:
            problems.append("segment_too_large")
        segment.members = {pid for pid in ids[:SEGMENT_LIMIT] if pid in audience}
    return segments, problems


async def _links(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select id, person_id, email, list_ids, last_payload_hash from esp_contact_links"
        " where organization_id = %s",
        (org_id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def _open_suppressions(
    conn: Connection, settings: Settings, org_id: UUID, members: Sequence[Member]
) -> set[str]:
    """The addresses among `members` under an open marketing suppression right now."""
    hashes: dict[str, str] = {}
    for member in members:
        try:
            hashes[email_hash(settings, org_id, member.email)] = member.email
        except ValueError:
            continue
    if not hashes:
        return set()
    cur = await conn.execute(
        "select email_hash from marketing_suppressions"
        " where organization_id = %s and email_hash = any(%s) and lifted_at is null",
        (org_id, list(hashes)),
    )
    return {hashes[row["email_hash"]] for row in await cur.fetchall()}


# -- one run ------------------------------------------------------------------------------


def _batches(items: Sequence[Any], size: int = BATCH) -> list[Sequence[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


class _Run:
    def __init__(self, db: Database, settings: Settings, org_id: UUID, client: EspClient) -> None:
        self.db = db
        self.settings = settings
        self.org_id = org_id
        self.client = client
        self.counts: dict[str, int] = defaultdict(int)
        self.problems: list[str] = []

    def tx(self) -> Any:
        return system_tx(self.db, self.org_id, source=SOURCE)  # type: ignore[arg-type]

    async def delete_erased(self) -> None:
        async with self.tx() as conn:
            erased = [link for link in await _links(conn, self.org_id) if link["person_id"] is None]
        for link in erased:
            await self.client.delete_contact(link["email"])
            async with self.tx() as conn:
                await conn.execute(
                    "delete from esp_contact_links where organization_id = %s and id = %s",
                    (self.org_id, link["id"]),
                )
            self.counts["deleted"] += 1

    async def ensure_segment_lists(self, segments: list[Segment]) -> None:
        for segment in segments:
            if segment.list_id is not None:
                continue
            segment.list_id = await self.client.ensure_list(segment.name)
            async with self.tx() as conn:
                await conn.execute(
                    "update newsletter_segments set esp_list_id = %s"
                    " where organization_id = %s and id = %s",
                    (segment.list_id, self.org_id, segment.id),
                )

    async def remove(
        self,
        links: list[dict[str, Any]],
        audience: dict[UUID, Member],
        targets: dict[UUID, set[str]],
    ) -> None:
        drops: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for link in links:
            member = audience.get(link["person_id"])
            keep = targets.get(link["person_id"], set()) if member else set()
            if member is not None and member.email != link["email"]:
                keep = set()  # the address changed: the old one leaves every list
            for list_id in link["list_ids"]:
                if list_id not in keep:
                    drops[list_id].append(link)
        for list_id, group in drops.items():
            for batch in _batches(group):
                await self._remove_from_list(list_id, [link["email"] for link in batch])
                async with self.tx() as conn:
                    await conn.execute(
                        "update esp_contact_links set list_ids = array_remove(list_ids, %s)"
                        " where organization_id = %s and id = any(%s)",
                        (list_id, self.org_id, [link["id"] for link in batch]),
                    )
                self.counts["removed"] += len(batch)
        async with self.tx() as conn:
            # On no list any more: the address is not kept.
            await conn.execute(
                "delete from esp_contact_links where organization_id = %s"
                " and person_id is not null and list_ids = '{}'",
                (self.org_id,),
            )

    async def _remove_from_list(self, list_id: str, emails: list[str]) -> None:
        try:
            await self.client.remove_from_list(list_id, emails)
        except (EspValidationError, EspNotFound) as error:
            # Already off the list, or the contact or list is gone in the ESP: the goal
            # (not on the list) holds. Logged with the code only.
            logger.info(
                "esp removal already done", extra={"esp_code": error.code, "count": len(emails)}
            )

    async def upsert(
        self,
        list_id: str,
        members: list[Member],
        *,
        payload_changed: bool,
        count: str,
    ) -> None:
        for batch in _batches(members):
            async with self.tx() as conn:
                suppressed = await _open_suppressions(conn, self.settings, self.org_id, batch)
            allowed = [m for m in batch if m.email not in suppressed]
            self.counts["skipped_suppressed"] += len(batch) - len(allowed)
            if not allowed:
                continue
            await self.client.upsert_contacts(list_id, [m.contact() for m in allowed])
            async with self.tx() as conn:
                for member in allowed:
                    await self._store_link(conn, member, list_id, payload_changed)
            self.counts[count] += len(allowed)

    async def _store_link(
        self, conn: Connection, member: Member, list_id: str, payload_changed: bool
    ) -> None:
        await conn.execute(
            "insert into esp_contact_links (organization_id, person_id, email, email_hash,"
            " list_ids, last_payload_hash, last_synced_at)"
            " values (%(org)s, %(person)s, %(email)s, %(hash)s, array[%(list)s]::text[],"
            " %(payload)s, now())"
            " on conflict (organization_id, person_id) where person_id is not null do update"
            " set email = excluded.email, email_hash = excluded.email_hash,"
            " list_ids = case when %(list)s = any(esp_contact_links.list_ids)"
            "   then esp_contact_links.list_ids"
            "   else array_append(esp_contact_links.list_ids, %(list)s) end,"
            " last_payload_hash = case when %(changed)s then excluded.last_payload_hash"
            "   else esp_contact_links.last_payload_hash end,"
            " last_synced_at = now()",
            {
                "org": self.org_id,
                "person": member.person_id,
                "email": member.email,
                "hash": email_hash(self.settings, self.org_id, member.email),
                "list": list_id,
                "payload": member.payload_hash,
                "changed": payload_changed,
            },
        )

    async def run(self, connection: dict[str, Any]) -> None:
        audience_list = str(connection["audience_list_id"])
        await self.delete_erased()
        async with self.tx() as conn:
            audience = await _audience(conn, self.org_id)
            segments, self.problems = await _segments(conn, self.db, self.org_id, audience)
            links = await _links(conn, self.org_id)
        await self.ensure_segment_lists(segments)
        targets: dict[UUID, set[str]] = {pid: {audience_list} for pid in audience}
        for segment in segments:
            for pid in segment.members:
                targets[pid].add(str(segment.list_id))
        await self.remove(links, audience, targets)

        async with self.tx() as conn:
            by_person = {
                link["person_id"]: link
                for link in await _links(conn, self.org_id)
                if link["person_id"] is not None
            }
        changed = [
            member
            for pid, member in audience.items()
            if (link := by_person.get(pid)) is None
            or link["email"] != member.email
            or link["last_payload_hash"] != member.payload_hash
            or audience_list not in link["list_ids"]
        ]
        await self.upsert(audience_list, changed, payload_changed=True, count="upserted")
        async with self.tx() as conn:
            by_person = {
                link["person_id"]: link
                for link in await _links(conn, self.org_id)
                if link["person_id"] is not None
            }
        for segment in segments:
            list_id = str(segment.list_id)
            joining = [
                audience[pid]
                for pid in sorted(segment.members)
                if pid in by_person and list_id not in by_person[pid]["list_ids"]
            ]
            await self.upsert(list_id, joining, payload_changed=False, count="added_to_segments")
        self.counts["audience"] = len(audience)
        self.counts["segments"] = len(segments)


async def sync_org(
    db: Database,
    settings: Settings,
    keyring: Keyring,
    org_id: UUID,
    factory: EspFactory,
) -> dict[str, Any]:
    """One sync of the organization; the result also goes to `last_sync_result`."""
    async with db.transaction() as lock:
        cur = await lock.execute(
            "select pg_try_advisory_xact_lock(hashtextextended(%s, 0)) as got",
            (f"esp_sync:{org_id}",),
        )
        got = await cur.fetchone()
        if not (got and got["got"]):
            return {"skipped": "running"}
        started = clock.now()
        async with system_tx(db, org_id, source=SOURCE) as conn:  # type: ignore[arg-type]
            connection = await get_connection(conn, org_id)
        if not is_connected(connection):
            return {"skipped": "not_connected"}
        assert connection is not None  # noqa: S101 - is_connected
        run: _Run | None = None
        try:
            client = factory(connection["provider"], decrypt_key(keyring, connection))
            run = _Run(db, settings, org_id, client)
            try:
                await run.run(connection)
            finally:
                close = getattr(client, "aclose", None)
                if close is not None:
                    await close()
        except Exception as error:
            code = failure_code(error)
            await _record_failure(db, org_id, code, run)
            if code == "internal_error":
                raise
            return {"error": code}
        return await _record_success(db, org_id, run, started)


def _result(run: _Run | None, error: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = dict(run.counts) if run else {}
    if run and run.problems:
        result["problems"] = sorted(set(run.problems))
    if error:
        result["error"] = error
    return result


async def _record_success(
    db: Database, org_id: UUID, run: _Run, started: datetime
) -> dict[str, Any]:
    result = _result(run)
    async with system_tx(db, org_id, source=SOURCE) as conn:  # type: ignore[arg-type]
        cur = await conn.execute(
            "update esp_connections set status = 'active', last_error = null,"
            " consecutive_failures = 0, last_sync_at = now(), last_attempt_at = now(),"
            " last_sync_result = %s,"
            " sync_requested_at = case when sync_requested_at <= %s then null"
            "   else sync_requested_at end"
            " where organization_id = %s and status <> 'disconnected' and deleted_at is null"
            " returning id",
            (Jsonb(result), started, org_id),
        )
        row = await cur.fetchone()
        if row is None:
            # Disconnected while the run was going: what it wrote down goes too.
            await conn.execute(
                "delete from esp_contact_links where organization_id = %s", (org_id,)
            )
            return {"skipped": "disconnected"}
        if any(run.counts.get(k) for k in ("upserted", "added_to_segments", "removed", "deleted")):
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="esp.sync_completed",
                target=(ENTITY, row["id"]),
                metadata={k: v for k, v in result.items() if isinstance(v, int)},
            )
    return result


async def _record_failure(db: Database, org_id: UUID, code: str, run: _Run | None) -> None:
    logger.warning("esp sync failed", extra={"esp_code": code})
    async with system_tx(db, org_id, source=SOURCE) as conn:  # type: ignore[arg-type]
        cur = await conn.execute(
            "update esp_connections set status = 'error', last_error = %s,"
            " consecutive_failures = consecutive_failures + 1, last_attempt_at = now(),"
            " last_sync_result = %s"
            " where organization_id = %s and status <> 'disconnected' and deleted_at is null"
            " returning id",
            (code, Jsonb(_result(run, code)), org_id),
        )
        row = await cur.fetchone()
        if row is not None:
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="esp.sync_failed",
                target=(ENTITY, row["id"]),
                metadata={"code": code},
            )


async def due_orgs(db: Database) -> list[UUID]:
    """Organizations whose sync is due (ids only, from a definer function)."""
    async with db.transaction() as conn:
        cur = await conn.execute("select org_id from crm_esp_sync_due_orgs() as org_id")
        return [row["org_id"] for row in await cur.fetchall()]
