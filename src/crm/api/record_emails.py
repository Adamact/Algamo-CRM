"""A record's emails (#80), read through the viewer-scoped layer
(crm.mail.repo.email_viewer): every member sees only what each mailbox owner shares.

GET /api/o/{org_slug}/records/{entity_type}/{entity_id}/emails?filter=&cursor=
    The E-post tab of a Kontaktperson, Företag or Affär: messages and prepared drafts,
    newest first, 50 per page. `filter` is all | sent | received | drafts.
GET /api/o/{org_slug}/emails/{message_id}
    One message with its body (plain text), for **Visa hela meddelandet**.

Another organization's record or message is 404. The API returns no Swedish text (R5).
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Query

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY
from crm.mail import timeline as _timeline  # noqa: F401 - registers the timeline source
from crm.mail.repo.email_viewer import FILTERS, RECORD_TYPES, get_for_viewer, list_for_viewer
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.timeline.service import (
    DEFAULT_LIMIT,
    InvalidCursor,
    decode_cursor,
    encode_cursor,
    entity_exists,
    resolve_users,
)

router = org_router(tags=["email"])


def record_isolation(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): organization B's contact; called from A it must give 404."""
    return {"path": {"entity_type": "person", "entity_id": str(f.b.person.id)}}


def message_isolation(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): organization B's stored message."""
    return {"path": {"message_id": str(f.b.email_message.id)}}


def _user_ids(items: list[dict[str, Any]]) -> set[UUID]:
    ids: set[UUID] = set()
    for item in items:
        for key in ("user_id", "shared_by_user_id"):
            if item.get(key):
                ids.add(UUID(item[key]))
        people = [item.get("from")] if isinstance(item.get("from"), dict) else []
        people += [p for p in item.get("to", []) + item.get("cc", []) if isinstance(p, dict)]
        for person in people:
            if person and person.get("member_user_id"):
                ids.add(UUID(person["member_user_id"]))
    return ids


def _plain(item: dict[str, Any]) -> dict[str, Any]:
    return {**item, "at": item["at"].isoformat()} if "at" in item else item


@org_endpoint(
    router,
    "GET",
    "/records/{entity_type}/{entity_id}/emails",
    permission="records.read",
    kind="read",
    isolation=record_isolation,
)
async def record_emails(
    ctx: OrgContextDep,
    entity_type: str,
    entity_id: UUID,
    filter: Annotated[str, Query(max_length=20)] = "all",
    cursor: str | None = None,
) -> dict[str, Any]:
    if entity_type not in RECORD_TYPES:
        raise ApiError(404, "not_found")
    if filter not in FILTERS:
        raise ApiError(422, "invalid_field", details={"field": "filter"})
    try:
        before = decode_cursor(cursor) if cursor else None
    except InvalidCursor:
        raise ApiError(400, "invalid_cursor") from None
    async with org_tx(ctx) as conn:
        entity = REGISTRY.get(entity_type)
        if not await entity_exists(conn, entity, ctx.org.id, entity_id, ctx.user.id):
            raise ApiError(404, "not_found")
        items = await list_for_viewer(
            conn,
            ctx.org.id,
            ctx.user.id,
            entity_type=entity_type,  # type: ignore[arg-type]
            entity_id=entity_id,
            email_filter=filter,  # type: ignore[arg-type]
            before=before,
            limit=DEFAULT_LIMIT + 1,
        )
        page = items[:DEFAULT_LIMIT]
        users = await resolve_users(conn, ctx.org.id, _user_ids(page))
        cur = await conn.execute(
            "select 1 from mail_account_org_links where organization_id = %s and user_id = %s"
            " and deleted_at is null",
            (ctx.org.id, ctx.user.id),
        )
        mailbox_linked = await cur.fetchone() is not None
    more = len(items) > DEFAULT_LIMIT
    return {
        "items": [_plain(item) for item in page],
        "next_cursor": encode_cursor((page[-1]["at"], UUID(page[-1]["id"]))) if more else None,
        "users": {str(user_id): user for user_id, user in users.items()},
        # The empty state: "Skriv e-post" with a linked mailbox, else "Anslut Outlook".
        "mailbox_linked": mailbox_linked,
    }


@org_endpoint(
    router,
    "GET",
    "/emails/{message_id}",
    permission="records.read",
    kind="read",
    isolation=message_isolation,
)
async def email_message(ctx: OrgContextDep, message_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        message = await get_for_viewer(conn, ctx.org.id, ctx.user.id, message_id)
        if message is None:
            raise ApiError(404, "not_found")
        users = await resolve_users(conn, ctx.org.id, _user_ids([message]))
    return {
        "message": _plain(message),
        "users": {str(user_id): user for user_id, user in users.items()},
    }
