"""A contact's newsletter status for lists, filters and the record page (#139).

    await summaries(conn, settings, org_id, person_ids)  # {person_id: Summary}
    await status_sql(conn, settings, org_id)              # the filter's SQL over `t`

Two granularities of the same rule:

- `Summary.state` is what the chip says: `subscribed`, `pending`, `existing_customer`,
  `none`, or, under an open suppression of any of the contact's addresses,
  `unsubscribed` (unsubscribed, manual opt-out), `bounced`, `complaint` or `blocked`
  (an admin block, an erasure). `since` is the date the chip shows.
- `Summary.status` (the `newsletter_status` column and its filter) folds the four
  suppressed states into `suppressed`: `subscribed`, `existing_customer`, `pending`,
  `suppressed`, `none`.

Order: an open suppression wins, then a confirmed double opt-in, a confirmed
existing-customer basis, a pending double opt-in. A withdrawn or expired consent alone
is `none`.

Suppressions hold only keyed hashes (#138), and many have no consent row to join through
(an opt-out of someone who never subscribed, an admin block), so the database cannot tell
which contacts they hit. The hashes of the contacts' addresses are computed here, with the
organization's key, and the matches are passed to SQL as contact ids. For the filter that
is every live address of the organization: run only when a list filters on the field.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Literal
from uuid import UUID

from psycopg import sql

from crm.core.config import Settings
from crm.gdpr.email_hash import email_hasher
from crm.newsletter.terms import CHANNEL
from crm.tenant.tx import Connection

State = Literal[
    "subscribed",
    "pending",
    "existing_customer",
    "none",
    "unsubscribed",
    "bounced",
    "complaint",
    "blocked",
]
Status = Literal["subscribed", "existing_customer", "pending", "suppressed", "none"]

STATUSES: Final[tuple[Status, ...]] = (
    "subscribed",
    "existing_customer",
    "pending",
    "suppressed",
    "none",
)
SUPPRESSED_STATES: Final[dict[str, State]] = {
    "unsubscribed": "unsubscribed",
    "manual_opt_out": "unsubscribed",
    "hard_bounce": "bounced",
    "complaint": "complaint",
    "admin_block": "blocked",
    "erased": "blocked",
}


@dataclass(frozen=True)
class Summary:
    state: State
    since: date | None

    @property
    def status(self) -> Status:
        if self.state in SUPPRESSED_STATES.values():
            return "suppressed"
        return self.state  # type: ignore[return-value] - the other states are statuses

    def as_json(self) -> dict[str, str | None]:
        return {
            "state": self.state,
            "status": self.status,
            "since": self.since.isoformat() if self.since else None,
        }


NONE: Final = Summary("none", None)


def _day(value: datetime | date | None) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    return value


async def _open_suppressions(conn: Connection, org_id: UUID) -> dict[str, tuple[str, datetime]]:
    """Every open suppression of the organization: hash → (reason, created_at), the newest
    per hash. Short in practice: the people who said no."""
    cur = await conn.execute(
        "select email_hash, reason, created_at from marketing_suppressions"
        " where organization_id = %s and lifted_at is null order by created_at, id",
        (org_id,),
    )
    return {row["email_hash"]: (row["reason"], row["created_at"]) for row in await cur.fetchall()}


async def _suppressions_by_person(
    conn: Connection,
    settings: Settings,
    org_id: UUID,
    person_ids: Sequence[UUID] | None,
) -> dict[UUID, tuple[str, datetime]]:
    """The newest open suppression that hits each contact (of `person_ids`, or of every
    live contact when None) through any of their live addresses. Raises
    SuppressionKeyMissing on a server without GDPR_SUPPRESSION_KEY."""
    open_ = await _open_suppressions(conn, org_id)
    if not open_ or person_ids == []:
        return {}
    hash_one = email_hasher(settings, org_id)
    if person_ids is None:
        cur = await conn.execute(
            "select e.person_id, e.email from person_emails e"
            " join people p on p.organization_id = e.organization_id and p.id = e.person_id"
            " where e.organization_id = %s and e.deleted_at is null and p.deleted_at is null",
            (org_id,),
        )
    else:
        cur = await conn.execute(
            "select person_id, email from person_emails where organization_id = %s"
            " and person_id = any(%s) and deleted_at is null",
            (org_id, list(person_ids)),
        )
    found: dict[UUID, tuple[str, datetime]] = {}
    for row in await cur.fetchall():
        value = hash_one(row["email"])
        hit = open_.get(value) if value else None
        if hit is None:
            continue
        current = found.get(row["person_id"])
        if current is None or hit[1] > current[1]:
            found[row["person_id"]] = hit
    return found


async def summaries(
    conn: Connection, settings: Settings, org_id: UUID, person_ids: Iterable[UUID]
) -> dict[UUID, Summary]:
    """The status of each contact, in three queries. Raises SuppressionKeyMissing on a
    server without GDPR_SUPPRESSION_KEY."""
    ids = list(dict.fromkeys(person_ids))
    if not ids:
        return {}
    suppressed = await _suppressions_by_person(conn, settings, org_id, ids)
    cur = await conn.execute(
        "select person_id, basis, status, requested_at, confirmed_at, customer_since"
        " from marketing_consents where organization_id = %s and person_id = any(%s)"
        " and channel = %s and status in ('pending', 'confirmed')"
        " order by requested_at desc, id desc",
        (org_id, ids, CHANNEL),
    )
    consents: dict[UUID, list[dict[str, object]]] = {}
    for row in await cur.fetchall():
        consents.setdefault(row["person_id"], []).append(dict(row))
    out: dict[UUID, Summary] = {}
    for person_id in ids:
        hit = suppressed.get(person_id)
        if hit is not None:
            out[person_id] = Summary(SUPPRESSED_STATES.get(hit[0], "blocked"), _day(hit[1]))
            continue
        out[person_id] = _from_consents(consents.get(person_id, []))
    return out


def _from_consents(rows: list[dict[str, object]]) -> Summary:
    def first(basis: str, status: str) -> dict[str, object] | None:
        return next((r for r in rows if r["basis"] == basis and r["status"] == status), None)

    if (row := first("double_opt_in", "confirmed")) is not None:
        return Summary("subscribed", _day(row["confirmed_at"]))  # type: ignore[arg-type]
    if (row := first("existing_customer", "confirmed")) is not None:
        return Summary("existing_customer", _day(row["customer_since"]))  # type: ignore[arg-type]
    if (row := first("double_opt_in", "pending")) is not None:
        return Summary("pending", _day(row["requested_at"]))  # type: ignore[arg-type]
    return NONE


_CONSENT = (
    "exists (select 1 from marketing_consents mc where mc.organization_id = t.organization_id"
    " and mc.person_id = t.id and mc.channel = {channel} and mc.basis = {basis}"
    " and mc.status = {status})"
)


def _consent(basis: str, status: str) -> sql.Composed:
    return sql.SQL(_CONSENT).format(  # type: ignore[arg-type] - a constant, not input
        channel=sql.Literal(CHANNEL), basis=sql.Literal(basis), status=sql.Literal(status)
    )


def status_expr(suppressed_ids: Sequence[UUID]) -> sql.Composed:
    """Trusted SQL over the list query's row `t`: its `Summary.status`, given the contacts
    an open suppression hits (from `suppressed_people`). Values are literals."""
    return sql.SQL(
        "(case when t.id = any({ids}::uuid[]) then 'suppressed'"
        " when {subscribed} then 'subscribed'"
        " when {customer} then 'existing_customer'"
        " when {pending} then 'pending'"
        " else 'none' end)"
    ).format(
        ids=sql.Literal([str(i) for i in suppressed_ids]),
        subscribed=_consent("double_opt_in", "confirmed"),
        customer=_consent("existing_customer", "confirmed"),
        pending=_consent("double_opt_in", "pending"),
    )


async def suppressed_among(
    conn: Connection, settings: Settings, org_id: UUID, person_ids: Iterable[UUID]
) -> set[UUID]:
    """The contacts of `person_ids` that an open suppression hits ("Spärrad för utskick"
    on a deal card)."""
    ids = list(dict.fromkeys(person_ids))
    return set(await _suppressions_by_person(conn, settings, org_id, ids)) if ids else set()


async def suppressed_people(conn: Connection, settings: Settings, org_id: UUID) -> list[UUID]:
    """Every live contact of the organization that an open suppression hits."""
    return list(await _suppressions_by_person(conn, settings, org_id, None))


async def status_sql(conn: Connection, settings: Settings, org_id: UUID) -> sql.Composed:
    """`status_expr` for the organization, resolved now."""
    return status_expr(await suppressed_people(conn, settings, org_id))
