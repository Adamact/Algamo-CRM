"""Import staging (#54). Every route needs the `import` permission ("Får importera");
changing a batch needs its creator or an org admin, while it is `draft` or `planned`.

    POST   /api/o/{org_slug}/imports                                     create a batch
    GET    /api/o/{org_slug}/imports?before=&limit=                      newest first
    GET    /api/o/{org_slug}/imports/targets?shape=                      mapping targets (#57)
    GET    /api/o/{org_slug}/imports/{batch_id}                          with sources, counts
    PATCH  /api/o/{org_slug}/imports/{batch_id}                          {name?, options?}
    POST   /api/o/{org_slug}/imports/{batch_id}/cancel
    POST   /api/o/{org_slug}/imports/{batch_id}/sources                  file metadata only
    PATCH  /api/o/{org_slug}/imports/{batch_id}/sources/{source_id}      {header_row_index?,
                                                                          shape?, column_mapping?}
    DELETE /api/o/{org_slug}/imports/{batch_id}/sources/{source_id}      draft only
    PUT    /api/o/{org_slug}/imports/{batch_id}/sources/{source_id}/rows?chunk=n
                                                                         {rows: [{row, cells}]}
    GET    /api/o/{org_slug}/imports/{batch_id}/rows?status=&source_id=&entity_type=&after=
    PATCH  /api/o/{org_slug}/imports/{batch_id}/rows/{row_id}            {values?, excluded?}
    POST   /api/o/{org_slug}/imports/{batch_id}/rows/bulk                {action}
    POST   /api/o/{org_slug}/imports/{batch_id}/analyze                  the plan (#59)
    PATCH  /api/o/{org_slug}/imports/{batch_id}/rows/{row_id}/action     {action, record_id?}
    GET    /api/o/{org_slug}/imports/{batch_id}/rows/{row_id}/diff       update after policy
    POST   /api/o/{org_slug}/imports/{batch_id}/commit   {confirm_updates}  "Starta import" (#60)
    GET    /api/o/{org_slug}/imports/{batch_id}/undo-preview                "Ångra import?" (#61)
    POST   /api/o/{org_slug}/imports/{batch_id}/undo     {include_conflicts} "Ångra import" (#61)

Errors: `import_too_many_sources`, `import_source_too_many_rows`,
`import_batch_too_many_rows`, `import_chunk_too_large` (413), `import_source_duplicate`,
`import_not_editable`, `personal_id_column` (with `column_key`),
`import_stub_not_overridable`, `record_required`. A 422 never echoes a submitted value
(crm.core.validation_errors).

"Analysera" (#59) plans up to 2 000 plannable rows in the request; a larger batch is
planned by the worker job `analyze_import_batch` (202, `queued`), and the client polls
`GET /imports/{batch_id}` until `status` is `planned`. "Analysera" is the dry run of #60:
it writes staging only, never business data.

"Starta import" (#60) moves a planned batch to `committing` and enqueues `import_commit`
(job id `import-commit:{batch_id}`: two tabs or a double click enqueue once); it answers
202 and the client polls the batch's `progress.commit`. Calling it again while the job
runs is a no-op; on a batch without a finished chunk for 2 minutes ("Pausad") it enqueues
the job again under a new id, which continues after the last committed chunk. Errors:
`import_not_committable` (409), `confirm_updates_required` (422).

"Ångra import" (#61) previews what it would do, then moves the batch to `undoing` and
enqueues `import_undo` (job id `import-undo:{batch_id}`); 202, the client polls. Resume
and undo are for the importer or an org admin (403). Errors: `import_not_undoable`,
`import_undo_expired` (409).
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Query, Request, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from crm.core.errors import ApiError
from crm.imports import actions, commit, limits, planner, targets, undo
from crm.imports import repo as service
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.queue import JobQueue, get_queue

router = org_router(tags=["imports"])

Shape = Literal["companies", "contacts", "contacts_with_company", "deals_with_company_contact"]
RowStatus = Literal[
    "pending", "valid", "warning", "error", "excluded", "committed", "skipped", "failed"
]
Cell = str | int | float | bool | None


# --- isolation fixtures (#20): A's caller names organization B's records ---------------


def other_org_batch(f: Any) -> dict[str, Any]:
    return {"path": {"batch_id": f.b.import_batch.id}, "json": {"name": "Läckt"}}


def other_org_batch_only(f: Any) -> dict[str, Any]:
    return {"path": {"batch_id": f.b.import_batch.id}}


def other_org_new_source(f: Any) -> dict[str, Any]:
    return {
        "path": {"batch_id": f.b.import_batch.id},
        "json": {
            "file_name": "kunder.csv",
            "file_size_bytes": 10,
            "file_sha256": "a" * 64,
            "shape": "companies",
        },
    }


def other_org_source(f: Any) -> dict[str, Any]:
    batch = f.b.import_batch
    return {
        "path": {"batch_id": batch.id, "source_id": batch.source_id},
        "json": {"shape": "contacts"},
    }


def other_org_source_delete(f: Any) -> dict[str, Any]:
    batch = f.b.import_batch
    return {"path": {"batch_id": batch.id, "source_id": batch.source_id}}


def other_org_stage(f: Any) -> dict[str, Any]:
    batch = f.b.import_batch
    return {
        "path": {"batch_id": batch.id, "source_id": batch.source_id},
        "json": {"rows": [{"row": 2, "cells": {"c1": "Läckt AB"}}]},
    }


def other_org_row(f: Any) -> dict[str, Any]:
    batch = f.b.import_batch
    return {"path": {"batch_id": batch.id, "row_id": batch.row_id}, "json": {"excluded": True}}


def other_org_bulk(f: Any) -> dict[str, Any]:
    return {"path": {"batch_id": f.b.import_batch.id}, "json": {"action": "exclude_errors"}}


def other_org_row_action(f: Any) -> dict[str, Any]:
    batch = f.b.import_batch
    return {"path": {"batch_id": batch.id, "row_id": batch.row_id}, "json": {"action": "skip"}}


def other_org_row_only(f: Any) -> dict[str, Any]:
    batch = f.b.import_batch
    return {"path": {"batch_id": batch.id, "row_id": batch.row_id}}


# --- bodies ----------------------------------------------------------------------------


class _Body(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")


class NewBatch(_Body):
    name: str | None = Field(default=None, max_length=200)


class Acknowledged(_Body):
    source_id: UUID
    column_key: str = Field(min_length=1, max_length=100)


class BatchOptions(_Body):
    update_policy: Literal["fill_empty", "overwrite"] | None = None
    create_missing_companies: bool | None = None
    restore_deleted: bool | None = None
    # "Leadkälla för nya företag" (#274): an active lead_source option of the organization,
    # given to companies the import creates without one; "" clears it.
    new_company_lead_source: str | None = Field(default=None, max_length=63)
    personal_id_columns_acknowledged: list[Acknowledged] | None = Field(
        default=None, max_length=500
    )


class BatchPatch(_Body):
    name: str | None = Field(default=None, max_length=200)
    options: BatchOptions | None = None


class NewSource(_Body):
    file_name: str = Field(min_length=1, max_length=255)
    sheet_name: str | None = Field(default=None, max_length=255)
    file_size_bytes: int = Field(ge=0, le=2**31 - 1)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    row_count: int | None = Field(default=None, ge=0, le=10**7)
    header_row_index: int = Field(default=0, ge=0, le=1000)
    encoding: str | None = Field(default=None, max_length=40)
    delimiter: str | None = Field(default=None, max_length=4)
    shape: Shape


class CommitBody(_Body):
    # "Jag förstår att befintliga poster uppdateras", required when the plan updates.
    confirm_updates: bool = False


class UndoBody(_Body):
    # "Ta bort även poster som ändrats efter importen".
    include_conflicts: bool = False


class SourcePatch(_Body):
    header_row_index: int | None = Field(default=None, ge=0, le=1000)
    shape: Shape | None = None
    row_count: int | None = Field(default=None, ge=0, le=10**7)
    column_mapping: dict[str, Any] | None = None


class StagedCells(_Body):
    # 1-based, as Excel shows it.
    row: int = Field(ge=1, le=10**7)
    cells: dict[Annotated[str, Field(max_length=100)], Cell]


class StageBody(_Body):
    rows: list[StagedCells]


class RowPatch(_Body):
    values: dict[Annotated[str, Field(max_length=63)], Cell] | None = None
    excluded: bool | None = None


class BulkBody(_Body):
    action: Literal["exclude_errors", "clear_invalid_optional"]


class ActionBody(_Body):
    action: Literal["create", "update", "skip", "auto"]
    record_id: UUID | None = None


QueueDep = Annotated[JobQueue, Depends(get_queue)]


async def limit_body(request: Request) -> None:
    """At most 900 KB per staging request (413 `import_chunk_too_large`)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limits.MAX_REQUEST_BYTES:
        raise ApiError(413, "import_chunk_too_large")
    if len(await request.body()) > limits.MAX_REQUEST_BYTES:
        raise ApiError(413, "import_chunk_too_large")


# --- batches ---------------------------------------------------------------------------


@org_endpoint(
    router,
    "POST",
    "/imports",
    permission="import",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a batch in the caller's own organization; no record ids as input",
    dependencies=[Depends(rate_limit("import"))],
)
async def create_batch(ctx: OrgContextDep, body: NewBatch, response: Response) -> dict[str, Any]:
    async with org_tx(ctx, source="import") as conn:
        batch = await service.create_batch(conn, ctx, body.name)
    response.status_code = 201
    return {"batch": batch}


@org_endpoint(
    router,
    "GET",
    "/imports",
    permission="import",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's batches; the cursor is opaque",
)
async def list_batches(
    ctx: OrgContextDep,
    before: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        batches, cursor = await service.list_batches(conn, ctx, before=before, limit=limit)
    return {"batches": batches, "next": cursor}


@org_endpoint(
    router,
    "GET",
    "/imports/targets",
    permission="import",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="the caller's own organization's fields, options and members; no record ids",
)
async def import_targets(
    ctx: OrgContextDep, shape: Annotated[Shape, Query()] = "deals_with_company_contact"
) -> dict[str, Any]:
    """What the mapping step (#57) can map a column of this shape to (default: the
    widest shape, every entity)."""
    async with org_tx(ctx) as conn:
        return await targets.targets(conn, ctx, shape)


@org_endpoint(
    router,
    "GET",
    "/imports/{batch_id}",
    permission="import",
    kind="read",
    isolation=other_org_batch_only,
)
async def get_batch(ctx: OrgContextDep, batch_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        batch = (
            await service.with_people(conn, ctx, [await service.batch_row(conn, ctx, batch_id)])
        )[0]
        sources = await service.list_sources(conn, ctx, batch_id)
        counts = await service.counts(conn, ctx, batch_id)
    # The plan of the last "Analysera" (#59) while it is current, and from "Starta import"
    # on (#60) the plan that was imported and the import's result.
    stored = batch.get("counts") or {}
    if batch["status"] != "draft":
        counts |= {key: stored[key] for key in ("plan", "result", "undo") if key in stored}
    return {"batch": {**batch, "counts": counts}, "sources": sources}


@org_endpoint(
    router,
    "PATCH",
    "/imports/{batch_id}",
    permission="import",
    kind="write",
    isolation=other_org_batch,
)
async def update_batch(ctx: OrgContextDep, batch_id: UUID, body: BatchPatch) -> dict[str, Any]:
    options = None
    if body.options is not None:
        options = body.options.model_dump(mode="json", exclude_none=True)
    async with org_tx(ctx, source="import") as conn:
        batch = await service.update_batch(conn, ctx, batch_id, name=body.name, options=options)
    return {"batch": batch}


@org_endpoint(
    router,
    "POST",
    "/imports/{batch_id}/cancel",
    permission="import",
    kind="write",
    isolation=other_org_batch_only,
)
async def cancel_batch(ctx: OrgContextDep, batch_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx, source="import") as conn:
        batch = await service.cancel_batch(conn, ctx, batch_id)
    return {"batch": batch}


# --- sources ---------------------------------------------------------------------------


@org_endpoint(
    router,
    "POST",
    "/imports/{batch_id}/sources",
    permission="import",
    kind="write",
    isolation=other_org_new_source,
)
async def add_source(
    ctx: OrgContextDep, batch_id: UUID, body: NewSource, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx, source="import") as conn:
        source = await service.add_source(conn, ctx, batch_id, body.model_dump())
    response.status_code = 201
    return {"source": source}


@org_endpoint(
    router,
    "PATCH",
    "/imports/{batch_id}/sources/{source_id}",
    permission="import",
    kind="write",
    isolation=other_org_source,
)
async def update_source(
    ctx: OrgContextDep, batch_id: UUID, source_id: UUID, body: SourcePatch
) -> dict[str, Any]:
    values = {name: getattr(body, name) for name in body.model_fields_set}
    values = {k: v for k, v in values.items() if v is not None}
    async with org_tx(ctx, source="import") as conn:
        source = await service.update_source(conn, ctx, batch_id, source_id, values)
    return {"source": source}


@org_endpoint(
    router,
    "DELETE",
    "/imports/{batch_id}/sources/{source_id}",
    permission="import",
    kind="write",
    isolation=other_org_source_delete,
)
async def delete_source(ctx: OrgContextDep, batch_id: UUID, source_id: UUID) -> Response:
    async with org_tx(ctx, source="import") as conn:
        await service.delete_source(conn, ctx, batch_id, source_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "PUT",
    "/imports/{batch_id}/sources/{source_id}/rows",
    permission="import",
    kind="write",
    isolation=other_org_stage,
    dependencies=[Depends(limit_body)],
)
async def stage_rows(
    ctx: OrgContextDep,
    batch_id: UUID,
    source_id: UUID,
    body: StageBody,
    chunk: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    async with org_tx(ctx, source="import") as conn:
        staged = await service.stage_chunk(
            conn, ctx, batch_id, source_id, chunk, [(r.row, r.cells) for r in body.rows]
        )
        counts = await service.counts(conn, ctx, batch_id)
    return {"staged": staged, "counts": counts}


# --- rows ------------------------------------------------------------------------------


@org_endpoint(
    router,
    "GET",
    "/imports/{batch_id}/rows",
    permission="import",
    kind="read",
    isolation=other_org_batch_only,
)
async def list_rows(
    ctx: OrgContextDep,
    batch_id: UUID,
    status: RowStatus | None = None,
    source_id: UUID | None = None,
    entity_type: Literal["company", "contact", "deal"] | None = None,
    # The plan's filter chips (#59): "Nya", "Uppdateras" (restores too), "Hoppas över".
    action: Literal["create", "update", "skip"] | None = None,
    after: Annotated[str | None, Query(max_length=300)] = None,
    limit: Annotated[int, Query(ge=1, le=limits.MAX_ROWS_PER_PAGE)] = 100,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows, cursor = await service.list_rows(
            conn,
            ctx,
            batch_id,
            status=status,
            source_id=source_id,
            entity_type=entity_type,
            action=action,
            after=after,
            limit=limit,
        )
    return {"rows": rows, "next": cursor}


@org_endpoint(
    router,
    "POST",
    "/imports/{batch_id}/rows/bulk",
    permission="import",
    kind="write",
    isolation=other_org_bulk,
)
async def bulk_rows(ctx: OrgContextDep, batch_id: UUID, body: BulkBody) -> dict[str, Any]:
    async with org_tx(ctx, source="import") as conn:
        changed = await service.bulk(conn, ctx, batch_id, body.action)
        counts = await service.counts(conn, ctx, batch_id)
    return {"changed": changed, "counts": counts}


@org_endpoint(
    router,
    "PATCH",
    "/imports/{batch_id}/rows/{row_id}",
    permission="import",
    kind="write",
    isolation=other_org_row,
)
async def update_row(
    ctx: OrgContextDep, batch_id: UUID, row_id: UUID, body: RowPatch
) -> dict[str, Any]:
    async with org_tx(ctx, source="import") as conn:
        row = await service.update_row(
            conn, ctx, batch_id, row_id, values=body.values, excluded=body.excluded
        )
    return {"row": row}


# --- the plan (#59) ----------------------------------------------------------------------


@org_endpoint(
    router,
    "POST",
    "/imports/{batch_id}/analyze",
    permission="import",
    kind="write",
    isolation=other_org_batch_only,
    dependencies=[Depends(rate_limit("import"))],
)
async def analyze(
    ctx: OrgContextDep, batch_id: UUID, queue: QueueDep, response: Response
) -> dict[str, Any]:
    """ "Analysera": match, dedupe and link the staged rows. Writes staging columns only."""
    async with org_tx(ctx, source="import") as conn:
        await service.editable_batch(conn, ctx, batch_id)
        if await planner.count_plannable(conn, ctx.org.id, batch_id) <= planner.SYNC_LIMIT:
            summary = await planner.plan(conn, ctx.org.id, batch_id)
            counts = await service.counts(conn, ctx, batch_id)
            return {"queued": False, "plan": summary, "counts": counts}
        await conn.execute(
            "update import_batches set progress = %s where organization_id = %s and id = %s",
            (Jsonb({"analyze": "queued"}), ctx.org.id, batch_id),
        )
    await queue.enqueue("analyze_import_batch", org_id=ctx.org.id, batch_id=str(batch_id))
    response.status_code = 202
    return {"queued": True}


@org_endpoint(
    router,
    "PATCH",
    "/imports/{batch_id}/rows/{row_id}/action",
    permission="import",
    kind="write",
    isolation=other_org_row_action,
)
async def row_action(
    ctx: OrgContextDep, batch_id: UUID, row_id: UUID, body: ActionBody
) -> dict[str, Any]:
    async with org_tx(ctx, source="import") as conn:
        row = await actions.set_action(conn, ctx, batch_id, row_id, body.action, body.record_id)
    return {"row": row}


@org_endpoint(
    router,
    "GET",
    "/imports/{batch_id}/rows/{row_id}/diff",
    permission="import",
    kind="read",
    isolation=other_org_row_only,
)
async def row_diff(ctx: OrgContextDep, batch_id: UUID, row_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await actions.row_diff(conn, ctx, batch_id, row_id)


# --- the commit (#60) --------------------------------------------------------------------


@org_endpoint(
    router,
    "POST",
    "/imports/{batch_id}/commit",
    permission="import",
    kind="write",
    isolation=other_org_batch_only,
    dependencies=[Depends(rate_limit("import"))],
)
async def start_commit(
    ctx: OrgContextDep,
    batch_id: UUID,
    queue: QueueDep,
    response: Response,
    body: CommitBody | None = None,
) -> dict[str, Any]:
    """ "Starta import": `planned` → `committing`, then the worker imports chunk by chunk."""
    async with org_tx(ctx, source="import") as conn:
        batch = await commit.start(
            conn, ctx, batch_id, confirm_updates=bool(body and body.confirm_updates)
        )
        stalled = await commit.stalled(conn, ctx, batch_id)
    job_id = commit.job_id(batch_id)
    enqueued = await queue.enqueue(
        "import_commit", org_id=ctx.org.id, batch_id=str(batch_id), _job_id=job_id
    )
    if enqueued is None and stalled:
        # "Fortsätt import": the first job ended or died; its id is still remembered.
        enqueued = await queue.enqueue(
            "import_commit",
            org_id=ctx.org.id,
            batch_id=str(batch_id),
            _job_id=commit.resume_job_id(batch_id),
        )
    response.status_code = 202
    return {"batch": batch, "enqueued": enqueued is not None}


# --- the undo (#61) ----------------------------------------------------------------------


@org_endpoint(
    router,
    "GET",
    "/imports/{batch_id}/undo-preview",
    permission="import",
    kind="read",
    isolation=other_org_batch_only,
)
async def undo_preview(ctx: OrgContextDep, batch_id: UUID) -> dict[str, Any]:
    """ "Ångra import?": what the undo would do. Read-only."""
    async with org_tx(ctx) as conn:
        return await undo.undo_preview(conn, ctx, batch_id)


@org_endpoint(
    router,
    "POST",
    "/imports/{batch_id}/undo",
    permission="import",
    kind="write",
    isolation=other_org_batch_only,
    dependencies=[Depends(rate_limit("import"))],
)
async def start_undo(
    ctx: OrgContextDep,
    batch_id: UUID,
    queue: QueueDep,
    response: Response,
    body: UndoBody | None = None,
) -> dict[str, Any]:
    """ "Ångra import": `committed` → `undoing`, then the worker undoes chunk by chunk."""
    async with org_tx(ctx, source="import_undo") as conn:
        batch = await undo.start(
            conn, ctx, batch_id, include_conflicts=bool(body and body.include_conflicts)
        )
    enqueued = await queue.enqueue(
        "import_undo", org_id=ctx.org.id, batch_id=str(batch_id), _job_id=undo.job_id(batch_id)
    )
    response.status_code = 202
    return {"batch": batch, "enqueued": enqueued is not None}
