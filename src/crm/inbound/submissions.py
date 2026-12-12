"""The delivery log of an inbound form endpoint (#123): "Senaste inskick".

`received` → the job makes it `created` (new deal), `updated` (a note on the person's open
deal), `duplicate` (the same e-mail and message from this endpoint within
`DUPLICATE_WINDOW`: nothing new), `rejected` (e.g. the address is suppressed after a GDPR
erasure) or `failed` (an error; "Försök igen" re-enqueues it). The same `submission_id` twice
is one row: the second request gets the first row's id.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.core.errors import ApiError
from crm.inbound.payload import InboundPayload
from crm.tenant.tx import Connection

STATUSES = ("received", "created", "updated", "duplicate", "rejected", "failed")
RECENT_LIMIT = 50
DUPLICATE_WINDOW = timedelta(hours=24)
# A submission still `received` this long after it arrived was never processed (its job
# could not be enqueued): "Försök igen" is offered for it too.
STUCK_AFTER = timedelta(minutes=10)
JOB = "process_inbound_submission"


async def receive(
    conn: Connection, org_id: UUID, endpoint_id: UUID, payload: InboundPayload
) -> tuple[UUID, bool]:
    """`(id, new)`: the stored row, or the existing one for a repeated submission id."""
    cur = await conn.execute(
        "insert into inbound_submissions"
        " (organization_id, endpoint_id, external_submission_id, payload)"
        " values (%s, %s, %s, %s)"
        " on conflict (endpoint_id, external_submission_id) do nothing returning id",
        (org_id, endpoint_id, payload.submission_id, Jsonb(payload.model_dump(mode="json"))),
    )
    row = await cur.fetchone()
    if row is not None:
        return row["id"], True
    cur = await conn.execute(
        "select id from inbound_submissions where organization_id = %s and endpoint_id = %s"
        " and external_submission_id = %s",
        (org_id, endpoint_id, payload.submission_id),
    )
    existing = await cur.fetchone()
    assert existing is not None  # noqa: S101 - the insert conflicted with it
    return existing["id"], False


async def recent(conn: Connection, org_id: UUID, endpoint_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select s.id, s.received_at, s.processed_at, s.status, s.error,"
        " s.created_company_id, s.created_person_id, s.created_deal_id,"
        " s.payload is not null as has_payload, s.received_at < now() - %s as stuck,"
        " c.name as company_name, d.name as deal_name,"
        " nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), '') as person_name"
        " from inbound_submissions s"
        " left join companies c on c.organization_id = s.organization_id"
        "  and c.id = s.created_company_id and c.deleted_at is null"
        " left join people p on p.organization_id = s.organization_id"
        "  and p.id = s.created_person_id and p.deleted_at is null"
        " left join deals d on d.organization_id = s.organization_id"
        "  and d.id = s.created_deal_id and d.deleted_at is null"
        " where s.organization_id = %s and s.endpoint_id = %s"
        " order by s.received_at desc, s.id desc limit %s",
        (STUCK_AFTER, org_id, endpoint_id, RECENT_LIMIT),
    )
    return [_present(dict(row)) for row in await cur.fetchall()]


# Held because the contact is in the Papperskorg: a member restores it, then retries.
HELD_FOR_REVIEW = frozenset({"contact_deleted", "company_deleted"})


def retryable(status: str, *, stuck: bool, error: str | None = None) -> bool:
    return (
        status == "failed"
        or (status == "received" and stuck)
        or (status == "rejected" and error in HELD_FOR_REVIEW)
    )


def _link(row: dict[str, Any], key: str, name_key: str) -> dict[str, Any] | None:
    # A record that was deleted since is not linked (its name is not shown either).
    if row[key] is None or row[name_key] is None:
        return None
    return {"id": str(row[key]), "name": row[name_key]}


def _present(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "received_at": row["received_at"].isoformat(),
        "processed_at": row["processed_at"].isoformat() if row["processed_at"] else None,
        "status": row["status"],
        "error": row["error"],
        "can_retry": row["has_payload"]
        and retryable(row["status"], stuck=row["stuck"], error=row["error"]),
        "company": _link(row, "created_company_id", "company_name"),
        "person": _link(row, "created_person_id", "person_name"),
        "deal": _link(row, "created_deal_id", "deal_name"),
    }


async def mark_for_retry(
    conn: Connection, org_id: UUID, endpoint_id: UUID, submission_id: UUID
) -> None:
    """ "Försök igen": a failed or stuck submission goes back to `received` (409 otherwise)."""
    cur = await conn.execute(
        "select status, error, payload, received_at < now() - %s as stuck"
        " from inbound_submissions where organization_id = %s"
        " and endpoint_id = %s and id = %s for update",
        (STUCK_AFTER, org_id, endpoint_id, submission_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    if not retryable(row["status"], stuck=row["stuck"], error=row["error"]):
        raise ApiError(409, "submission_not_failed")
    if row["payload"] is None:
        raise ApiError(409, "submission_purged")
    await conn.execute(
        "update inbound_submissions set status = 'received', error = null, processed_at = null"
        " where organization_id = %s and id = %s",
        (org_id, submission_id),
    )
