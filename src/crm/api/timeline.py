"""`GET /api/o/{org_slug}/timeline/{entity_type}/{entity_id}`: a record's Historik (#22).

Newest first, `limit` items per page (default 50), `cursor` from the previous page's
`next_cursor`. Actor and user-field names are resolved here; the API returns no Swedish
text (R5): a system actor or a user who no longer exists comes back as type/flags, and
the frontend shows "System" / "Tidigare medlem".
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Query

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.timeline.service import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    InvalidCursor,
    decode_cursor,
    entity_exists,
    load_timeline,
    resolve_records,
    resolve_users,
)
from crm.timeline.sources import TimelineItem

router = org_router(tags=["timeline"])


def timeline_isolation(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): organization B's own record; called from A it must give 404."""
    return {"path": {"entity_type": "organization", "entity_id": str(f.b.org_id)}}


def _user_ids(entity: EntityType, items: list[TimelineItem]) -> set[UUID]:
    ids: set[UUID] = set()
    for item in items:
        if item.actor_user_id:
            ids.add(item.actor_user_id)
        for change in item.payload.get("changes", ()) if item.kind == "history" else ():
            spec = entity.field_spec(change["field"])
            if spec is None or spec.type != "user":
                continue
            for value in (change["old"], change["new"]):
                try:
                    ids.add(UUID(str(value)))
                except ValueError:
                    continue
    return ids


def _relation_ids(entity: EntityType, items: list[TimelineItem]) -> dict[str, set[UUID]]:
    """Ids in relation fields' old and new values, by target entity type."""
    ids: dict[str, set[UUID]] = {}
    for item in items:
        for change in item.payload.get("changes", ()) if item.kind == "history" else ():
            spec = entity.field_spec(change["field"])
            if spec is None or spec.type != "relation" or spec.relation_to is None:
                continue
            for value in (change["old"], change["new"]):
                try:
                    ids.setdefault(spec.relation_to, set()).add(UUID(str(value)))
                except ValueError:
                    continue
    return ids


INBOUND_SOURCE = "inbound_form:"


def _endpoint_ids(items: list[TimelineItem]) -> set[UUID]:
    """Website form endpoints (#123) that wrote these items: their source names them."""
    ids: set[UUID] = set()
    for item in items:
        if item.actor_type == "integration" and item.source.startswith(INBOUND_SOURCE):
            try:
                ids.add(UUID(item.source.removeprefix(INBOUND_SOURCE)))
            except ValueError:
                continue
    return ids


async def _endpoint_names(conn: Any, org_id: UUID, ids: set[UUID]) -> dict[str, str]:
    """`{source: endpoint name}`; a deleted endpoint keeps its name in the history."""
    if not ids:
        return {}
    cur = await conn.execute(
        "select id, name from inbound_endpoints where organization_id = %s and id = any(%s)",
        (org_id, list(ids)),
    )
    return {f"{INBOUND_SOURCE}{row['id']}": row["name"] for row in await cur.fetchall()}


def _api_key_name(item: TimelineItem) -> str | None:
    """A public API write (#136): the key's name, for "API: <name>"."""
    if item.actor_type != "integration" or not isinstance(item.payload, dict):
        return None
    detail = item.payload.get("source_detail") or {}
    name = detail.get("api_key_name") if isinstance(detail, dict) else None
    return str(name) if name else None


def _integration(item: TimelineItem) -> str | None:
    """Which integration wrote the item: a website form (#123) or the public API (#136)."""
    if item.actor_type != "integration":
        return None
    return "inbound_form" if item.source.startswith(INBOUND_SOURCE) else "api"


def _actor(
    item: TimelineItem, users: dict[UUID, dict[str, Any]], integrations: dict[str, str]
) -> dict[str, Any]:
    user = users.get(item.actor_user_id) if item.actor_user_id else None
    return {
        "type": item.actor_type,
        "user_id": str(item.actor_user_id) if item.actor_user_id else None,
        # An integration's own name: a website form's (#123, "Webbformulär: <name>") or an
        # API key's (#136, "API: <name>"); `integration` says which.
        "name": user["name"] if user else integrations.get(item.source) or _api_key_name(item),
        "integration": _integration(item),
        "inactive": bool(user and user["inactive"]),
        "unknown": bool(item.actor_type == "user" and (user is None or user["unknown"])),
    }


@org_endpoint(
    router,
    "GET",
    "/timeline/{entity_type}/{entity_id}",
    permission="records.read",
    kind="read",
    isolation=timeline_isolation,
)
async def timeline(
    ctx: OrgContextDep,
    entity_type: str,
    entity_id: UUID,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    # Comma-separated item kinds, e.g. "history,note" (filter chips, #40); empty: all.
    kinds: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    if entity_type not in REGISTRY:
        raise ApiError(404, "not_found")
    entity = REGISTRY.get(entity_type)
    try:
        before = decode_cursor(cursor) if cursor else None
    except InvalidCursor:
        raise ApiError(400, "invalid_cursor") from None

    async with org_tx(ctx) as conn:
        if not await entity_exists(conn, entity, ctx.org.id, entity_id, ctx.user.id):
            raise ApiError(404, "not_found")
        wanted = frozenset(k for k in (kinds or "").split(",") if k) or None
        page = await load_timeline(
            conn,
            entity,
            ctx.org.id,
            entity_id,
            before=before,
            limit=limit,
            kinds=wanted,
            viewer_user_id=ctx.user.id,
        )
        users = await resolve_users(conn, ctx.org.id, _user_ids(entity, page.items))
        records = await resolve_records(conn, ctx.org.id, _relation_ids(entity, page.items))
        integrations = await _endpoint_names(conn, ctx.org.id, _endpoint_ids(page.items))

    return {
        "items": [
            {
                "kind": item.kind,
                "id": str(item.id),
                "occurred_at": item.occurred_at.isoformat(),
                "actor": _actor(item, users, integrations),
                "source": item.source,
                "payload": item.payload,
            }
            for item in page.items
        ],
        "next_cursor": page.next_cursor,
        "users": {str(user_id): user for user_id, user in users.items()},
        # Names of records referenced by relation fields (#36), by id.
        "records": {str(record_id): record for record_id, record in records.items()},
    }
