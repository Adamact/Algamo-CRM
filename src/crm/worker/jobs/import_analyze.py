"""`analyze_import_batch` (#59): "Analysera" for a batch with more than 2 000 plannable
rows, enqueued by `POST /imports/{batch_id}/analyze`. One organization, in its own
transaction; the client polls the batch until its status is `planned`."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.core.errors import ApiError
from crm.imports import planner
from crm.tenant.tx import system_tx
from crm.worker.job import JobContext, job


@job(org_scoped=True, max_tries=2, timeout_seconds=600)
async def analyze_import_batch(ctx: JobContext, *, org_id: str, batch_id: str) -> dict[str, Any]:
    organization, batch = UUID(org_id), UUID(batch_id)
    try:
        async with system_tx(ctx["db"], organization, source="import") as conn:
            return await planner.plan(conn, organization, batch)
    except ApiError as error:
        # The batch was cancelled, committed or removed meanwhile: nothing to plan.
        async with system_tx(ctx["db"], organization, source="import") as conn:
            await conn.execute(
                "update import_batches set progress = %s where organization_id = %s and id = %s",
                (Jsonb({"analyze": "failed", "code": error.code}), organization, batch),
            )
        return {"skipped": error.code}


functions = [analyze_import_batch]
