"""Generic soft delete and restore for any soft-deletable entity type (#21), and bulk
actions on the record tables (#44):

    POST /api/o/{org_slug}/records/{entity_type}/delete   {"ids": [...]}
    POST /api/o/{org_slug}/records/{entity_type}/restore  {"ids": [...], "restore_parents": null}
    POST /api/o/{org_slug}/records/{entity_type}/bulk     {"selection": {"ids"} |
                                                            {"filter_snapshot"},
                                                            "action", "params"}

Entity pages may call `crm.entities.soft_delete` from their own endpoints instead.
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from crm.auth.permissions import can, forbidden
from crm.core.errors import ApiError
from crm.entities import soft_delete as service
from crm.records import bulk
from crm.records.filters import Filter
from crm.records.query import matching_ids
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["records"])

MAX_IDS = 500


def _generic_type(entity_type: str) -> str:
    """Only types marked `generic_trash` may be deleted here (security review 2026-12-06,
    finding 6): the others have admin-only rules or bookkeeping in their own routes."""
    if not service.soft_deletable(entity_type).generic_trash:
        raise ApiError(404, "not_found")
    return entity_type


class IdsBody(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=MAX_IDS)


class RestoreBody(IdsBody):
    # None: ask when a parent is in the Papperskorg (409 needs_parent_restore);
    # true: restore the parents too; false: restore only these records.
    restore_parents: bool | None = None


def other_org_record(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names a record that belongs to organization B.

    `f.b.trash_record` is a soft-deletable record in B with `entity_type` and `id` (a
    builder in tests/isolation/fixtures.py; until the first entity epic registers a
    soft-deletable type, the suite registers a fixture table for it).
    """
    return {
        "path": {"entity_type": f.b.trash_record.entity_type},
        "json": {"ids": [str(f.b.trash_record.id)]},
        # Bulk delete/restore of a foreign id is a 2xx no-op (nothing in B changes), not
        # a 404: the suite then checks that B is unchanged.
        "expect": "no_effect",
    }


@org_endpoint(
    router,
    "POST",
    "/records/{entity_type}/delete",
    permission="records.delete",
    kind="write",
    isolation=other_org_record,
)
async def delete_records(ctx: OrgContextDep, entity_type: str, body: IdsBody) -> dict[str, int]:
    async with org_tx(ctx) as conn:
        deleted = await service.soft_delete(conn, ctx, _generic_type(entity_type), body.ids)
    return {"deleted": deleted}


@org_endpoint(
    router,
    "POST",
    "/records/{entity_type}/restore",
    permission="records.restore_own",
    kind="write",
    isolation=other_org_record,
)
async def restore_records(
    ctx: OrgContextDep, entity_type: str, body: RestoreBody
) -> dict[str, Any]:
    # Admins restore configuration from the Papperskorg too; members only records.
    entity = service.soft_deletable(entity_type)  # unknown types stay 404
    if not entity.generic_trash and not can(ctx, "org.settings.update"):
        raise forbidden()
    async with org_tx(ctx) as conn:
        result = await service.restore(
            conn, ctx, entity_type, body.ids, restore_parents=body.restore_parents
        )
    # One record that could not be restored is an error the UI shows as such; a bulk
    # restore reports per row.
    if len(body.ids) == 1 and result.failed:
        failure = next(iter(result.failed.values()))
        status = 403 if failure["code"] == "forbidden" else 409
        raise ApiError(
            status, failure["code"], details={k: v for k, v in failure.items() if k != "code"}
        )
    return {
        "restored": [str(i) for i in result.restored],
        "failed": [{"id": str(i), **failure} for i, failure in result.failed.items()],
    }


class FilterSnapshot(BaseModel):
    """The record table's search and filters (#38) when the bulk action was chosen."""

    search: str | None = Field(default=None, max_length=200)
    filters: list[Filter] = Field(default_factory=list, max_length=20)


class Selection(BaseModel):
    # More than 2 000 ids is refused with 400 `bulk_too_many` (not a validation error).
    ids: list[UUID] | None = Field(default=None, max_length=10_000)
    filter_snapshot: FilterSnapshot | None = None

    @model_validator(mode="after")
    def _one(self) -> "Selection":
        if (self.ids is None) == (self.filter_snapshot is None):
            raise ValueError("send ids or filter_snapshot")
        return self


class BulkBody(BaseModel):
    selection: Selection | None = None
    action: str = Field(max_length=40)
    params: dict[str, Any] = Field(default_factory=dict)


def other_org_bulk(f: Any) -> dict[str, Any]:
    """A's caller names B's company: the whole batch fails (404), nothing in B changes."""
    return {
        "path": {"entity_type": "company"},
        "json": {
            "selection": {"ids": [str(f.b.company.id)]},
            "action": "set_owner",
            "params": {"user_id": None},
        },
    }


@org_endpoint(
    router,
    "POST",
    "/records/{entity_type}/bulk",
    permission="records.write",
    kind="write",
    isolation=other_org_bulk,
)
async def bulk_records(ctx: OrgContextDep, entity_type: str, body: BulkBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if body.action == "restore_values":
            ids: list[UUID] = []
        elif body.selection is None:
            raise ApiError(422, "invalid_field", details={"field": "selection"})
        elif body.selection.ids is not None:
            ids = body.selection.ids
        else:
            snapshot = body.selection.filter_snapshot
            assert snapshot is not None  # noqa: S101 - checked by the model
            if entity_type not in bulk.TABLES:
                raise ApiError(404, "not_found")
            ids = await matching_ids(
                conn,
                ctx,
                entity_type,
                search=snapshot.search,
                filters=snapshot.filters,
                limit=bulk.MAX_RECORDS,
            )
        if len(set(ids)) > bulk.MAX_RECORDS:
            raise ApiError(400, "bulk_too_many", details={"max": bulk.MAX_RECORDS})
        result = await bulk.run_bulk(conn, ctx, entity_type, ids, body.action, body.params)
    return {
        "matched": result.matched,
        "updated": result.updated,
        "skipped": result.skipped,
        "undo": {"entity_type": entity_type, "items": result.undo} if result.undo else None,
    }
