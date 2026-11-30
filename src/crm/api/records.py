"""Generic soft delete and restore for any soft-deletable entity type (#21):

    POST /api/o/{org_slug}/records/{entity_type}/delete   {"ids": [...]}
    POST /api/o/{org_slug}/records/{entity_type}/restore  {"ids": [...], "restore_parents": null}

Entity pages may call `crm.entities.soft_delete` from their own endpoints instead.
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from crm.core.errors import ApiError
from crm.entities import soft_delete as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["records"])

MAX_IDS = 500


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
        deleted = await service.soft_delete(conn, ctx, entity_type, body.ids)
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
