"""The offert status actions and "Ny version" (#121).

    row, deal_moved = await change_status(conn, ctx, quote_id, StatusChange(...))
    new_row = await new_version(conn, ctx, quote_id, expected_updated_at)

Every action names the version it read (`expected_updated_at`): a stale one is 409
`stale_write` and changes nothing, so of two members who press "Markera som accepterad" at
the same time the second gets the 409. An action the status does not allow
(crm.kunder.quote_status) is 409 `illegal_transition`.

- **send** ("Markera som skickad"): 409 `deal_lost` on a lost deal (reopen it first).
  Sets `sent_at` and moves the deal forward through `sync_deal_stage_from_quote` (R7).
  It sends nothing: it records that the member sent the quote themselves (R1). From
  `expired` it needs a new `valid_until` after today.
- **accept** ("Markera som accepterad"): sets `decided_at`. The UI asks "Vill du flytta
  affären till Vunnen?" first; only with `move_deal_to_won` is the open deal moved to its
  pipeline's first won stage, through the deal service with the history source `quote`.
  Nothing is closed automatically.
- **reject** ("Markera som avböjd"): needs an "Orsak" (`decision_reason`); sets `decided_at`.
- **withdraw** ("Återkalla").
- **new_version** ("Ny version"): a copy as a new draft with a new number and
  `supersedes_quote_id`, so the old quote shows "Ersatt av" and the new one "Ersätter".

The history trigger records each change with the member (R4): the quote's Historik and the
Affär timeline show old -> new. The audit log gets `quote.status_changed` and
`quote.new_version`. The expiry reminder follows the status (crm.kunder.quote_reminders).
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.errors import ApiError
from crm.entities.ownership import can_own_records
from crm.kunder import deals as deal_service
from crm.kunder import quotes
from crm.kunder.quote_status import can_create_new_version, target_status
from crm.tenant.context import OrgContext
from crm.tenant.scoped import StaleWriteError, update_scoped
from crm.tenant.tx import Connection

REASON_LIMIT = 2000
# Copied into a new version as they are; the tier, package, contact and owner are checked.
_COPIED = (
    "title",
    "amount_minor",
    "currency",
    "billing_period",
    "value_description",
    "invoice_volume_per_month",
    "binding_months",
    "notes",
)


@dataclass(frozen=True)
class StatusChange:
    action: str
    expected_updated_at: datetime
    valid_until: date | None = None
    reason: str | None = None
    move_deal_to_won: bool = False


def _illegal(status: str, action: str) -> ApiError:
    return ApiError(409, "illegal_transition", details={"status": status, "action": action})


async def _locked(
    conn: Connection, ctx: OrgContext, quote_id: UUID, expected_updated_at: datetime
) -> dict[str, Any]:
    current = await quotes.live_quote(conn, ctx, quote_id, lock=True)
    if current["updated_at"] != expected_updated_at:
        raise StaleWriteError
    return current


def _values_for(change: StatusChange, current: dict[str, Any], today: date) -> dict[str, Any]:
    """The columns the action sets, after checking its own inputs."""
    now = clock.now()
    if change.action == "send":
        values: dict[str, Any] = {"status": "sent", "sent_at": now}
        if current["status"] == "expired":
            # Re-sent only with a new, future "Giltig till".
            if change.valid_until is None:
                raise quotes.invalid("valid_until", "required")
            if change.valid_until <= today:
                raise quotes.invalid("valid_until", "not_in_future")
        elif change.valid_until is not None and change.valid_until < today:
            raise quotes.invalid("valid_until", "in_the_past")
        if change.valid_until is not None:
            values["valid_until"] = change.valid_until
        elif current["valid_until"] is not None and current["valid_until"] < today:
            # Sent with a date that has passed it would expire tonight.
            raise quotes.invalid("valid_until", "in_the_past")
        return values
    if change.action == "accept":
        return {"status": "accepted", "decided_at": now}
    if change.action == "reject":
        reason = (change.reason or "").strip()
        if not reason:
            raise quotes.invalid("reason", "required")
        if len(reason) > REASON_LIMIT:
            raise quotes.invalid("reason", "too_long")
        return {"status": "rejected", "decided_at": now, "decision_reason": reason}
    if change.action == "withdraw":
        return {"status": "withdrawn"}
    raise _illegal(current["status"], change.action)  # pragma: no cover - checked before


async def _move_deal_to_won(
    conn: Connection, ctx: OrgContext, deal_id: UUID
) -> dict[str, Any] | None:
    """The open deal to the first won stage of its own pipeline, as the quote's doing
    (history source `quote`). None when the deal is closed, in the Papperskorg or its
    pipeline has no won stage."""
    try:
        deal = await deal_service.live_deal(conn, ctx, deal_id, lock=True)
    except ApiError:
        return None
    if deal["_category"] != "open":
        return None
    cur = await conn.execute(
        "select id from pipeline_stages where organization_id = %s and pipeline_id = %s"
        " and category = 'won' and deleted_at is null order by position, id limit 1",
        (ctx.org.id, deal["pipeline_id"]),
    )
    stage = await cur.fetchone()
    if stage is None:
        return None
    async with quotes.quote_source(conn):
        return await deal_service.move_deal_to_stage(
            conn, ctx, deal_id, stage["id"], expected_updated_at=deal["updated_at"]
        )


async def change_status(
    conn: Connection, ctx: OrgContext, quote_id: UUID, change: StatusChange
) -> tuple[dict[str, Any], bool]:
    """Apply a member's status action; returns the quote and whether the deal moved."""
    current = await _locked(conn, ctx, quote_id, change.expected_updated_at)
    target = target_status(current["status"], change.action)
    if target is None or change.action == "expire":
        # `expire` is the daily job's (crm.kunder.quote_reminders).
        raise _illegal(current["status"], change.action)
    if change.action != "accept" and change.move_deal_to_won:
        raise quotes.invalid("move_deal_to_won", "only_on_accept")
    if target == "sent":
        # Not on a lost deal: reopen it first (409 `deal_lost`).
        await quotes.assert_deal_not_lost(conn, ctx, current["deal_id"])
    values = _values_for(change, current, clock.today())
    row = await update_scoped(
        conn, ctx, quotes.TABLE, quote_id, values, expected_updated_at=change.expected_updated_at
    )
    if row is None:  # pragma: no cover - locked above
        raise ApiError(404, "not_found")
    row = dict(row)
    deal_moved = False
    if target == "sent":
        deal_moved = await quotes.sync_deal_stage_from_quote(conn, ctx, row) is not None
    elif target == "accepted" and change.move_deal_to_won:
        deal_moved = await _move_deal_to_won(conn, ctx, row["deal_id"]) is not None
    await quotes.sync_reminder(conn, ctx, quote_id)
    await log_audit(
        conn,
        ctx,
        "quote.status_changed",
        target=(quotes.ENTITY, quote_id),
        metadata={
            "action": change.action,
            "from": current["status"],
            "to": target,
            "deal_moved": deal_moved,
        },
    )
    return row, deal_moved


async def new_version(
    conn: Connection, ctx: OrgContext, quote_id: UUID, expected_updated_at: datetime
) -> dict[str, Any]:
    """ "Ny version": the quote copied into a new draft on the same deal, with a new number
    and `supersedes_quote_id`. Its "Giltig till" starts again from today (the
    organization's validity days). A tier or package that is no longer active is kept, a
    Kontaktperson in the Papperskorg is left out and an Ansvarig who can no longer own
    records becomes the caller."""
    current = await _locked(conn, ctx, quote_id, expected_updated_at)
    cur = await conn.execute(
        "select 1 from quotes where organization_id = %s and supersedes_quote_id = %s"
        " and deleted_at is null",
        (ctx.org.id, quote_id),
    )
    superseded = await cur.fetchone() is not None
    if not can_create_new_version(current["status"], superseded=superseded):
        raise ApiError(
            409,
            "illegal_transition",
            details={"status": current["status"], "action": "new_version"},
        )
    contact = current["contact_person_id"]
    if contact is not None:
        cur = await conn.execute(
            "select 1 from people where organization_id = %s and id = %s and deleted_at is null",
            (ctx.org.id, contact),
        )
        if await cur.fetchone() is None:
            contact = None
    owner = current["owner_user_id"]
    if owner is None or not await can_own_records(conn, ctx, owner):
        owner = ctx.user.id
    values = {
        "deal_id": current["deal_id"],
        "supersedes_quote_id": quote_id,
        **{column: current[column] for column in _COPIED},
    }
    values["currency"] = str(values["currency"]).strip()
    created = await quotes.create_quote(
        conn,
        ctx,
        values,
        trusted={
            "tier_id": current["tier_id"],
            "sponsorship_package_id": current["sponsorship_package_id"],
            "contact_person_id": contact,
            "owner_user_id": owner,
        },
    )
    await log_audit(
        conn,
        ctx,
        "quote.new_version",
        target=(quotes.ENTITY, quote_id),
        metadata={"new_quote_id": str(created["id"]), "status": current["status"]},
    )
    return created
